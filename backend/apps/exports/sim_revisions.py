"""Oracle SIMT output for approved item quantity revisions."""

from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from model_base import utcnow
from sqlalchemy import and_, literal, not_, select
from sqlalchemy.orm import aliased

from apps.audit.models import AuditEvent
from apps.cases.lineage import case_creation_mentions_transaction
from apps.cases.models import Case
from apps.cases.models import Exception as ExceptionRow
from apps.corrections.models import TransactionAdjustment
from apps.exports.eligibility import _blocking_error_exists, store_day_export_invalid
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.models import SourceRecord
from apps.store_days.models import StoreDay
from apps.system.options import export_unit_of_work
from apps.transactions.models import CanonicalTransaction, TransactionLine

DATASET = "sim_revisions"
MAX_BATCH = 5000


def _text(value, width: int, field: str) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) > width:
        raise HTTPException(status_code=422, detail=f"SIMT {field} exceeds its {width}-character field.")
    return text.ljust(width)


def _number(value, width: int, field: str, *, decimals: int = 0) -> str:
    try:
        amount = Decimal(str(value or 0))
        scaled = (amount * (Decimal(10) ** decimals)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"SIMT {field} must be numeric.") from exc
    if scaled < 0 or scaled != scaled.to_integral_value() or len(str(int(scaled))) > width:
        raise HTTPException(status_code=422, detail=f"SIMT {field} does not fit its numeric field.")
    return str(int(scaled)).zfill(width)


def _signed(value, field: str, *, decimals: int = 4) -> tuple[str, str]:
    amount = Decimal(str(value or 0))
    return ("N" if amount < 0 else "P", _number(abs(amount), 20 if field == "sales value" else 12, field, decimals=decimals))


def _flag(value) -> bool:
    return value is True or str(value or "").strip().upper() in {"Y", "YES", "TRUE", "1"}


def render_simt(records: list[dict]) -> bytes:
    """Render the Oracle ReSA IntCon000045 fixed-width SIMT record layout."""
    if not records:
        return b""
    first = records[0]
    lines = [
        "".join((
            "FHEAD", _number(1, 10, "file line id"), "SIMT",
            _number(first["store_id"], 10, "store"),
            _text(first["business_date"].replace("-", ""), 8, "business date"),
            _text(utcnow().strftime("%Y%m%d%H%M%S"), 14, "file create date"),
        ))
    ]
    line_id = 1
    body_count = 0
    for row in records:
        line_id += 1
        lines.append("".join((
            "THEAD", _number(line_id, 10, "file line id"),
            _number(row["transaction_number"], 10, "transaction number"),
            _number(row["revision_number"], 3, "revision number"),
            _text(row["transaction_date"], 14, "transaction date"),
            _text(row["transaction_type"], 6, "transaction type"),
            _text(row["pos_indicator"], 1, "POS transaction indicator"),
        )))
        body_count += 1
        for item in row["items"]:
            line_id += 1
            quantity_sign, quantity_value = _signed(item["quantity"], "quantity")
            sales_sign, sales_value = _signed(item["sales_value"], "sales value")
            weight_sign, actual_weight = _signed(item.get("actual_weight"), "actual weight")
            lines.append("".join((
                "TDETL", _number(line_id, 10, "file line id"),
                _number(item["item_sequence"], 4, "item sequence"),
                _text(item["item"], 25, "item"), _text(item["item_number_type"], 6, "item number type"),
                _text(item["item_status"], 6, "item status"), _text(item.get("serial_number"), 128, "serial number"),
                _text(item.get("pack_indicator"), 1, "pack indicator"),
                _text(item.get("catchweight_indicator"), 1, "catchweight indicator"),
                quantity_sign, quantity_value, _text(item.get("standard_uom"), 4, "standard UOM"),
                _text(item.get("selling_uom"), 4, "selling UOM"), _text(item.get("waste_type"), 6, "waste type"),
                _number(item.get("waste_percent"), 12, "waste percent", decimals=4),
                _text(item.get("drop_ship_indicator"), 1, "drop ship indicator"), actual_weight, weight_sign,
                _text(item.get("reason_code"), 6, "reason code"), sales_value, sales_sign,
                _number(item["unit_retail"], 20, "unit retail", decimals=4),
                _text(item.get("sales_type"), 1, "sales type"), _text(item.get("customer_order_number"), 48, "customer order number"),
                _text(item.get("customer_order_type"), 6, "customer order type"),
                _text(item.get("fulfillment_order_number"), 48, "fulfillment order number"),
            )))
            body_count += 1
        line_id += 1
        lines.append("".join(("TTAIL", _number(line_id, 10, "file line id"), _number(len(row["items"]), 6, "transaction record count"))))
        body_count += 1
    line_id += 1
    lines.append("".join(("FTAIL", _number(line_id, 10, "file line id"), _number(body_count, 10, "file record count"))))
    return ("\n".join(lines) + "\n").encode()


async def build_sim_revisions(db, destination: ExportDestination, scope: str = "all", *, store_ids=None):
    """Select one store/day of not-yet-exported approved quantity revisions."""
    if (
        destination.kind != "file" or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SIM"
    ):
        raise HTTPException(status_code=422, detail="SIMT exports require a flat-file destination targeted to Oracle SIM.")

    reserved = select(ExportItem.id).where(
        ExportItem.destination_id == destination.id,
        ExportItem.dataset == DATASET,
        ExportItem.object_id == TransactionAdjustment.id,
        ExportItem.object_version == "v1",
    ).exists()
    previously_exported_day = (
        select(ExportItem.id).join(ExportBatch, ExportBatch.id == ExportItem.batch_id).where(
            ExportItem.destination_id == destination.id, ExportItem.dataset == DATASET,
            ExportItem.state == "Delivered", ExportBatch.status.in_(("Sent", "Acknowledged")),
            ExportItem.store_id == CanonicalTransaction.store_id,
            ExportItem.business_date == CanonicalTransaction.business_date,
        ).exists()
    )
    unit = await export_unit_of_work(db)
    query = (
        select(TransactionAdjustment, CanonicalTransaction, TransactionLine, SourceRecord, previously_exported_day.label("backpost"))
        .join(CanonicalTransaction, CanonicalTransaction.id == TransactionAdjustment.transaction_id)
        .join(TransactionLine, and_(TransactionLine.transaction_id == CanonicalTransaction.id,
                                     TransactionLine.line_no == TransactionAdjustment.proposed_values["line_no"].as_integer()))
        .outerjoin(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
        .join(StoreDay, and_(StoreDay.store_id == CanonicalTransaction.store_id,
                             StoreDay.business_date == CanonicalTransaction.business_date))
        .where(TransactionAdjustment.adjustment_type == "ItemQuantity",
               TransactionAdjustment.status == "Approved", not_(reserved),
               CanonicalTransaction.transaction_type.in_(("Sale", "Return")),
               StoreDay.totals_stale.is_(False))
    )
    if unit == "Store Day":
        query = query.where(
            not_(store_day_export_invalid(db, destination.name, CanonicalTransaction.store_id,
                                          CanonicalTransaction.business_date))
        )
    if store_ids is not None:
        query = query.where(CanonicalTransaction.store_id.in_(store_ids) if store_ids else literal(False))
    if scope == "backposts":
        query = query.where(previously_exported_day)
    elif scope == "current":
        query = query.where(not_(previously_exported_day))
    rows = (await db.execute(query.order_by(CanonicalTransaction.business_date, CanonicalTransaction.store_id,
                                            CanonicalTransaction.event_timestamp, CanonicalTransaction.id,
                                            TransactionAdjustment.reviewed_at, TransactionAdjustment.id).limit(MAX_BATCH + 1))).all()
    if not rows:
        return [], [], None, None
    first_tx = rows[0][1]
    if len(rows) > MAX_BATCH and any(row[1].store_id == first_tx.store_id and row[1].business_date == first_tx.business_date for row in rows[MAX_BATCH:]):
        raise HTTPException(status_code=413, detail="SIMT store/day exceeds the batch limit.")
    unit_rows = [row for row in rows if row[1].store_id == first_tx.store_id and row[1].business_date == first_tx.business_date]
    transaction_ids = {row[1].id for row in unit_rows}
    prior_revisions = {}
    if transaction_ids:
        revision_rows = (
            await db.execute(
                select(TransactionAdjustment.transaction_id, TransactionAdjustment.reviewed_at, TransactionAdjustment.id)
                .where(TransactionAdjustment.transaction_id.in_(transaction_ids),
                       TransactionAdjustment.adjustment_type == "ItemQuantity",
                       TransactionAdjustment.status == "Approved")
                .order_by(TransactionAdjustment.transaction_id, TransactionAdjustment.reviewed_at, TransactionAdjustment.id)
            )
        ).all()
        revision_sequence = {}
        for transaction_id, reviewed_at, adjustment_id in revision_rows:
            revision_sequence[transaction_id] = revision_sequence.get(transaction_id, 0) + 1
            prior_revisions[adjustment_id] = revision_sequence[transaction_id]
    groups = {}
    items = []
    for adjustment, tx, line, source, is_backpost in unit_rows:
        if unit == "Transaction":
            created_event = aliased(AuditEvent)
            linked = and_(
                created_event.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                case_creation_mentions_transaction(db, tx.id, created_event),
            )
            linked_errors = (
                select(ExceptionRow.id)
                .join(Case, Case.id == ExceptionRow.case_id)
                .join(created_event, created_event.case_id == Case.id)
                .where(linked)
            )
            active = and_(Case.status != "Closed", ExceptionRow.status.not_in(("Overridden", "Closed", "Resolved")))
            if await db.scalar(select(_blocking_error_exists(db, linked_errors.where(active), destination.name))):
                continue
        if not tx.transaction_number or not tx.transaction_number.isdigit() or len(tx.transaction_number) > 10:
            raise HTTPException(status_code=422, detail="SIMT requires a numeric transaction number of at most 10 digits.")
        source_system = (source.source_system if source else "").strip().upper()
        pos_origin = source_system in {"POS", "POS_FEED"}
        manual_origin = source_system in {"MANUAL", "MANUALADJUSTMENT", "MANUAL_ADJUSTMENT"}
        if not (pos_origin or manual_origin):
            raise HTTPException(status_code=422, detail="SIMT requires a source system mapped to POS or MANUAL.")
        values = adjustment.proposed_values or {}
        before_qty = Decimal(str(values["before_quantity"]))
        after_qty = Decimal(str(values["applied_quantity"]))
        before_gross = Decimal(str(values["before_gross_amount"]))
        after_gross = Decimal(str(values["applied_gross_amount"]))
        if not values.get("before_item_code") or "before_source_attributes" not in values:
            raise HTTPException(status_code=422, detail="SIMT correction is missing its approved item snapshot.")
        attrs = values.get("applied_source_attributes") or values["before_source_attributes"]
        revision_count = prior_revisions[adjustment.id]
        item_type = str(attrs.get("item_number_type") or attrs.get("item_type") or "ITEM").upper()
        item_type = "REF" if item_type == "REF" else "ITEM" if item_type in {"ITEM", "ITM"} else ""
        if not item_type:
            raise HTTPException(status_code=422, detail="SIMT item number type must map to ITEM or REF.")
        sales_type = str(attrs.get("sales_type") or "R").strip().upper()
        sales_type = {"REGULAR": "R", "REGULAR SALE": "R", "EXTERNAL": "E", "EXTERNAL CO": "E",
                      "IN_STORE": "I", "IN STORE CO": "I", "IN-STORE": "I"}.get(sales_type, sales_type)
        if sales_type not in {"R", "E", "I"}:
            raise HTTPException(status_code=422, detail="SIMT sales type must map to Regular, External, or In-Store.")
        item_attrs = {
            "item_sequence": line.line_no, "item": values["before_item_code"],
            "item_number_type": item_type,
            "item_status": "S" if tx.transaction_type == "Sale" else "R",
            "serial_number": attrs.get("serial_number"), "pack_indicator": attrs.get("pack_indicator"),
            "catchweight_indicator": "Y" if _flag(attrs.get("catchweight")) else "N",
            "standard_uom": attrs.get("standard_uom"), "selling_uom": attrs.get("selling_uom") or attrs.get("selling_unit"),
            "waste_type": attrs.get("waste_type"), "waste_percent": attrs.get("waste_percent"),
            "drop_ship_indicator": "Y" if _flag(attrs.get("drop_ship")) else "N",
            "actual_weight": attrs.get("actual_weight"), "reason_code": attrs.get("reason_code") or line.return_reason,
            "sales_type": sales_type, "customer_order_number": attrs.get("customer_order_number") or attrs.get("customer_order_no"),
            "customer_order_type": attrs.get("customer_order_type"), "fulfillment_order_number": attrs.get("fulfillment_order_number"),
            "unit_retail": str(values.get("applied_unit_price") or values["before_unit_price"]),
        }
        transaction_key = adjustment.id
        groups[transaction_key] = {
            "store_id": tx.store_id, "business_date": tx.business_date,
            "file_create_date": adjustment.reviewed_at.strftime("%Y%m%d%H%M%S"),
            "transaction_number": tx.transaction_number, "revision_number": revision_count,
            "transaction_date": tx.event_timestamp.strftime("%Y%m%d%H%M%S"),
            "transaction_type": "SALES" if tx.transaction_type == "Sale" else "RETURN",
            "pos_indicator": "Y" if pos_origin else "N",
            "items": [
                {**item_attrs, "quantity": str(-before_qty), "sales_value": str(-before_gross)},
                {**item_attrs, "quantity": str(after_qty), "sales_value": str(after_gross)},
            ],
            "backpost": bool(is_backpost),
        }
        items.append((adjustment.id, "v1", {"record_ref": f"{tx.transaction_number}:{revision_count}",
                                             "store_id": tx.store_id, "business_date": tx.business_date,
                                             "backpost": bool(is_backpost)}))
    return list(groups.values()), items, None, None
