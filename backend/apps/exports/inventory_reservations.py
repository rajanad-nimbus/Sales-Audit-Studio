"""Build ReSA ORIN inventory reservation files for in-store orders and layaway."""

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import and_, func, literal, not_, select

from apps.exports.eligibility import (
    store_day_export_invalid,
    transaction_export_invalid,
)
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.exports.selection import MAX_BATCH
from apps.store_days.models import StoreDay
from apps.system.options import export_unit_of_work, inventory_reservation_policy
from apps.transactions.models import CanonicalTransaction, TransactionLine
from apps.transactions.scope import counts_in_audit

LAYAWAY_STATUSES = {"LIN", "LCA", "LCO", "PVLCO"}
CUSTOMER_ORDER_STATUSES = {"ORI", "ORC", "ORD", "PVORD"}
ORIN_STATUSES = LAYAWAY_STATUSES | CUSTOMER_ORDER_STATUSES


def _status_expression():
    return func.upper(
        func.coalesce(
            TransactionLine.source_attributes["item_status_code"].as_string(),
            TransactionLine.source_attributes["item_status"].as_string(),
            "",
        )
    )


def _sales_type_expression():
    return func.upper(
        func.coalesce(TransactionLine.source_attributes["sales_type"].as_string(), "")
    )


async def build_inventory_reservations(
    db,
    destination: ExportDestination,
    scope: str = "all",
    *,
    store_ids: list[str] | set[str] | None = None,
):
    """Select one store/day at a time, matching Oracle's ORIN unit-of-work boundary."""
    if destination.kind != "file" or destination.format != "flat":
        raise HTTPException(
            status_code=422,
            detail="ReSA inventory reservations require a flat-file destination.",
        )
    reserve_layaway, reservation_from_sim = await inventory_reservation_policy(db)
    allowed_statuses = set(ORIN_STATUSES)
    if not reserve_layaway:
        allowed_statuses -= LAYAWAY_STATUSES
    if reservation_from_sim:
        allowed_statuses -= CUSTOMER_ORDER_STATUSES
    if not allowed_statuses:
        return [], [], None, None

    status = _status_expression()
    sales_type = _sales_type_expression()
    reserved = (
        select(ExportItem.id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == "inventory_reservations",
            ExportItem.object_id == TransactionLine.id,
            ExportItem.object_version == status,
        )
        .exists()
    )
    previously_exported = (
        select(ExportItem.id)
        .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == "inventory_reservations",
            ExportItem.state == "Delivered",
            ExportBatch.status.in_(("Sent", "Acknowledged")),
            ExportItem.store_id == CanonicalTransaction.store_id,
            ExportItem.business_date == CanonicalTransaction.business_date,
        )
        .exists()
    )
    unit = await export_unit_of_work(db)
    query = (
        select(
            CanonicalTransaction,
            TransactionLine,
            status.label("item_status"),
            previously_exported.label("is_backpost"),
        )
        .join(TransactionLine, TransactionLine.transaction_id == CanonicalTransaction.id)
        .where(
            CanonicalTransaction.transaction_type.in_(("Sale", "Return")),
            counts_in_audit(),
            status.in_(sorted(allowed_statuses)),
            sales_type != "E",
            not_(reserved),
        )
    )
    if store_ids is not None:
        query = query.where(
            CanonicalTransaction.store_id.in_(store_ids) if store_ids else literal(False)
        )
    query = query.where(
        not_(transaction_export_invalid(db, destination.name, CanonicalTransaction))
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
        query = query.where(previously_exported)
    elif scope == "current":
        query = query.where(not_(previously_exported))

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

    first_transaction = rows[0][0]
    store_id, business_date = first_transaction.store_id, first_transaction.business_date
    same_day = [
        row for row in rows if row[0].store_id == store_id and row[0].business_date == business_date
    ]
    if len(same_day) > MAX_BATCH:
        raise HTTPException(
            status_code=413,
            detail=f"Store {store_id} on {business_date} has more than {MAX_BATCH} reservation lines; split the source day before export.",
        )
    if not store_id.isdigit() or len(store_id) > 10:
        raise HTTPException(
            status_code=422,
            detail="Oracle ORIN requires a numeric store ID of at most 10 digits.",
        )

    records, items = [], []
    for transaction, line, item_status, is_backpost in same_day:
        attributes = line.source_attributes or {}
        item_type = str(attributes.get("item_type") or "ITEM").upper()
        number_type = str(attributes.get("item_number_type") or "").upper()
        orin_item_type = "REF" if item_type == "REF" or number_type == "REF" else "ITM"
        quantity = Decimal(line.quantity)
        order_number = (
            attributes.get("customer_order_number")
            or attributes.get("customer_order_no")
            or attributes.get("cust_order_no")
            or attributes.get("order_number")
            or attributes.get("customer_order_id")
        )
        if order_number is not None and (
            not isinstance(order_number, str) or len(order_number) > 48
        ):
            raise HTTPException(
                status_code=422, detail="Customer order number exceeds the ORIN 48-character field."
            )
        merchandise_codes = {
            "department": attributes.get("department"),
            "class": attributes.get("class"),
            "subclass": attributes.get("subclass"),
        }
        for field, value in merchandise_codes.items():
            if value not in (None, "") and (not str(value).isdigit() or len(str(value)) > 4):
                raise HTTPException(
                    status_code=422,
                    detail=f"Item {field} must be numeric and fit the ORIN 4-character field.",
                )
        if len(line.item_code) > 25:
            raise HTTPException(
                status_code=422, detail="Item identifier exceeds the ORIN 25-character field."
            )
        records.append(
            {
                "store_id": store_id,
                "business_date": business_date,
                "transaction_id": transaction.id,
                "transaction_number": transaction.transaction_number,
                "line_no": line.line_no,
                "event_timestamp": transaction.event_timestamp.isoformat(),
                "transaction_type": transaction.transaction_type.upper(),
                "item_type": orin_item_type,
                "item": line.item_code,
                "item_status": item_status,
                "department": attributes.get("department"),
                "class": attributes.get("class"),
                "subclass": attributes.get("subclass"),
                "pack_indicator": attributes.get("pack_indicator") or "",
                "quantity_sign": "N" if quantity < 0 else "P",
                "quantity": str(abs(quantity)),
                "selling_uom": attributes.get("selling_unit")
                or attributes.get("selling_uom")
                or "",
                "catchweight": "Y" if attributes.get("catchweight") is True else "",
                "customer_order_number": order_number or "",
                "backpost": is_backpost,
            }
        )
        items.append(
            (
                line.id,
                item_status,
                {
                    "record_ref": f"{store_id}/{business_date}/{transaction.transaction_number or transaction.id}/{line.line_no}/{item_status}",
                    "store_id": store_id,
                    "business_date": business_date,
                    "backpost": is_backpost,
                },
            )
        )
    return records, items, None, None
