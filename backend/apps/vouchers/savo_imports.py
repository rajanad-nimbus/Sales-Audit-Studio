"""Transactional intake for Oracle ReSA SAVO voucher lifecycle files."""

import hashlib
import uuid

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference
from apps.request_body import read_limited_body
from apps.security.authentication import require_role
from apps.store_days.models import StoreDay
from apps.transactions.models import CanonicalTransaction
from apps.vouchers.models import Voucher, VoucherIdentity, VoucherSavoImport
from apps.vouchers.savo import parse_savo

router = APIRouter(prefix="/api/voucher-imports/savo", tags=["Voucher imports"])
MAX_IMPORT_BYTES = 25 * 1024 * 1024


async def apply_savo_import(db: AsyncSession, payload: bytes, actor: str) -> dict:
    try:
        parsed = parse_savo(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    digest = hashlib.sha256(payload).hexdigest()
    if await db.scalar(select(VoucherSavoImport.id).where(VoucherSavoImport.source_sha256 == digest)):
        raise HTTPException(status_code=409, detail="This SAVO file was already imported")

    rejects = list(parsed.rejects)
    applied = 0
    for record in parsed.records:
        try:
            await _apply_record(db, record, actor)
            applied += 1
        except ValueError as exc:
            rejects.append(
                {"line_id": record["line_id"], "reason": str(exc), "raw_record": record["raw_record"]}
            )

    import_id = str(uuid.uuid4())
    rejected = len(rejects)
    status = "Applied" if not rejected else "Partially Applied" if applied else "Rejected"
    row = VoucherSavoImport(
        id=import_id,
        header_timestamp=parsed.header_timestamp,
        business_date=parsed.business_date,
        source_sha256=digest,
        record_count=len(parsed.records) + len(parsed.rejects),
        applied_count=applied,
        rejected_count=rejected,
        status=status,
        rejects=rejects,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    audit(
        db,
        "SAVO_IMPORTED",
        None,
        "VoucherSavoImport",
        import_id,
        f"Applied {applied} SAVO voucher record(s); rejected {rejected}.",
        actor=actor,
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This SAVO file or voucher sequence already exists") from exc
    return {
        "import_id": import_id,
        "status": status,
        "record_count": row.record_count,
        "applied_count": applied,
        "rejected_count": rejected,
        "reject_download_url": f"/api/voucher-imports/savo/{import_id}/rejects" if rejects else None,
        "rejects": [{"line_id": item["line_id"], "reason": item["reason"]} for item in rejects],
    }


async def _apply_record(db: AsyncSession, record: dict, actor: str) -> None:
    await _lock_store_days(db, record)
    number = record["voucher_number"]
    existing = await db.scalar(select(Voucher).where(Voucher.voucher_number == number).with_for_update())
    by_sequence = await db.scalar(select(Voucher).where(Voucher.savo_sequence == record["sequence"]).with_for_update())
    if existing is not None and by_sequence is not None and existing.id != by_sequence.id:
        raise ValueError("Voucher number and sequence identify different vouchers")
    voucher = existing or by_sequence
    if voucher is not None and voucher.voucher_number != number:
        raise ValueError("Voucher sequence is already assigned to a different voucher number")
    if record["status"] == "I":
        if not record["issued_on"] or not record["issued_store"] or not record["issued_amount"]:
            raise ValueError("Issued voucher requires issuing date, store, and amount")
        if voucher is None:
            identity = await db.get(VoucherIdentity, number)
            if identity is not None:
                raise ValueError("Voucher number is already reserved by a different lifecycle record")
            store_id = record["issued_store"]
            amount = record["issued_amount"]
            currency = await _store_currency(db, store_id)
            tender_type = await _voucher_tender(db, record["tender_type_id"])
            issue_transaction_id, issue_link_status = await _resolve_transaction(
                db,
                store_id,
                record["issued_on"],
                record["issued_transaction_number"],
                record["issued_register"],
            )
            voucher = Voucher(
                id=str(uuid.uuid4()), voucher_number=number, issued_store_id=store_id,
                issued_on=record["issued_on"], expires_on=record["expires_on"], amount=amount,
                issued_transaction_id=issue_transaction_id,
                currency=currency, tender_type=tender_type, status="Issued", issued_by=actor,
            )
            record["issued_transaction_link_status"] = issue_link_status
            db.add(voucher)
            db.add(VoucherIdentity(
                voucher_number=number, voucher_id=voucher.id, issued_store_id=store_id,
                tender_type=tender_type, issued_on=record["issued_on"], amount=amount,
                currency=currency, reserved_at=utcnow(),
            ))
        else:
            if voucher.status != "Issued":
                raise ValueError(f"Cannot apply an issued record to a {voucher.status} voucher")
            if record["issued_amount"] != voucher.amount or record["issued_store"] != voucher.issued_store_id:
                raise ValueError("Issued record conflicts with the existing voucher amount or store")
            identity = await db.get(VoucherIdentity, number)
            if identity is not None and identity.final_status:
                raise ValueError("Voucher identity has already been finalized")
            if record["issued_transaction_number"]:
                issue_transaction_id, issue_link_status = await _resolve_transaction(
                    db,
                    record["issued_store"],
                    record["issued_on"],
                    record["issued_transaction_number"],
                    record["issued_register"],
                )
                if issue_transaction_id is not None:
                    voucher.issued_transaction_id = issue_transaction_id
                record["issued_transaction_link_status"] = issue_link_status
        voucher.savo_sequence = record["sequence"]
        voucher.savo_details = _details(record)
    else:
        if not record["redeemed_on"] or not record["redeemed_store"] or not record["redeemed_amount"]:
            raise ValueError("Redemption requires redemption date, store, and amount")
        if voucher is None:
            raise ValueError("Redemption arrived before its issued voucher record")
        if voucher.status == "Escheated":
            raise ValueError("Escheated voucher cannot be redeemed")
        if voucher.status == "Redeemed":
            if voucher.redeemed_on == record["redeemed_on"] and voucher.redeemed_store_id == record["redeemed_store"] and voucher.redeemed_amount == record["redeemed_amount"]:
                return
            raise ValueError("Redemption conflicts with an already redeemed voucher")
        voucher.status = "Redeemed"
        voucher.redeemed_on = record["redeemed_on"]
        voucher.redeemed_store_id = record["redeemed_store"]
        voucher.redeemed_amount = record["redeemed_amount"]
        voucher.redeemed_by = record["redeemed_cashier"] or actor
        if record["redeemed_transaction_number"]:
            transaction_id, link_status = await _resolve_transaction(
                db,
                record["redeemed_store"],
                record["redeemed_on"],
                record["redeemed_transaction_number"],
                record["redeemed_register"],
            )
            voucher.redeemed_transaction_id = transaction_id
            record["redeemed_transaction_link_status"] = link_status
        voucher.savo_sequence = record["sequence"]
        voucher.savo_details = _details(record)
        identity = await db.get(VoucherIdentity, number)
        if identity is not None:
            # Redemption is represented by the live voucher; identity retirement is reserved for purge.
            identity.final_status = None
            identity.finalized_on = None


async def _store_currency(db: AsyncSession, store_id: str) -> str:
    store = await db.scalar(select(FoundationReference).where(
        FoundationReference.category == "Store", FoundationReference.code == store_id,
        FoundationReference.active.is_(True),
    ))
    currency = (store.attributes or {}).get("currency") if store else None
    if not isinstance(currency, str) or len(currency.strip()) != 3:
        raise ValueError(f"Store {store_id} has no configured 3-letter currency")
    return currency.strip().upper()


async def _voucher_tender(db: AsyncSession, tender_id: str) -> str:
    tender = await db.scalar(select(FoundationReference).where(
        FoundationReference.category == "Tender", FoundationReference.code == tender_id,
        FoundationReference.active.is_(True),
    ))
    if tender is None or (tender.attributes or {}).get("tender_group") != "Voucher":
        raise ValueError(f"Tender type {tender_id} is not an active Voucher tender")
    return tender.code


def _details(record: dict) -> dict:
    return {
        key: format(value, "f") if hasattr(value, "as_tuple") else value
        for key, value in record.items()
        if key != "raw_record"
    }


async def _resolve_transaction(
    db: AsyncSession,
    store_id: str | None,
    business_date: str | None,
    transaction_number: str | None,
    register_id: str | None,
) -> tuple[str | None, str]:
    if not transaction_number or not store_id or not business_date:
        return None, "Not provided"
    query = select(CanonicalTransaction.id).where(
        CanonicalTransaction.store_id == store_id,
        CanonicalTransaction.business_date == business_date,
        CanonicalTransaction.transaction_number == transaction_number,
    )
    if register_id:
        query = query.where(CanonicalTransaction.register_id == register_id)
    matches = list((await db.scalars(query.limit(2))).all())
    if len(matches) > 1:
        raise ValueError("Transaction reference matches more than one imported transaction")
    if not matches:
        return None, "Not found"
    return matches[0], "Matched"


async def _lock_store_days(db: AsyncSession, record: dict) -> None:
    keys = set()
    if record.get("issued_store") and record.get("issued_on"):
        keys.add((record["issued_store"], record["issued_on"]))
    if record.get("status") == "R" and record.get("redeemed_store") and record.get("redeemed_on"):
        keys.add((record["redeemed_store"], record["redeemed_on"]))
    for store_id, business_date in sorted(keys):
        day = await db.scalar(
            select(StoreDay)
            .where(
                StoreDay.store_id == store_id,
                StoreDay.business_date == business_date,
            )
            .with_for_update()
        )
        if day is None:
            raise ValueError(f"Store Day {store_id}/{business_date} not found")
        if day.status == "Closed":
            raise ValueError(f"Store Day {store_id}/{business_date} is closed")


def render_savo_rejects(
    header_timestamp: str, business_date: str, rejects: list[dict]
) -> bytes:
    lines = [f"FHEAD{1:010d}SAVO {header_timestamp}{business_date.replace('-', '')}"]
    for line_id, row in enumerate(rejects, start=2):
        lines.append(f"FDETL{line_id:010d}{row['raw_record'][15:]}")
    lines.append(f"FTAIL{len(lines) + 1:010d}{len(rejects):010d}")
    return ("\n".join(lines) + "\n").encode("ascii")


@router.post("")
async def import_savo(request: Request, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role("it"))):
    payload = await read_limited_body(request, MAX_IMPORT_BYTES)
    return await apply_savo_import(db, payload, user["user"] or "it")


@router.get("/{import_id}/rejects")
async def savo_reject_file(import_id: str, db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("it"))):
    row = await db.get(VoucherSavoImport, import_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SAVO import not found")
    if not row.rejects:
        raise HTTPException(status_code=404, detail="This SAVO import has no rejected rows")
    return Response(content=render_savo_rejects(row.header_timestamp, row.business_date, row.rejects), media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="savo-{import_id}.rej"'})


@router.get("/{import_id}")
async def savo_import_status(import_id: str, db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("it", "finance"))):
    row = await db.get(VoucherSavoImport, import_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SAVO import not found")
    return {"import_id": row.id, "business_date": row.business_date, "record_count": row.record_count, "applied_count": row.applied_count, "rejected_count": row.rejected_count, "status": row.status, "created_by": row.created_by, "created_at": row.created_at.isoformat()}
