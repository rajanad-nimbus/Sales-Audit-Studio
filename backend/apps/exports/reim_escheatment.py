"""Build ReIM invoice candidates from Finance-escheated voucher snapshots."""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import false, select

from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.vouchers.models import Voucher

DATASET = "reim_escheatment_invoices"
MAX_BATCH = 5000


def _has_resolved_recipient(routing: dict) -> bool:
    if routing.get("destination_type") == "RetailerIncome":
        return bool(routing.get("income_partner")) and routing.get("income_partner_type") in {
            "S1",
            "S2",
            "S3",
        }
    if routing.get("destination_type") == "Government":
        country = routing.get("country")
        return (
            isinstance(country, str)
            and len(country) == 2
            and country.isascii()
            and country.isalpha()
            and routing.get("location_of") in {"Store", "Issuer", "Recipient", "HQ"}
        )
    return False


async def build_reim_escheatment_invoices(
    db,
    destination: ExportDestination,
    scope: str = "all",
    *,
    store_ids: list[str] | set[str] | None = None,
    lock_vouchers: bool = False,
) -> tuple[list[dict], list[tuple], None, None]:
    """Export immutable escheat decisions; unresolved/manual destinations stay held."""
    if (destination.config or {}).get("target_application", "generic") != "ReIM":
        raise HTTPException(
            status_code=422,
            detail="ReIM escheatment invoices require a destination configured for ReIM",
        )
    query = select(Voucher).where(Voucher.status == "Escheated")
    if store_ids is not None:
        query = query.where(Voucher.issued_store_id.in_(store_ids) if store_ids else false())
    if lock_vouchers:
        query = query.with_for_update()

    records, items = [], []
    offset = 0
    while len(items) < MAX_BATCH:
        vouchers = (
            await db.execute(
                query.order_by(Voucher.escheated_on, Voucher.id).offset(offset).limit(MAX_BATCH)
            )
        ).scalars().all()
        if not vouchers:
            break
        offset += len(vouchers)
        voucher_ids = [voucher.id for voucher in vouchers]
        exported = (
            await db.execute(
                select(ExportItem.object_id)
                .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
                .where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == DATASET,
                    ExportItem.state == "Delivered",
                    ExportBatch.status.in_(("Sent", "Acknowledged")),
                    ExportItem.object_id.in_(voucher_ids),
                )
                .distinct()
            )
        ).scalars().all()
        delivered_ids = set(exported)
        if scope == "current" and delivered_ids:
            vouchers = [voucher for voucher in vouchers if voucher.id not in delivered_ids]
        elif scope == "backposts":
            vouchers = [voucher for voucher in vouchers if voucher.id in delivered_ids]

        versions = set(
            (
                await db.execute(
                    select(ExportItem.object_id, ExportItem.object_version).where(
                        ExportItem.destination_id == destination.id,
                        ExportItem.dataset == DATASET,
                        ExportItem.object_id.in_(voucher_ids),
                    )
                )
            ).all()
        )
        for voucher in vouchers:
            routing = voucher.escheat_routing_snapshot
            if not isinstance(routing, dict) or not _has_resolved_recipient(routing):
                continue
            record = {
                "invoice_category": "Escheatment",
                "voucher_id": voucher.id,
                "voucher_number": voucher.voucher_number,
                "escheat_sequence": voucher.escheat_sequence,
                "tender_type": voucher.tender_type,
                "issued_store_id": voucher.issued_store_id,
                "issued_on": voucher.issued_on,
                "escheated_on": voucher.escheated_on,
                "amount": str(voucher.amount),
                "currency": voucher.currency,
                "recipient": routing,
                "note": voucher.escheat_note,
            }
            version = "v" + hashlib.sha256(
                json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()[:39]
            if (voucher.id, version) in versions:
                continue
            records.append(record)
            items.append(
                (
                    voucher.id,
                    version,
                    {
                        "record_ref": voucher.voucher_number,
                        "store_id": voucher.issued_store_id,
                        "business_date": voucher.escheated_on,
                    },
                )
            )
            if len(items) >= MAX_BATCH:
                break
        if len(vouchers) < MAX_BATCH:
            break
    return records, items, None, None
