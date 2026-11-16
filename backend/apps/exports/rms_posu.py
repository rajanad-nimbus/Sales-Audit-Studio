"""Select and roll up audited POS lines for Oracle ReSA's RMS POSU interface."""

import hashlib
import json
from collections import defaultdict
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import and_, literal, not_, select

from apps.exports.eligibility import store_day_export_invalid, transaction_export_invalid
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.store_days.models import StoreDay
from apps.system.options import export_unit_of_work
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
)
from apps.transactions.scope import counts_in_audit

DATASET = "rms_posu"
MAX_BATCH = 5000


def _sales_type(attributes: dict) -> str:
    value = str(attributes.get("sales_type") or "R").strip().upper()
    aliases = {
        "REGULAR": "R",
        "REGULAR SALE": "R",
        "EXTERNAL": "E",
        "EXTERNAL CO": "E",
        "IN_STORE": "I",
        "IN-STORE": "I",
        "IN STORE CO": "I",
    }
    value = aliases.get(value, value)
    if value not in {"R", "E", "I"}:
        raise HTTPException(status_code=422, detail=f"Unsupported RMS sales type '{value}'.")
    return value


def _truth(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().upper() in {"Y", "YES", "TRUE", "1"}


def _return_flag(attributes: dict) -> str:
    value = attributes.get("no_inventory_return", attributes.get("return_without_inventory"))
    return "Y" if _truth(value) else "N"


def _metadata(attributes: dict, key: str, max_width: int, *, numeric: bool = False):
    value = attributes.get(key)
    if value in (None, ""):
        return ""
    text = str(value).strip()
    if len(text) > max_width or (numeric and not text.isdigit()):
        raise HTTPException(
            status_code=422,
            detail=f"RMS POSU item attribute '{key}' does not fit its Oracle field.",
        )
    return text


async def build_rms_posu(
    db,
    destination: ExportDestination,
    scope: str = "all",
    *,
    store_ids: list[str] | set[str] | None = None,
):
    """Build one bounded POSU unit for a single store/day, matching Oracle's file boundary."""
    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application", "generic") != "RMS"
    ):
        raise HTTPException(
            status_code=422,
            detail="RMS POSU exports require a flat-file destination targeted to Oracle RMS.",
        )

    unit = await export_unit_of_work(db)
    pending_line = (
        select(ExportItem.id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.object_id == TransactionLine.id,
            ExportItem.state == "Pending",
        )
        .exists()
    )
    previously_exported_day = (
        select(ExportItem.id)
        .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.state == "Delivered",
            ExportBatch.status.in_(("Sent", "Acknowledged")),
            ExportItem.store_id == CanonicalTransaction.store_id,
            ExportItem.business_date == CanonicalTransaction.business_date,
        )
        .exists()
    )
    query = (
        select(
            CanonicalTransaction,
            TransactionLine,
            previously_exported_day.label("backpost"),
            pending_line.label("pending"),
        )
        .join(TransactionLine, TransactionLine.transaction_id == CanonicalTransaction.id)
        .where(
            CanonicalTransaction.transaction_type.in_(("Sale", "Return")),
            counts_in_audit(),
            not_(pending_line),
            not_(transaction_export_invalid(db, destination.name, CanonicalTransaction)),
        )
    )
    if store_ids is not None:
        query = query.where(
            CanonicalTransaction.store_id.in_(store_ids) if store_ids else literal(False)
        )
    if unit != "Transaction":
        query = (
            query.join(
                StoreDay,
                and_(
                    StoreDay.store_id == CanonicalTransaction.store_id,
                    StoreDay.business_date == CanonicalTransaction.business_date,
                ),
            )
            .where(StoreDay.status == "Closed", StoreDay.totals_stale.is_(False))
            .where(
                not_(
                    store_day_export_invalid(
                        db,
                        destination.name,
                        CanonicalTransaction.store_id,
                        CanonicalTransaction.business_date,
                    )
                )
            )
        )
    if scope == "backposts":
        query = query.where(previously_exported_day)
    elif scope == "current":
        query = query.where(not_(previously_exported_day))
    rows = (
        await db.execute(
            query.order_by(
                CanonicalTransaction.business_date,
                CanonicalTransaction.store_id,
                CanonicalTransaction.event_timestamp,
                CanonicalTransaction.id,
                TransactionLine.line_no,
            ).limit(MAX_BATCH + 1)
        )
    ).all()
    if not rows:
        return [], [], None, None

    first_tx = rows[0][0]
    store_id, business_date = first_tx.store_id, first_tx.business_date
    if not store_id.isdigit() or len(store_id) > 10:
        raise HTTPException(
            status_code=422, detail="Oracle POSU requires a numeric store ID of at most 10 digits."
        )
    same_day = [
        row for row in rows if row[0].store_id == store_id and row[0].business_date == business_date
    ]
    if len(same_day) > MAX_BATCH:
        raise HTTPException(
            status_code=413,
            detail=f"Store {store_id} on {business_date} exceeds the POSU batch limit.",
        )

    transaction_ids = sorted({tx.id for tx, _, _, _ in same_day})
    discounts = (
        (
            await db.execute(
                select(TransactionDiscount)
                .where(TransactionDiscount.transaction_id.in_(transaction_ids))
                .order_by(
                    TransactionDiscount.transaction_id,
                    TransactionDiscount.line_no,
                    TransactionDiscount.id,
                )
            )
        )
        .scalars()
        .all()
    )
    taxes = (
        (
            await db.execute(
                select(TransactionTax)
                .where(TransactionTax.transaction_id.in_(transaction_ids))
                .order_by(TransactionTax.transaction_id, TransactionTax.tax_code, TransactionTax.id)
            )
        )
        .scalars()
        .all()
    )
    discounts_by_transaction: dict[str, list[TransactionDiscount]] = defaultdict(list)
    taxes_by_transaction: dict[str, list[TransactionTax]] = defaultdict(list)
    line_tax_totals: dict[str, Decimal] = defaultdict(Decimal)
    for tx, line, _, _ in same_day:
        line_tax_totals[tx.id] += abs(Decimal(line.tax_amount or 0))
    for discount in discounts:
        discounts_by_transaction[discount.transaction_id].append(discount)
    for tax in taxes:
        taxes_by_transaction[tax.transaction_id].append(tax)
    line_ids = [line.id for _, line, _, _ in same_day]
    existing_items = []
    bind_limit = 500 if db.get_bind().dialect.name == "sqlite" else 20_000
    for offset in range(0, len(line_ids), bind_limit):
        existing_items.extend(
            (
                await db.execute(
                    select(ExportItem).where(
                        ExportItem.destination_id == destination.id,
                        ExportItem.dataset == DATASET,
                        ExportItem.object_id.in_(line_ids[offset : offset + bind_limit]),
                    )
                )
            )
            .scalars()
            .all()
        )
    existing_by_line: dict[str, list[ExportItem]] = defaultdict(list)
    for item in existing_items:
        existing_by_line[item.object_id].append(item)

    line_versions: dict[str, str] = {}
    eligible_rows = []
    for tx, line, is_backpost, _ in same_day:
        detail_snapshot = {
            "transaction": {
                "type": tx.transaction_type,
                "subtype": tx.transaction_subtype,
                "timestamp": tx.event_timestamp.isoformat(),
                "store": tx.store_id,
                "business_date": tx.business_date,
                "currency": tx.currency,
            },
            "line": {
                "line_no": line.line_no,
                "item": line.item_code,
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "gross_amount": str(line.gross_amount),
                "tax_code": line.tax_code,
                "tax_rate": str(line.tax_rate),
                "tax_amount": str(line.tax_amount),
                "attributes": line.source_attributes or {},
                "return_reason": line.return_reason,
            },
            "discounts": [
                {
                    "kind": discount.kind,
                    "code": discount.code,
                    "description": discount.description,
                    "amount": str(discount.amount),
                }
                for discount in discounts_by_transaction[tx.id]
                if discount.line_no == line.line_no
            ],
            "taxes": [
                {
                    "code": tax.tax_code,
                    "rate": str(tax.rate),
                    "amount": str(tax.tax_amount),
                }
                for tax in taxes_by_transaction[tx.id]
            ],
        }
        version = hashlib.sha256(
            json.dumps(detail_snapshot, sort_keys=True, default=str).encode()
        ).hexdigest()[:40]
        line_versions[line.id] = version
        previous = existing_by_line[line.id]
        if any(item.state == "Delivered" and item.object_version != version for item in previous):
            raise HTTPException(
                status_code=409,
                detail="An RMS POSU line changed after delivery; export is held pending a reversal-capable RMS workflow.",
            )
        if not previous:
            eligible_rows.append((tx, line, is_backpost))
        elif all(item.state == "Delivered" and item.object_version == version for item in previous):
            continue
        elif any(item.state == "Pending" for item in previous):
            continue
        else:
            raise HTTPException(
                status_code=409,
                detail="An RMS POSU line changed after delivery; export is held pending a reversal-capable RMS workflow.",
            )
    same_day = eligible_rows
    if not same_day:
        return [], [], None, None

    grouped: dict[tuple, dict] = {}
    for tx, line, is_backpost in same_day:
        attributes = line.source_attributes or {}
        sales_type = _sales_type(attributes)
        returning = tx.transaction_type == "Return"
        no_inventory_return = _return_flag(attributes) if returning else ""
        disposition = str(attributes.get("return_disposition") or "") if returning else ""
        warehouse = str(attributes.get("return_warehouse") or "") if returning else ""
        if len(disposition) > 10 or len(warehouse) > 10 or (warehouse and not warehouse.isdigit()):
            raise HTTPException(
                status_code=422,
                detail="RMS return disposition must fit 10 characters and warehouse must be numeric with at most 10 digits.",
            )
        price_point = Decimal(line.unit_price)
        key = (
            line.item_code,
            price_point,
            sales_type,
            tx.transaction_type,
            no_inventory_return,
            disposition,
            warehouse,
        )
        if key not in grouped:
            item_type = str(
                attributes.get("item_number_type") or attributes.get("item_type") or "ITM"
            ).upper()
            item_type = "REF" if item_type == "REF" else "ITM"
            grouped[key] = {
                "store_id": store_id,
                "business_date": business_date,
                "currency": tx.currency,
                "transaction_date": tx.event_timestamp.isoformat(),
                "last_modified": tx.updated_at.isoformat(),
                "item_type": item_type,
                "item": line.item_code,
                "department": _metadata(attributes, "department", 4, numeric=True),
                "class": _metadata(attributes, "class", 4, numeric=True),
                "subclass": _metadata(attributes, "subclass", 4, numeric=True),
                "pack_indicator": _metadata(attributes, "pack_indicator", 1),
                "item_level": _metadata(attributes, "item_level", 1, numeric=True),
                "transaction_level": _metadata(attributes, "transaction_level", 1, numeric=True),
                "wastage_type": _metadata(attributes, "wastage_type", 6),
                "wastage_percentage": str(attributes.get("wastage_percentage") or 0),
                "transaction_type": "R" if returning else "S",
                "drop_shipment": str(attributes.get("drop_ship") or ""),
                "quantity": Decimal("0"),
                "selling_uom": str(
                    attributes.get("selling_unit") or attributes.get("selling_uom") or ""
                ),
                "sales_sign": "N" if returning else "P",
                "sales_value": Decimal("0"),
                "catchweight_indicator": "Y" if _truth(attributes.get("catchweight")) else "",
                "total_weight": Decimal("0"),
                "sub_transaction_type": str(attributes.get("sub_transaction_type") or ""),
                "total_igtax_value": Decimal("0"),
                "sales_type": sales_type,
                "no_inventory_return": no_inventory_return,
                "return_disposition": disposition,
                "return_warehouse": warehouse,
                "taxes": {},
                "discounts": {},
                "_line_versions": {},
                "_backpost": bool(is_backpost),
            }
        record = grouped[key]
        if record["currency"] != tx.currency:
            raise HTTPException(
                status_code=422, detail="A POSU store/day cannot contain multiple currencies."
            )
        if len(line.item_code) > 25:
            raise HTTPException(
                status_code=422, detail="RMS POSU item exceeds its 25-character field."
            )
        if record["selling_uom"] != str(
            attributes.get("selling_unit") or attributes.get("selling_uom") or ""
        ):
            raise HTTPException(
                status_code=422, detail="One POSU rollup key contains different selling units."
            )
        if record["item_type"] != (
            "REF"
            if str(
                attributes.get("item_number_type") or attributes.get("item_type") or "ITM"
            ).upper()
            == "REF"
            else "ITM"
        ):
            raise HTTPException(
                status_code=422, detail="One POSU rollup key contains different item types."
            )
        record["quantity"] += abs(Decimal(line.quantity))
        record["sales_value"] += abs(Decimal(line.gross_amount))
        record["transaction_date"] = max(record["transaction_date"], tx.event_timestamp.isoformat())
        record["last_modified"] = max(record["last_modified"], tx.updated_at.isoformat())
        record["_line_versions"][line.id] = line_versions[line.id]
        tax_amount = Decimal(line.tax_amount or 0)
        if tax_amount:
            if not line.tax_code:
                raise HTTPException(
                    status_code=422, detail="RMS POSU needs an item tax code for nonzero line tax."
                )
            tax_key = (line.tax_code, Decimal(line.tax_rate or 0))
            record["taxes"][tax_key] = record["taxes"].get(tax_key, Decimal("0")) + abs(tax_amount)
            record["total_igtax_value"] += abs(tax_amount)
        elif taxes_by_transaction[tx.id] and line_tax_totals[tx.id] == 0:
            if any(Decimal(tax.tax_amount or 0) != 0 for tax in taxes_by_transaction[tx.id]):
                raise HTTPException(
                    status_code=422,
                    detail="Transaction-level tax needs Oracle VAT-item proration before POSU export.",
                )
        for discount in discounts_by_transaction[tx.id]:
            if discount.line_no is None:
                raise HTTPException(
                    status_code=422,
                    detail="Transaction-level discount needs item allocation before POSU export.",
                )
            if discount.line_no != line.line_no:
                continue
            promo_type = str(discount.description or "").strip().upper()
            promotion_number = str(discount.code or "").strip()
            if not promo_type or len(promo_type) > 6 or not promotion_number.isdigit():
                raise HTTPException(
                    status_code=422,
                    detail="POSU promotion needs an Oracle PRMT code and numeric RMS promotion number.",
                )
            promo_key = (promo_type, promotion_number)
            promo = record["discounts"].setdefault(
                promo_key,
                {
                    "promo_tran_type": promo_type,
                    "promotion_number": promotion_number,
                    "sales_quantity": Decimal("0"),
                    "sales_value": Decimal("0"),
                    "discount_value": Decimal("0"),
                    "promotion_component": "",
                },
            )
            promo["sales_quantity"] += abs(Decimal(line.quantity))
            promo["sales_value"] += abs(Decimal(line.gross_amount))
            promo["discount_value"] += abs(Decimal(discount.amount))
        if attributes.get("sub_transaction_type") not in (None, "", "A", "D"):
            raise HTTPException(
                status_code=422, detail="POSU sub-transaction type must be A, D, or blank."
            )
        record["total_weight"] += Decimal(str(attributes.get("weight") or 0))

    output, items = [], []
    for key, row in sorted(grouped.items(), key=lambda item: tuple(map(str, item[0]))):
        row["taxes"] = [
            {"tax_code": tax_code, "rate": str(rate), "amount": str(amount)}
            for (tax_code, rate), amount in sorted(row["taxes"].items())
        ]
        if len({tax["tax_code"] for tax in row["taxes"]}) > 1:
            raise HTTPException(
                status_code=422,
                detail="Oracle RMS supports one tax code per POSU item; tax normalization needs the retailer's configured applicable-code rule.",
            )
        row["discounts"] = list(row["discounts"].values())
        row["backpost"] = row.pop("_backpost")
        item_versions = row.pop("_line_versions")
        output.append(row)
        group_ref = hashlib.sha256(json.dumps(list(map(str, key))).encode()).hexdigest()[:16]
        for line_id, version in sorted(item_versions.items()):
            items.append(
                (
                    line_id,
                    version,
                    {
                        "record_ref": f"{store_id}/{business_date}/{group_ref}",
                        "store_id": store_id,
                        "business_date": business_date,
                        "backpost": row["backpost"],
                    },
                )
            )
    return output, items, None, None
