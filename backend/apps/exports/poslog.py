"""Oracle POSLog selection and Store Day reservation."""

import hashlib
import json
from itertools import groupby

from fastapi import HTTPException
from sqlalchemy import and_, func, not_, select

from apps.exports.eligibility import store_day_export_invalid, transaction_export_invalid
from apps.exports.models import ExportDestination, ExportItem
from apps.ingest.models import RegisterEvent
from apps.ingest.pos_formats.standard import POST_VOID
from apps.store_days.models import StoreDay
from apps.system.options import export_unit_of_work
from apps.transactions.models import CanonicalTransaction, TransactionLine

DATASET = "oracle_poslog"


async def build_poslog(db, destination: ExportDestination, scope: str = "all"):
    if (
        destination.kind != "file"
        or destination.format != "xml"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Oracle POSLog exports require an XML file destination targeted to sales audit.",
        )
    unit = await export_unit_of_work(db)
    reserved = (
        select(ExportItem.id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.object_id == TransactionLine.id,
            ExportItem.state == "Pending",
        )
        .exists()
    )
    delivered = (
        select(ExportItem.id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.object_id == TransactionLine.id,
            ExportItem.state == "Delivered",
        )
        .exists()
    )
    post_voided = (
        select(RegisterEvent.id)
        .where(
            RegisterEvent.event_type == POST_VOID,
            RegisterEvent.store_id == CanonicalTransaction.store_id,
            RegisterEvent.original_transaction_number == CanonicalTransaction.transaction_number,
            func.coalesce(RegisterEvent.original_register_id, RegisterEvent.register_id)
            == CanonicalTransaction.register_id,
        )
        .exists()
    )
    query = (
        select(
            CanonicalTransaction,
            TransactionLine,
            delivered.label("delivered"),
            post_voided.label("post_voided"),
        )
        .join(TransactionLine, TransactionLine.transaction_id == CanonicalTransaction.id)
        .where(
            CanonicalTransaction.transaction_type.in_(("Sale", "Return")),
            CanonicalTransaction.disposition.not_in(("Duplicate", "Deleted")),
            not_(reserved),
            not_(transaction_export_invalid(db, destination.name, CanonicalTransaction)),
        )
    )
    if unit != "Transaction":
        query = query.join(
            StoreDay,
            and_(
                StoreDay.store_id == CanonicalTransaction.store_id,
                StoreDay.business_date == CanonicalTransaction.business_date,
            ),
        ).where(
            StoreDay.status == "Closed",
            StoreDay.totals_stale.is_(False),
            not_(
                store_day_export_invalid(
                    db,
                    destination.name,
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.business_date,
                )
            ),
        )
    rows = (
        await db.execute(
            query.order_by(
                CanonicalTransaction.business_date,
                CanonicalTransaction.store_id,
                CanonicalTransaction.event_timestamp,
                CanonicalTransaction.id,
                TransactionLine.line_no,
            ).limit(5001)
        )
    ).all()
    if not rows:
        return [], [], None, None
    if scope == "backposts":
        rows = [
            row
            for row in rows
            if await _day_has_prior_export(
                db, destination.id, row[0].store_id, row[0].business_date
            )
        ]
    elif scope == "current":
        rows = [
            row
            for row in rows
            if not await _day_has_prior_export(
                db, destination.id, row[0].store_id, row[0].business_date
            )
        ]
    if not rows:
        return [], [], None, None
    for _, day_rows in groupby(rows, key=lambda row: (row[0].store_id, row[0].business_date)):
        same_day = list(day_rows)
        first = same_day[0][0]
        if len(same_day) > 5000:
            raise HTTPException(
                status_code=413,
                detail=f"Store {first.store_id} on {first.business_date} exceeds the POSLog batch limit.",
            )
        if not first.store_id.isdigit() or len(first.store_id) > 10:
            raise HTTPException(
                status_code=422,
                detail="POSLog requires a numeric store ID of at most 10 digits.",
            )
        records, items = [], []
        for tx, line, was_delivered, is_post_voided in same_day:
            if not tx.register_id or not tx.transaction_number or not line.item_code:
                raise HTTPException(
                    status_code=422,
                    detail="POSLog needs a register ID, transaction number, and item ID for every selected line.",
                )
            attributes = line.source_attributes or {}
            record = {
                "transaction_id": tx.id,
                "store_id": tx.store_id,
                "register_id": tx.register_id,
                "workstation_id": attributes.get("workstation_id"),
                "transaction_number": tx.transaction_number,
                "business_date": tx.business_date,
                "currency": tx.currency,
                "transaction_type": tx.transaction_type,
                "event_timestamp": tx.event_timestamp.isoformat(),
                "line_no": line.line_no,
                "item": line.item_code,
                "description": line.description,
                "item_status": line.item_status,
                "department": attributes.get("department"),
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "regular_unit_price": attributes.get("regular_unit_price"),
                "gross_amount": str(line.gross_amount),
                "tax_amount": str(line.tax_amount),
                "tax_included": attributes.get("tax_included_in_price"),
                "backpost": scope == "backposts",
            }
            snapshot = dict(record)
            snapshot.pop("backpost", None)
            version = hashlib.sha256(
                json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            if is_post_voided and was_delivered:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A previously exported POSLog transaction was post-voided; "
                        "the destination requires a reversal-capable delivery before this Store Day can be re-exported."
                    ),
                )
            if is_post_voided:
                continue
            if was_delivered:
                delivered_item = await db.scalar(
                    select(ExportItem)
                    .where(
                        ExportItem.destination_id == destination.id,
                        ExportItem.dataset == DATASET,
                        ExportItem.object_id == line.id,
                        ExportItem.state == "Delivered",
                    )
                    .order_by(ExportItem.id.desc())
                    .limit(1)
                )
                if delivered_item and delivered_item.object_version == version:
                    continue
                raise HTTPException(
                    status_code=409,
                    detail="A previously exported POSLog line changed; reversal-capable transaction history is required before re-export.",
                )
            records.append(record)
            items.append(
                (
                    line.id,
                    version,
                    {
                        "record_ref": f"{tx.store_id}/{tx.business_date}/{tx.id}/{line.line_no}",
                        "store_id": tx.store_id,
                        "business_date": tx.business_date,
                        "backpost": scope == "backposts",
                    },
                )
            )
        if records:
            return records, items, None, None
    return [], [], None, None


async def _day_has_prior_export(db, destination_id: str, store_id: str, business_date: str) -> bool:
    return bool(
        await db.scalar(
            select(ExportItem.id)
            .where(
                ExportItem.destination_id == destination_id,
                ExportItem.dataset == DATASET,
                ExportItem.store_id == store_id,
                ExportItem.business_date == business_date,
                ExportItem.state == "Delivered",
            )
            .limit(1)
        )
    )
