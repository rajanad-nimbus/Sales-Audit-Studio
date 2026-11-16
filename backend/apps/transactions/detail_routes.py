"""Detailed transaction, return lineage, and related-record endpoints."""

import json
from decimal import Decimal
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy import case as sql_case
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.lineage import case_creation_mentions_transaction
from apps.cases.models import Case
from apps.cases.models import Exception as DBException
from apps.controls.foundation.models import FoundationReference
from apps.controls.foundation.product_effectivity import (
    ITEM_LEVELS,
    PRODUCT_REFERENCE_CATEGORIES,
    item_check,
    preferred_product_references,
)
from apps.corrections.history import build_history
from apps.corrections.models import TransactionAdjustment
from apps.csv_export import csv_row
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.audit_rules import NON_MERCHANDISE
from apps.ingest.models import SourceRecord
from apps.security import scope
from apps.security.authentication import require_role
from apps.security.sensitive_data import (
    mask_pan_value,
    redact_sensitive_fields,
    redact_sensitive_preview,
)
from apps.store_days.models import StoreDay
from apps.system.options import credit_card_number_mask
from apps.transactions import detail as detail_math
from apps.transactions.customer_attributes import redact_customer_attributes
from apps.transactions.customer_details import (
    mask_customer_detail_payload,
    mask_customer_details_preview,
    redact_customer_details,
)
from apps.transactions.limits import (
    MAX_PAYLOAD_CHARS as MAX_PAYLOAD_CHARS,
)
from apps.transactions.limits import (
    MAX_RELATED_CASES as MAX_RELATED_CASES,
)
from apps.transactions.limits import (
    MAX_RELATED_RETURNS as MAX_RELATED_RETURNS,
)
from apps.transactions.limits import (
    MAX_RETURN_ITEM_ROWS as MAX_RETURN_ITEM_ROWS,
)
from apps.transactions.limits import (
    MAX_TRANSACTION_ADJUSTMENTS as MAX_TRANSACTION_ADJUSTMENTS,
)
from apps.transactions.limits import (
    MAX_TRANSACTION_DETAIL_EXPORT_ROWS as MAX_TRANSACTION_DETAIL_EXPORT_ROWS,
)
from apps.transactions.limits import (
    MAX_TRANSACTION_DETAIL_ROWS as MAX_TRANSACTION_DETAIL_ROWS,
)
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from apps.transactions.returns import fmt_qty as fmt_qty
from apps.transactions.returns import return_context as return_context
from apps.transactions.views import (
    mask_customer_id,
    redact_customer_id_preview,
    redact_customer_ids,
    row_view,
)
from apps.transactions.views import (
    paid_out_details as resolve_paid_out_details,
)

router = APIRouter(tags=["Transactions"])


def decode_payload(raw: bytes | None, *, reveal_customer_details: bool = False) -> dict:
    if not raw:
        return {"text": None, "truncated": False}
    truncated = len(raw) > MAX_PAYLOAD_CHARS
    text = raw[:MAX_PAYLOAD_CHARS].decode("utf-8", errors="replace")
    if truncated:
        text = redact_customer_id_preview(text)
        if not reveal_customer_details:
            text = mask_customer_details_preview(text)
    try:
        if truncated:
            text = redact_sensitive_preview(text)
        else:
            text = json.dumps(
                redact_sensitive_fields(
                    redact_customer_ids(
                        json.loads(text)
                        if reveal_customer_details
                        else mask_customer_detail_payload(json.loads(text))
                    )
                ),
                indent=2,
                default=str,
            )
    except ValueError:
        text = redact_sensitive_preview(redact_customer_id_preview(text))
        if not reveal_customer_details:
            text = mask_customer_details_preview(text)
    return {
        "text": text[:MAX_PAYLOAD_CHARS],
        "truncated": truncated or len(text) > MAX_PAYLOAD_CHARS,
    }


BRIEF_ROWS = 5
AUDIT_TRAIL_PAGE_SIZE_MAX = 100
MAX_TRANSACTION_ERRORS = 100
MAX_LINKED_TRANSACTIONS = 20


def linked_transaction_type(transaction: CanonicalTransaction, related: CanonicalTransaction) -> str:
    payment_matches = bool(transaction.payment_reference) and transaction.payment_reference in {
        related.payment_reference,
        related.settlement_reference,
    }
    settlement_matches = bool(transaction.settlement_reference) and transaction.settlement_reference in {
        related.payment_reference,
        related.settlement_reference,
    }
    same_field_match = (
        transaction.payment_reference == related.payment_reference
        or transaction.settlement_reference == related.settlement_reference
    )
    if payment_matches and settlement_matches:
        return "both"
    if payment_matches:
        return "payment" if same_field_match else "cross_field"
    return "settlement" if same_field_match else "cross_field"


async def linked_transaction_page(
    db: AsyncSession,
    transaction: CanonicalTransaction,
    user: dict,
    *,
    offset: int = 0,
    limit: int = MAX_LINKED_TRANSACTIONS,
) -> tuple[list[dict], bool]:
    refs = [value for value in (transaction.payment_reference, transaction.settlement_reference) if value]
    if not refs:
        return [], False

    payment_reference_match = (
        or_(
            CanonicalTransaction.payment_reference == transaction.payment_reference,
            CanonicalTransaction.settlement_reference == transaction.payment_reference,
        )
        if transaction.payment_reference
        else False
    )
    settlement_reference_match = (
        or_(
            CanonicalTransaction.payment_reference == transaction.settlement_reference,
            CanonicalTransaction.settlement_reference == transaction.settlement_reference,
        )
        if transaction.settlement_reference
        else False
    )
    reference_priority = sql_case(
        (payment_reference_match, 0),
        (settlement_reference_match, 1),
        else_=2,
    )
    query = scope.restrict(
        select(CanonicalTransaction, SourceRecord).outerjoin(
            SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id
        ),
        user,
        CanonicalTransaction.store_id,
    )
    rows = (
        await db.execute(
            query.where(
                CanonicalTransaction.id != transaction.id,
                or_(
                    CanonicalTransaction.payment_reference.in_(refs),
                    CanonicalTransaction.settlement_reference.in_(refs),
                ),
            )
            .order_by(
                reference_priority,
                CanonicalTransaction.event_timestamp,
                CanonicalTransaction.id,
            )
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    return (
        [
            {
                **row_view(related, source_record),
                "link_type": linked_transaction_type(transaction, related),
            }
            for related, source_record in rows[:limit]
        ],
        len(rows) > limit,
    )


@router.get("/{transaction_id}/audit-trail")
async def transaction_audit_trail(
    transaction_id: str,
    page: int = Query(default=1, ge=1, le=100000),
    page_size: int = Query(default=50, ge=1, le=AUDIT_TRAIL_PAGE_SIZE_MAX),
    format: Literal["json", "csv"] = Query(default="json"),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    export_page: Annotated[int, Query(ge=1, le=100000)] = 1,
    export_page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Review transaction comments, related case decisions and correction history."""
    tx = await db.get(CanonicalTransaction, transaction_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)

    candidate_case_ids = select(AuditEvent.case_id).where(
        AuditEvent.event_type == "CASE_CREATED", case_creation_mentions_transaction(db, tx.id)
    )
    case_query = scope.restrict(
        select(Case.id).where(Case.id.in_(candidate_case_ids)), user, Case.store_id
    )
    case_ids = list((await db.execute(case_query)).scalars())
    adjustment_ids = list(
        (
            await db.execute(
                select(TransactionAdjustment.id).where(
                    TransactionAdjustment.transaction_id == tx.id
                )
            )
        )
        .scalars()
        .all()
    )
    filters = [(AuditEvent.object_type == "Transaction") & (AuditEvent.object_id == tx.id)]
    if case_ids:
        filters.append(AuditEvent.case_id.in_(case_ids))
    if adjustment_ids:
        filters.append(
            (AuditEvent.object_type == "TransactionAdjustment")
            & AuditEvent.object_id.in_(adjustment_ids)
        )
    base = select(AuditEvent).where(or_(*filters))
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    if format == "csv":
        if total > MAX_TRANSACTION_DETAIL_EXPORT_ROWS:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Audit trail contains {total:,} events; limit is "
                    f"{MAX_TRANSACTION_DETAIL_EXPORT_ROWS:,}."
                ),
            )

        async def generate():
            columns = (
                "event_id",
                "audit_sequence",
                "event_type",
                "actor",
                "object_type",
                "object_id",
                "case_id",
                "description",
                "before",
                "after",
                "created_at",
            )
            yield csv_row(columns)
            stream = await db.stream(
                base.order_by(AuditEvent.seq.desc(), AuditEvent.id.desc()).execution_options(
                    yield_per=500
                )
            )
            try:
                async for event in stream.scalars():
                    safe_states = redact_sensitive_fields(
                        {"before": event.before_state, "after": event.after_state}
                    )
                    yield csv_row(
                        (
                            event.id,
                            event.seq,
                            event.event_type,
                            event.actor,
                            event.object_type,
                            event.object_id,
                            event.case_id,
                            event.action_description,
                            json.dumps(safe_states["before"], ensure_ascii=False, default=str),
                            json.dumps(safe_states["after"], ensure_ascii=False, default=str),
                            event.created_at.isoformat(),
                        )
                    )
            finally:
                await stream.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="transaction-audit-trail.csv"'},
        )
    rows = (
        (
            await db.execute(
                base.order_by(AuditEvent.seq.desc(), AuditEvent.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    line_ids = select(TransactionLine.id).where(TransactionLine.transaction_id == tx.id)
    adjustment_ids_for_export = select(TransactionAdjustment.id).where(
        TransactionAdjustment.transaction_id == tx.id
    )
    export_identity = or_(
        and_(ExportItem.dataset == "audited_transactions", ExportItem.object_id == tx.id),
        and_(
            ExportItem.dataset.in_(("oracle_poslog", "rms_posu", "inventory_reservations")),
            ExportItem.object_id.in_(line_ids),
        ),
        and_(
            ExportItem.dataset.in_(("transaction_corrections", "sim_revisions")),
            ExportItem.object_id.in_(adjustment_ids_for_export),
        ),
    )
    export_rows = (
        await db.execute(
            select(ExportItem, ExportBatch, ExportDestination.name)
            .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
            .join(ExportDestination, ExportDestination.id == ExportItem.destination_id)
            .where(export_identity)
            .order_by(ExportBatch.created_at.desc(), ExportItem.id.desc())
            .offset((export_page - 1) * export_page_size)
            .limit(export_page_size + 1)
        )
    ).all()
    export_revisions_truncated = len(export_rows) > export_page_size
    export_revisions = [
        {
            "id": item.id,
            "batch_id": batch.id,
            "destination": destination_name,
            "dataset": item.dataset,
            "object_version": item.object_version,
            "item_status": item.state,
            "batch_status": batch.status,
            "created_at": batch.created_at,
            "sent_at": batch.sent_at,
            "acknowledged_at": batch.acked_at,
            "delivered_at": item.delivered_at,
            "retries": batch.retries,
            "response_code": batch.response_code,
        }
        for item, batch, destination_name in export_rows[:export_page_size]
    ]
    return redact_sensitive_fields(
        {
            "transaction_id": tx.id,
            "items": [
                {
                    "id": event.id,
                    "seq": event.seq,
                    "event_type": event.event_type,
                    "actor": event.actor,
                    "object_type": event.object_type,
                    "object_id": event.object_id,
                    "case_id": event.case_id,
                    "description": event.action_description,
                    "before": event.before_state,
                    "after": event.after_state,
                    "created_at": event.created_at,
                }
                for event in rows
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": max(1, -(-total // page_size)),
            "export_revisions": export_revisions,
            "export_revisions_truncated": export_revisions_truncated,
            "export_revisions_page": export_page,
            "export_revisions_page_size": export_page_size,
        }
    )


@router.get("/{transaction_id}/brief")
async def transaction_brief(
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """What an opened row of the transaction list shows: how it was paid, a few lines, the tax.

    The full detail page also loads the source record and related cases; a list row needs only this,
    and only a few of each kind, so it stays small for a transaction with hundreds of lines.
    """
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)

    line_count = (
        await db.execute(
            select(func.count())
            .select_from(TransactionLine)
            .where(TransactionLine.transaction_id == tx.id)
        )
    ).scalar_one()
    lines = (
        (
            await db.execute(
                select(TransactionLine)
                .where(TransactionLine.transaction_id == tx.id)
                .order_by(TransactionLine.line_no)
                .limit(BRIEF_ROWS)
            )
        )
        .scalars()
        .all()
    )
    tenders = (
        (
            await db.execute(
                select(TransactionTender)
                .where(TransactionTender.transaction_id == tx.id)
                .order_by(TransactionTender.id)
                .limit(BRIEF_ROWS)
            )
        )
        .scalars()
        .all()
    )
    taxes = (
        (
            await db.execute(
                select(TransactionTax)
                .where(TransactionTax.transaction_id == tx.id)
                .order_by(TransactionTax.tax_code)
                .limit(BRIEF_ROWS)
            )
        )
        .scalars()
        .all()
    )
    discount_count = (
        await db.execute(
            select(func.count())
            .select_from(TransactionDiscount)
            .where(TransactionDiscount.transaction_id == tx.id)
        )
    ).scalar_one()
    corrections = (
        await db.execute(
            select(func.count())
            .select_from(TransactionAdjustment)
            .where(TransactionAdjustment.transaction_id == tx.id)
        )
    ).scalar_one()
    return redact_sensitive_fields(
        {
            "id": tx.id,
            "currency": tx.currency,
            "detail_status": tx.detail_status,
            "original_reference": tx.original_reference,
            "return_reason": tx.return_reason,
            "customer_id": mask_customer_id(tx.customer_id),
            "customer_identification_type": tx.customer_identification_type,
            "customer_details": redact_customer_details(tx.customer_details or {})
            if user["role"] in {"finance", "it"}
            else {},
            "customer_attributes": redact_customer_attributes(tx.customer_attributes or {}) or {}
            if user["role"] in {"finance", "it"}
            else {},
            "cashier_id": tx.cashier_id,
            "salesperson_id": tx.salesperson_id,
            "user_references": tx.user_references,
            "transaction_number": tx.transaction_number,
            "line_count": line_count,
            "lines": [
                {
                    "line_no": line.line_no,
                    "item_code": line.item_code,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "original_unit_price": line.original_unit_price,
                    "price_override_reason": line.price_override_reason,
                    "source_attributes": line.source_attributes,
                    "gross_amount": line.gross_amount,
                }
                for line in lines
            ],
            "tenders": [
                {
                    "id": t.id,
                    "tender_type": t.tender_type,
                    "amount": t.amount,
                    "reference": t.reference,
                    "authorization": t.authorization,
                    "source_attributes": t.source_attributes,
                }
                for t in tenders
            ],
            "taxes": [
                {
                    "tax_code": t.tax_code,
                    "tax_name": t.tax_name,
                    "rate": t.rate,
                    "tax_amount": t.tax_amount,
                }
                for t in taxes
            ],
            "discount_count": discount_count,
            "corrections": corrections,
        }
    )


@router.get("/{transaction_id}/changes")
async def transaction_changes(
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Every correction to this transaction with the value before and after, oldest first."""
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    recorded_tax = (
        await db.execute(
            select(func.coalesce(func.sum(TransactionTax.tax_amount), 0)).where(
                TransactionTax.transaction_id == tx.id
            )
        )
    ).scalar_one()
    adjustments = (
        (
            await db.execute(
                select(TransactionAdjustment)
                .where(TransactionAdjustment.transaction_id == tx.id)
                .order_by(TransactionAdjustment.created_at, TransactionAdjustment.id)
                .limit(MAX_TRANSACTION_ADJUSTMENTS + 1)
            )
        )
        .scalars()
        .all()
    )
    line_items = (
        await db.execute(
            select(
                TransactionLine.line_no,
                TransactionLine.item_code,
                TransactionLine.source_attributes,
            )
            .where(TransactionLine.transaction_id == tx.id)
            .order_by(TransactionLine.line_no)
            .limit(10_001)
        )
    ).all()
    initial_items = {str(line_no): item_code for line_no, item_code, _ in line_items}
    initial_item_reference_attributes = {
        str(line_no): dict(attributes or {}) for line_no, _, attributes in line_items
    }
    discount_rows = (
        (
            await db.execute(
                select(TransactionDiscount)
                .where(TransactionDiscount.transaction_id == tx.id)
                .order_by(TransactionDiscount.id)
                .limit(10_001)
            )
        )
        .scalars()
        .all()
    )
    initial_discounts = {
        row.id: {
            "kind": row.kind,
            "code": row.code,
            "description": row.description,
            "line_no": row.line_no,
            "amount": row.amount,
        }
        for row in discount_rows[:10_000]
    }
    tender_rows = (
        await db.execute(
            select(
                TransactionTender.id,
                TransactionTender.tender_type,
                TransactionTender.reference,
                TransactionTender.source_attributes,
            )
            .where(TransactionTender.transaction_id == tx.id)
            .order_by(TransactionTender.id)
            .limit(10_001)
        )
    ).all()
    initial_tenders = {
        tender_id: {"tender_type": tender_type, "reference": reference}
        for tender_id, tender_type, reference, _ in tender_rows
    }
    initial_tender_reference_attributes = {
        tender_id: dict(attributes or {})
        for tender_id, _, _, attributes in tender_rows
    }
    initial_tender_type = tx.tender_type
    initial_reference = tx.payment_reference
    initial_customer_id = mask_customer_id(tx.customer_id)
    initial_customer_identification_type = tx.customer_identification_type
    initial_customer_details = dict(tx.customer_details or {})
    initial_cashier_id = tx.cashier_id
    initial_salesperson_id = tx.salesperson_id
    initial_user_references = dict(tx.user_references or {})
    history_source = (
        await db.get(SourceRecord, tx.source_record_id) if tx.source_record_id else None
    )
    initial_paid_out_details = resolve_paid_out_details(tx, history_source)
    initial_customer_attributes = dict(tx.customer_attributes or {})
    applied_adjustments = sorted(
        (row for row in adjustments if row.status == "Approved"),
        key=lambda row: (row.reviewed_at or row.created_at, row.id),
        reverse=True,
    )
    for adjustment in applied_adjustments:
        values = adjustment.proposed_values if isinstance(adjustment.proposed_values, dict) else {}
        if (
            adjustment.adjustment_type == "Item"
            and values.get("line_no") is not None
            and values.get("before_item_code") is not None
        ):
            initial_items[str(values["line_no"])] = values["before_item_code"]
        if adjustment.adjustment_type == "Discount":
            operation = values.get("operation", "update")
            if operation == "add":
                initial_discounts.pop(values.get("created_discount_id") or adjustment.id, None)
            elif values.get("discount_id"):
                initial_discounts[values["discount_id"]] = {
                    field: values.get(f"before_{field}")
                    for field in ("kind", "code", "description", "line_no", "amount")
                }
        if adjustment.adjustment_type == "Tender" and values.get("before_tender_type") is not None:
            if values.get("tender_id"):
                initial_tenders.setdefault(values["tender_id"], {})["tender_type"] = values[
                    "before_tender_type"
                ]
            if values.get("updates_header") or not values.get("tender_id"):
                initial_tender_type = values["before_tender_type"]
        if adjustment.adjustment_type == "Reference" and "before_reference" in values:
            if values.get("tender_id"):
                initial_tenders.setdefault(values["tender_id"], {})["reference"] = values[
                    "before_reference"
                ]
            if values.get("updates_header") or not values.get("tender_id"):
                initial_reference = values["before_reference"]
        if adjustment.adjustment_type == "Customer":
            if "before_customer_id" in values:
                initial_customer_id = mask_customer_id(values.get("before_customer_id"))
            if "before_customer_identification_type" in values:
                initial_customer_identification_type = values.get(
                    "before_customer_identification_type"
                )
        if adjustment.adjustment_type == "Employee":
            if "before_cashier_id" in values:
                initial_cashier_id = values["before_cashier_id"]
            if "before_salesperson_id" in values:
                initial_salesperson_id = values["before_salesperson_id"]
        if adjustment.adjustment_type == "UserReference":
            reference_field = values.get("reference_field")
            if reference_field:
                if values.get("before_value"):
                    initial_user_references[reference_field] = values["before_value"]
                else:
                    initial_user_references.pop(reference_field, None)
        if adjustment.adjustment_type == "DetailReference":
            reference_field = values.get("reference_field")
            if reference_field:
                if values.get("level") == "Item":
                    target = initial_item_reference_attributes.setdefault(
                        str(values.get("line_no")), {}
                    )
                else:
                    target = initial_tender_reference_attributes.setdefault(
                        values.get("tender_id"), {}
                    )
                before_value = values.get("before_value")
                if before_value is None:
                    target.pop(reference_field, None)
                else:
                    target[reference_field] = before_value
        if adjustment.adjustment_type == "PaidOutDetail":
            field_name = values.get("field")
            if field_name:
                if values.get("before_value"):
                    initial_paid_out_details[field_name] = values["before_value"]
                else:
                    initial_paid_out_details.pop(field_name, None)
        if adjustment.adjustment_type == "CustomerAttribute":
            attribute_type = values.get("attribute_type")
            if attribute_type and "before_value" in values:
                if values["before_value"] is None:
                    initial_customer_attributes.pop(attribute_type, None)
                else:
                    initial_customer_attributes[attribute_type] = values["before_value"]
        if adjustment.adjustment_type == "Customer" and "before_customer_details" in values:
            initial_customer_details = dict(values["before_customer_details"] or {})
    initial_customer_attributes = redact_customer_attributes(initial_customer_attributes) or {}
    history = build_history(
        {
            "amount": tx.signed_amount,
            "tax": Decimal(recorded_tax),
            "tender": initial_tender_type,
            "reference": initial_reference,
            "customer_id": initial_customer_id,
            "customer_identification_type": initial_customer_identification_type,
            "customer_details": redact_customer_details(initial_customer_details) or {},
            "cashier_id": initial_cashier_id,
            "salesperson_id": initial_salesperson_id,
            "user_references": redact_sensitive_fields(initial_user_references),
            "paid_out_details": redact_sensitive_fields(initial_paid_out_details),
            "customer_attributes": initial_customer_attributes,
            "items": initial_items,
            "item_reference_attributes": initial_item_reference_attributes,
            "discounts": initial_discounts,
            "tenders": initial_tenders,
            "tender_reference_attributes": initial_tender_reference_attributes,
        },
        adjustments[:MAX_TRANSACTION_ADJUSTMENTS],
    )
    history["truncated"] = len(adjustments) > MAX_TRANSACTION_ADJUSTMENTS
    history["currency"] = tx.currency
    if user["role"] not in {"finance", "it"}:
        for state_name in ("original", "current"):
            history[state_name]["customer_attributes"] = {}
            history[state_name]["customer_details"] = {}
        for change in history["changes"]:
            if change["adjustment_type"] == "Customer":
                change["before"]["customer_details"] = {}
                change["after"]["customer_details"] = {}
            if change["adjustment_type"] == "CustomerAttribute":
                change["field"] = "Customer attribute"
                change["before"] = "••••" if change["before"] is not None else None
                change["after"] = "••••" if change["after"] is not None else None
    return redact_sensitive_fields(history)


async def line_item_checks(db: AsyncSession, tx, lines) -> dict[str, str]:
    """Item-hierarchy check for each merchandise line on a page, keyed by line id.

    Tells a reviewer why a line fails the unknown-item check: a style sold instead of a SKU,
    a barcode with no SKU behind it, or a code missing from the catalog.
    """
    codes = {line.item_code for line in lines if line.item_code not in NON_MERCHANDISE}
    if not lines or not await db.scalar(
        select(
            exists().where(
                FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                FoundationReference.active.is_(True),
            )
        )
    ):
        return {}
    catalog: dict = {}
    pending = {code for code in codes if code.strip()}
    for _ in ITEM_LEVELS:
        if not pending:
            break
        found = preferred_product_references(
            (
                await db.execute(
                    select(FoundationReference).where(
                        FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                        FoundationReference.code.in_(pending),
                    )
                )
            )
            .scalars()
            .all()
        )
        catalog.update(found)
        pending = {
            str((row.attributes or {}).get("item_parent") or "").strip()
            for row in found.values()
        } - set(catalog) - {""}
    checks = {}
    for line in lines:
        if line.item_code in NON_MERCHANDISE:
            continue
        reason = item_check(catalog, line.item_code, tx.business_date)
        if reason:
            checks[line.id] = reason
    return checks


@router.get("/{transaction_id}/lines")
async def transaction_lines(
    transaction_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    q: str | None = Query(None, max_length=100),
    only: Literal["discounted", "price_override", "returned"] | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """One page of a transaction's item lines, searchable and filterable.

    The detail page shows a basket of hundreds or thousands of lines a page at a time, so the reviewer
    can find a line by item code or description, or narrow to the lines that need a look (discounted,
    price overridden, returned) without loading every line, and every line is reachable, not only the
    first few hundred. `counts` gives the size of each filter for the whole basket.
    """
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)

    discounted_line_nos = (
        select(TransactionDiscount.line_no)
        .where(
            TransactionDiscount.transaction_id == tx.id,
            TransactionDiscount.line_no.is_not(None),
        )
        .scalar_subquery()
    )
    is_discounted = TransactionLine.line_no.in_(discounted_line_nos)
    is_override = or_(
        TransactionLine.original_unit_price.is_not(None),
        TransactionLine.price_override_reason.is_not(None),
    )
    is_returned = TransactionLine.return_reason.is_not(None)
    conditions = [TransactionLine.transaction_id == tx.id]
    term = (q or "").strip()
    if term:
        pattern = f"%{term.lower()}%"
        conditions.append(
            or_(
                func.lower(TransactionLine.item_code).like(pattern),
                func.lower(func.coalesce(TransactionLine.description, "")).like(pattern),
            )
        )
    filter_by = {
        "discounted": is_discounted,
        "price_override": is_override,
        "returned": is_returned,
    }

    def count_flag(flag):
        return func.coalesce(func.sum(sql_case((flag, 1), else_=0)), 0)

    total, discounted, price_override, returned = (
        await db.execute(
            select(
                func.count(),
                count_flag(is_discounted),
                count_flag(is_override),
                count_flag(is_returned),
            ).where(*conditions)
        )
    ).one()
    if only:
        conditions.append(filter_by[only])
    lines = (
        (
            await db.execute(
                select(TransactionLine)
                .where(*conditions)
                .order_by(TransactionLine.line_no, TransactionLine.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    line_discounts = (
        dict(
            (
                await db.execute(
                    select(TransactionDiscount.line_no, func.sum(TransactionDiscount.amount))
                    .where(
                        TransactionDiscount.transaction_id == tx.id,
                        TransactionDiscount.line_no.in_([line.line_no for line in lines]),
                    )
                    .group_by(TransactionDiscount.line_no)
                )
            ).all()
        )
        if lines
        else {}
    )
    counts = {
        "all": total,
        "discounted": discounted,
        "price_override": price_override,
        "returned": returned,
    }
    item_checks = await line_item_checks(db, tx, lines)
    # Same redaction as the detail page, so POS item attributes never reveal more here.
    return redact_sensitive_fields(
        {
            "items": [
                {
                    "line_no": line.line_no,
                    "item_code": line.item_code,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "original_unit_price": line.original_unit_price,
                    "price_override_reason": line.price_override_reason,
                    "source_attributes": line.source_attributes,
                    "gross_amount": line.gross_amount,
                    "tax_code": line.tax_code,
                    "tax_rate": line.tax_rate,
                    "tax_amount": line.tax_amount,
                    "discount_amount": line_discounts.get(line.line_no, Decimal("0")),
                    "return_reason": line.return_reason,
                    "item_check": item_checks.get(line.id),
                }
                for line in lines
            ],
            "total": counts[only] if only else total,
            "counts": counts,
            "offset": offset,
            "limit": limit,
        }
    )


@router.get("/{transaction_id}/item-lines")
async def transaction_item_lines(
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """List item lines for governed item and line-tax corrections, beyond the detail preview."""
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    rows = (
        await db.execute(
            select(
                TransactionLine.id,
                TransactionLine.line_no,
                TransactionLine.item_code,
                TransactionLine.quantity,
                TransactionLine.unit_price,
                TransactionLine.description,
                TransactionLine.source_attributes,
                TransactionLine.tax_code,
                TransactionLine.tax_rate,
                TransactionLine.tax_amount,
            )
            .where(TransactionLine.transaction_id == tx.id)
            .order_by(TransactionLine.line_no)
            .limit(10_001)
        )
    ).all()
    return {
        "items": [
            {
                "id": detail_id,
                "line_no": line_no,
                "item_code": item_code,
                "quantity": quantity,
                "unit_price": unit_price,
                "description": description,
                "source_attributes": redact_sensitive_fields(source_attributes or {}),
                "tax_code": tax_code,
                "tax_rate": tax_rate,
                "tax_amount": tax_amount,
            }
            for detail_id, line_no, item_code, quantity, unit_price, description, source_attributes, tax_code, tax_rate, tax_amount in rows[:10_000]
        ],
        "truncated": len(rows) > 10_000,
    }


@router.get("/{transaction_id}/tender-lines")
async def transaction_tender_lines(
    transaction_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(10_000, ge=1, le=10_000),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """List tender details for corrections that need to target one payment in a split tender."""
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    mask_character = await credit_card_number_mask(db)
    rows = (
        await db.execute(
            select(
                TransactionTender.id,
                TransactionTender.tender_type,
                TransactionTender.amount,
                TransactionTender.reference,
                TransactionTender.authorization,
                TransactionTender.source_attributes,
            )
            .where(TransactionTender.transaction_id == tx.id)
            .order_by(TransactionTender.id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    has_more = len(rows) > limit
    return {
        "items": [
            {
                "id": tender_id,
                "tender_type": tender_type,
                "amount": amount,
                "reference": mask_pan_value(reference, mask_character),
                "authorization": mask_pan_value(authorization, mask_character),
                "source_attributes": redact_sensitive_fields(source_attributes or {}, mask_character),
            }
            for tender_id, tender_type, amount, reference, authorization, source_attributes in rows[:limit]
        ],
        "truncated": has_more,
        "offset": offset,
        "limit": limit,
    }


@router.get("/{transaction_id}/tax-lines")
async def transaction_tax_lines(
    transaction_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(10_000, ge=1, le=10_000),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """List tax summary rows for a governed tax detail correction."""
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    rows = (
        (
            await db.execute(
                select(TransactionTax)
                .where(TransactionTax.transaction_id == tx.id)
                .order_by(TransactionTax.tax_code, TransactionTax.id)
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "tax_code": row.tax_code,
                "tax_name": row.tax_name,
                "rate": row.rate,
                "taxable_amount": row.taxable_amount,
                "tax_amount": row.tax_amount,
            }
            for row in rows[:limit]
        ],
        "truncated": len(rows) > limit,
        "offset": offset,
        "limit": limit,
    }


@router.get("/{transaction_id}/discount-lines")
async def transaction_discount_lines(
    transaction_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(10_000, ge=1, le=10_000),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """List discount rows that can be targeted by a governed correction."""
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    rows = (
        (
            await db.execute(
                select(TransactionDiscount)
                .where(TransactionDiscount.transaction_id == tx.id)
                .order_by(
                    TransactionDiscount.line_no.nulls_last(),
                    TransactionDiscount.kind,
                    TransactionDiscount.id,
                )
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "kind": row.kind,
                "code": row.code,
                "description": row.description,
                "line_no": row.line_no,
                "amount": row.amount,
            }
            for row in rows[:limit]
        ],
        "truncated": len(rows) > limit,
        "offset": offset,
        "limit": limit,
    }


@router.get("/{transaction_id}/detail/{section}.csv")
async def export_transaction_detail_section(
    transaction_id: str,
    section: Literal["items", "discounts", "taxes", "tenders"],
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Stream every row in one transaction detail section, beyond the screen preview."""
    transaction = await db.get(CanonicalTransaction, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, transaction.store_id)

    section_model = {
        "items": TransactionLine,
        "discounts": TransactionDiscount,
        "taxes": TransactionTax,
        "tenders": TransactionTender,
    }[section]
    count = await db.scalar(
        select(func.count())
        .select_from(section_model)
        .where(section_model.transaction_id == transaction.id)
    )
    if count and count > MAX_TRANSACTION_DETAIL_EXPORT_ROWS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"This section contains {count:,} rows; the export limit is "
                f"{MAX_TRANSACTION_DETAIL_EXPORT_ROWS:,}."
            ),
        )

    if section == "items":
        line_discounts = (
            select(
                TransactionDiscount.line_no.label("line_no"),
                func.sum(TransactionDiscount.amount).label("discount_amount"),
            )
            .where(
                TransactionDiscount.transaction_id == transaction.id,
            )
            .group_by(TransactionDiscount.line_no)
            .subquery()
        )
        query = (
            select(
                TransactionLine.line_no,
                TransactionLine.item_code,
                TransactionLine.description,
                TransactionLine.quantity,
                TransactionLine.unit_price,
                TransactionLine.original_unit_price,
                TransactionLine.price_override_reason,
                TransactionLine.gross_amount,
                TransactionLine.tax_code,
                TransactionLine.tax_rate,
                TransactionLine.tax_amount,
                func.coalesce(line_discounts.c.discount_amount, 0),
                TransactionLine.return_reason,
                TransactionLine.source_attributes,
            )
            .outerjoin(line_discounts, line_discounts.c.line_no == TransactionLine.line_no)
            .where(TransactionLine.transaction_id == transaction.id)
            .order_by(TransactionLine.line_no, TransactionLine.id)
        )
        headers = (
            "Line",
            "Item code",
            "Description",
            "Quantity",
            "Unit price",
            "Original unit price",
            "Price override reason",
            "Gross amount",
            "Tax code",
            "Tax rate",
            "Tax amount",
            "Discount amount",
            "Return reason",
            "POS item attributes",
        )
    elif section == "discounts":
        query = (
            select(
                TransactionDiscount.kind,
                TransactionDiscount.code,
                TransactionDiscount.description,
                TransactionDiscount.line_no,
                TransactionDiscount.amount,
            )
            .where(TransactionDiscount.transaction_id == transaction.id)
            .order_by(
                TransactionDiscount.line_no.nulls_last(),
                TransactionDiscount.kind,
                TransactionDiscount.id,
            )
        )
        headers = ("Kind", "Code", "Description", "Line", "Amount")
    elif section == "taxes":
        query = (
            select(
                TransactionTax.tax_code,
                TransactionTax.tax_name,
                TransactionTax.rate,
                TransactionTax.taxable_amount,
                TransactionTax.tax_amount,
            )
            .where(TransactionTax.transaction_id == transaction.id)
            .order_by(TransactionTax.tax_code, TransactionTax.id)
        )
        headers = ("Tax code", "Tax name", "Rate", "Taxable amount", "Tax amount")
    else:
        query = (
            select(
                TransactionTender.tender_type,
                TransactionTender.amount,
                TransactionTender.reference,
                TransactionTender.authorization,
                TransactionTender.source_attributes,
            )
            .where(TransactionTender.transaction_id == transaction.id)
            .order_by(TransactionTender.tender_type, TransactionTender.id)
        )
        headers = ("Tender type", "Amount", "Reference", "Authorization", "POS tender attributes")
    headers = ("Transaction ID", "Store", "Business date", "Currency", *headers)

    mask_character = await credit_card_number_mask(db) if section == "tenders" else "•"

    async def rows():
        yield csv_row(headers)
        result = await db.stream(query.execution_options(yield_per=1000))
        try:
            async for record in result:
                values = list(record)
                if section == "items":
                    values[-1] = json.dumps(
                        redact_sensitive_fields(values[-1] or {}),
                        sort_keys=True,
                        default=str,
                    )
                elif section == "tenders":
                    values[2] = mask_pan_value(values[2], mask_character)
                    values[3] = mask_pan_value(values[3], mask_character)
                    values[4] = json.dumps(
                        redact_sensitive_fields(values[4] or {}),
                        sort_keys=True,
                        default=str,
                    )
                yield csv_row(
                    (
                        transaction.id,
                        transaction.store_id,
                        transaction.business_date,
                        transaction.currency,
                        *values,
                    )
                )
        finally:
            await result.close()

    return StreamingResponse(
        rows(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="transaction-{transaction.id}-{section}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{transaction_id}/return-items")
async def transaction_return_items(
    transaction_id: str,
    return_id: str | None = Query(None, max_length=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Page through return item comparisons for a return or its original sale."""
    transaction = await db.get(CanonicalTransaction, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, transaction.store_id)

    if transaction.transaction_type == "Return":
        if return_id and return_id != transaction.id:
            raise HTTPException(status_code=404, detail="Return not found for this transaction")
        return_transaction = transaction
        is_comparison = True
    elif transaction.transaction_type == "Sale" and return_id:
        return_query = select(CanonicalTransaction).where(
                CanonicalTransaction.id == return_id,
                CanonicalTransaction.original_transaction_id == transaction.id,
                CanonicalTransaction.transaction_type == "Return",
            )
        return_query = scope.restrict(return_query, user, CanonicalTransaction.store_id)
        return_transaction = await db.scalar(return_query)
        if return_transaction is None:
            raise HTTPException(status_code=404, detail="Return not found for this sale")
        is_comparison = False
    else:
        raise HTTPException(status_code=404, detail="Return not found for this transaction")

    if is_comparison:
        context = await return_context(
            db, return_transaction, user=user, item_offset=offset, item_limit=limit
        )
        return {
            "items": context["items"],
            "offset": offset,
            "limit": limit,
            "total": context["items_total"],
            "has_more": context["items_truncated"],
            "over_returned": context["over_returned"],
        }

    total = await db.scalar(
        select(func.count()).select_from(TransactionLine).where(
            TransactionLine.transaction_id == return_transaction.id
        )
    )
    rows = (
        await db.execute(
            select(TransactionLine)
            .where(TransactionLine.transaction_id == return_transaction.id)
            .order_by(TransactionLine.line_no, TransactionLine.id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).scalars().all()
    return {
        "items": [
            {"item_code": row.item_code, "quantity": fmt_qty(abs(row.quantity))}
            for row in rows[:limit]
        ],
        "offset": offset,
        "limit": limit,
        "total": int(total or 0),
        "has_more": len(rows) > limit,
    }


@router.get("/{transaction_id}/returns")
async def transaction_returns(
    transaction_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Page through returns linked to the original sale."""
    transaction = await db.get(CanonicalTransaction, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if transaction.transaction_type != "Sale":
        raise HTTPException(status_code=404, detail="Sale not found for this transaction")
    scope.require_store(user, transaction.store_id)
    context = await return_context(
        db, transaction, user=user, return_offset=offset, return_limit=limit
    )
    return {
        "items": context["returns"],
        "offset": offset,
        "limit": limit,
        "total": context["returns_total"],
        "has_more": context["returns_truncated"],
        "access_limited": context["returns_access_limited"],
    }


@router.get("/{transaction_id}/related-cases")
async def transaction_related_cases(
    transaction_id: str,
    offset: int = Query(ge=0, le=100000, default=0),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Return a bounded page of cases raised from a transaction or its store day."""
    tx = await db.get(CanonicalTransaction, transaction_id)
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    causal_case_ids = select(AuditEvent.case_id).where(
        AuditEvent.event_type == "CASE_CREATED",
        case_creation_mentions_transaction(db, tx.id),
    )
    causal = Case.id.in_(causal_case_ids)
    query = select(Case, causal.label("is_causal")).where(
        or_(
            causal,
            (Case.store_id == tx.store_id) & (Case.business_date == tx.business_date),
        )
    )
    query = scope.restrict(query, user, Case.store_id).order_by(
        sql_case((causal, 0), else_=1), Case.case_number, Case.id
    )
    cases = (await db.execute(query.offset(offset).limit(MAX_RELATED_CASES + 1))).all()
    return {
        "items": [
            {
                "id": case.id,
                "case_number": case.case_number,
                "case_type": case.case_type,
                "status": case.status,
                "link": ("raised from this transaction" if is_causal else "same store and day"),
            }
            for case, is_causal in cases[:MAX_RELATED_CASES]
        ],
        "has_more": len(cases) > MAX_RELATED_CASES,
    }


@router.get("/{transaction_id}/linked-transactions")
async def transaction_linked_transactions(
    transaction_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(MAX_LINKED_TRANSACTIONS, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Page through transactions sharing a payment or settlement reference."""
    transaction = await db.get(CanonicalTransaction, transaction_id)
    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, transaction.store_id)
    items, has_more = await linked_transaction_page(
        db, transaction, user, offset=offset, limit=limit
    )
    return {"items": items, "offset": offset, "limit": limit, "has_more": has_more}


@router.get("/{transaction_id}")
async def transaction_detail(
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("analyst", "finance", "it")),
):
    user = _
    tx = (
        await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id == transaction_id)
        )
    ).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    scope.require_store(user, tx.store_id)
    store_day_status = await db.scalar(
        select(StoreDay.status).where(
            StoreDay.store_id == tx.store_id,
            StoreDay.business_date == tx.business_date,
        )
    )
    source = (
        (
            await db.execute(select(SourceRecord).where(SourceRecord.id == tx.source_record_id))
        ).scalar_one_or_none()
        if tx.source_record_id
        else None
    )
    exchange_group = None
    if tx.source_transaction_group_id:
        grouped_rows = (
            await db.execute(
                select(CanonicalTransaction, SourceRecord)
                .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                .where(
                    CanonicalTransaction.source_transaction_group_id
                    == tx.source_transaction_group_id,
                    CanonicalTransaction.store_id == tx.store_id,
                    CanonicalTransaction.business_date == tx.business_date,
                    CanonicalTransaction.source_lineage == tx.source_lineage,
                )
                .order_by(CanonicalTransaction.transaction_type, CanonicalTransaction.id)
                .limit(3)
            )
        ).all()
        if (
            len(grouped_rows) == 2
            and {row[0].transaction_type for row in grouped_rows} == {"Sale", "Return"}
            and all(row[0].currency == tx.currency for row in grouped_rows)
        ):
            grouped_ids = [row[0].id for row in grouped_rows]
            tender_rows = (
                await db.execute(
                    select(TransactionTender)
                    .where(TransactionTender.transaction_id.in_(grouped_ids))
                    .order_by(TransactionTender.transaction_id, TransactionTender.id)
                )
            ).scalars().all()
            tenders_by_transaction: dict[str, list[dict]] = {item: [] for item in grouped_ids}
            for tender in tender_rows:
                tenders_by_transaction[tender.transaction_id].append(
                    {"type": tender.tender_type, "amount": tender.amount}
                )
            exchange_group = {
                "source_transaction_group_id": tx.source_transaction_group_id,
                "components": [
                    {
                        "id": transaction.id,
                        "transaction_type": transaction.transaction_type,
                        "amount": transaction.signed_amount,
                        "currency": transaction.currency,
                        "source_record_id": source_record.source_record_id if source_record else None,
                        "tenders": tenders_by_transaction[transaction.id],
                    }
                    for transaction, source_record in grouped_rows
                ],
            }
    paid_out_values = resolve_paid_out_details(tx, source)

    # Cases that were raised from this transaction (the case-creation event lists the transactions behind it).
    candidate_case_ids = select(AuditEvent.case_id).where(
        AuditEvent.event_type == "CASE_CREATED", case_creation_mentions_transaction(db, tx.id)
    )
    causal_query = scope.restrict(
        select(Case.id).where(Case.id.in_(candidate_case_ids)), user, Case.store_id
    )
    causal_query = causal_query.order_by(Case.case_number, Case.id).limit(MAX_RELATED_CASES + 1)
    causal_ids = set((await db.execute(causal_query)).scalars())
    related_case_query = (
        select(Case)
        .where(
            or_(
                (Case.id.in_(causal_ids)) if causal_ids else False,
                (Case.store_id == tx.store_id) & (Case.business_date == tx.business_date),
            )
        )
        .order_by(
            sql_case((Case.id.in_(causal_ids), 0), else_=1),
            Case.case_number,
            Case.id,
        )
    )
    related_case_query = scope.restrict(related_case_query, user, Case.store_id).limit(
        MAX_RELATED_CASES + 1
    )
    related_cases = (await db.execute(related_case_query)).scalars().all()
    cases_truncated = len(related_cases) > MAX_RELATED_CASES
    cases = [
        {
            "id": c.id,
            "case_number": c.case_number,
            "case_type": c.case_type,
            "status": c.status,
            "link": "raised from this transaction" if c.id in causal_ids else "same store and day",
        }
        for c in related_cases[:MAX_RELATED_CASES]
    ]
    errors = []
    errors_truncated = False
    if causal_ids:
        error_rows = (
            await db.execute(
                scope.restrict(
                    select(DBException, Case)
                    .join(Case, Case.id == DBException.case_id)
                    .where(DBException.case_id.in_(candidate_case_ids))
                    .order_by(DBException.created_at.desc(), DBException.id)
                    .limit(MAX_TRANSACTION_ERRORS + 1),
                    user,
                    Case.store_id,
                )
            )
        ).all()
        errors_truncated = len(error_rows) > MAX_TRANSACTION_ERRORS
        errors = [
            {
                "id": exception.id,
                "code": exception.exception_type,
                "family": exception.exception_family,
                "detection_origin": exception.detection_origin,
                "severity": exception.severity,
                "confidence": exception.confidence,
                "status": exception.status,
                "close_impact": exception.close_impact,
                "amount": str(exception.exception_amount),
                "case_id": case.id,
                "case_number": case.case_number,
                "case_status": case.status,
            }
            for exception, case in error_rows[:MAX_TRANSACTION_ERRORS]
        ]

    linked, linked_truncated = await linked_transaction_page(db, tx, user)
    adjustment_rows = (
        (
            await db.execute(
                select(TransactionAdjustment)
                .where(TransactionAdjustment.transaction_id == tx.id)
                .order_by(TransactionAdjustment.created_at.desc(), TransactionAdjustment.id)
                .limit(MAX_TRANSACTION_ADJUSTMENTS + 1)
            )
        )
        .scalars()
        .all()
    )
    adjustments_truncated = len(adjustment_rows) > MAX_TRANSACTION_ADJUSTMENTS
    adjustments = adjustment_rows[:MAX_TRANSACTION_ADJUSTMENTS]
    out = row_view(tx, source, reveal_customer_details=user["role"] in {"finance", "it"})
    out["exchange_group"] = exchange_group
    out.update(
        {
            "transaction_subtype": tx.transaction_subtype,
            "settlement_reference": tx.settlement_reference,
            "settlement_date": tx.settlement_date,
            "processing_timestamp": tx.processing_timestamp,
            "store_day_status": store_day_status,
            "channel_id": tx.channel_id,
            "quantity": tx.quantity,
            "source_lineage": tx.source_lineage,
            "disposition": tx.disposition,
            "paid_out_details": paid_out_values,
            "customer_attributes": redact_customer_attributes(tx.customer_attributes or {}) or {}
            if user["role"] in {"finance", "it"}
            else {},
            "reference_field_definitions": [
                {
                    "code": row.code,
                    "name": row.name,
                    "level": row.attributes.get("level"),
                }
                for row in (
                    await db.execute(
                        select(FoundationReference)
                        .where(
                            FoundationReference.category == "ReferenceField",
                            FoundationReference.active.is_(True),
                        )
                        .order_by(FoundationReference.code)
                    )
                )
                .scalars()
                .all()
                if isinstance(row.attributes, dict)
            ],
        }
    )
    out["source"] = (
        None
        if not source
        else {
            "id": source.id,
            "source_system": source.source_system,
            "source_record_id": source.source_record_id,
            "source_version": source.source_version,
            "delivery_id": source.delivery_id,
            "status": source.status,
            "received_at": source.received_at,
            "source_event_time": source.source_event_time,
            "payload_hash": source.payload_hash,
            "quarantine_reason": source.quarantine_reason,
            "payload": decode_payload(
                source.payload, reveal_customer_details=user["role"] in {"finance", "it"}
            ),
        }
    )
    line_count, gross, line_tax = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(TransactionLine.gross_amount), 0),
                func.coalesce(func.sum(TransactionLine.tax_amount), 0),
            ).where(TransactionLine.transaction_id == tx.id)
        )
    ).one()
    discount_count, discount_total = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(TransactionDiscount.amount), 0),
            ).where(TransactionDiscount.transaction_id == tx.id)
        )
    ).one()
    tax_count, tax_total = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(TransactionTax.tax_amount), 0),
            ).where(TransactionTax.transaction_id == tx.id)
        )
    ).one()
    tender_count, tender_total = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(TransactionTender.amount), 0),
            ).where(TransactionTender.transaction_id == tx.id)
        )
    ).one()

    lines = (
        (
            await db.execute(
                select(TransactionLine)
                .where(
                    TransactionLine.transaction_id == tx.id,
                )
                .order_by(TransactionLine.line_no, TransactionLine.id)
                .limit(MAX_TRANSACTION_DETAIL_ROWS + 1)
            )
        )
        .scalars()
        .all()
    )
    discounts = (
        (
            await db.execute(
                select(TransactionDiscount)
                .where(
                    TransactionDiscount.transaction_id == tx.id,
                )
                .order_by(
                    TransactionDiscount.line_no.nulls_last(),
                    TransactionDiscount.kind,
                    TransactionDiscount.id,
                )
                .limit(MAX_TRANSACTION_DETAIL_ROWS + 1)
            )
        )
        .scalars()
        .all()
    )
    taxes = (
        (
            await db.execute(
                select(TransactionTax)
                .where(
                    TransactionTax.transaction_id == tx.id,
                )
                .order_by(TransactionTax.tax_code, TransactionTax.id)
                .limit(MAX_TRANSACTION_DETAIL_ROWS + 1)
            )
        )
        .scalars()
        .all()
    )
    tenders = (
        (
            await db.execute(
                select(TransactionTender)
                .where(
                    TransactionTender.transaction_id == tx.id,
                )
                .order_by(TransactionTender.tender_type, TransactionTender.id)
                .limit(MAX_TRANSACTION_DETAIL_ROWS + 1)
            )
        )
        .scalars()
        .all()
    )
    lines_truncated = line_count > MAX_TRANSACTION_DETAIL_ROWS
    discounts_truncated = discount_count > MAX_TRANSACTION_DETAIL_ROWS
    taxes_truncated = tax_count > MAX_TRANSACTION_DETAIL_ROWS
    tenders_truncated = tender_count > MAX_TRANSACTION_DETAIL_ROWS
    lines, discounts, taxes, tenders = (
        rows[:MAX_TRANSACTION_DETAIL_ROWS] for rows in (lines, discounts, taxes, tenders)
    )
    line_discount_totals = (
        dict(
            (
                await db.execute(
                    select(
                        TransactionDiscount.line_no,
                        func.sum(TransactionDiscount.amount),
                    )
                    .where(
                        TransactionDiscount.transaction_id == tx.id,
                        TransactionDiscount.line_no.in_([line.line_no for line in lines]),
                    )
                    .group_by(TransactionDiscount.line_no)
                )
            ).all()
        )
        if lines
        else {}
    )
    summary = detail_math.check_totals(
        Decimal(gross),
        Decimal(discount_total),
        Decimal(line_tax if line_count else tax_total),
        Decimal(tender_total),
        tx.signed_amount,
        has_lines=line_count > 0,
        has_tenders=tender_count > 0,
    )
    out["detail"] = {
        "status": summary["status"],
        "line_count": line_count,
        "lines_truncated": lines_truncated,
        "lines": [
            {
                "line_no": line.line_no,
                "item_code": line.item_code,
                "description": line.description,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "original_unit_price": line.original_unit_price,
                "price_override_reason": line.price_override_reason,
                "source_attributes": line.source_attributes,
                "gross_amount": line.gross_amount,
                "tax_code": line.tax_code,
                "tax_rate": line.tax_rate,
                "tax_amount": line.tax_amount,
                "discount_amount": line_discount_totals.get(line.line_no, Decimal("0")),
                "return_reason": line.return_reason,
            }
            for line in lines
        ],
        "discount_count": discount_count,
        "discounts_truncated": discounts_truncated,
        "discounts": [
            {
                "id": d.id,
                "kind": d.kind,
                "code": d.code,
                "description": d.description,
                "line_no": d.line_no,
                "amount": d.amount,
            }
            for d in discounts
        ],
        "tax_count": tax_count,
        "taxes_truncated": taxes_truncated,
        "taxes": [
            {
                "id": t.id,
                "tax_code": t.tax_code,
                "tax_name": t.tax_name,
                "rate": t.rate,
                "taxable_amount": t.taxable_amount,
                "tax_amount": t.tax_amount,
            }
            for t in taxes
        ],
        "tender_count": tender_count,
        "tenders_truncated": tenders_truncated,
        "tenders": [
            {
                "tender_type": t.tender_type,
                "amount": t.amount,
                "reference": t.reference,
                "authorization": t.authorization,
                "source_attributes": t.source_attributes,
            }
            for t in tenders
        ],
        "totals": None
        if summary["status"] == "No detail"
        else {
            k: summary[k]
            for k in ("gross", "discounts", "tax", "net", "expected_total", "tendered")
            if k in summary
        },
        "total_variance": summary.get("total_variance"),
        "tender_variance": summary.get("tender_variance"),
    }
    out["returns"] = (
        await return_context(db, tx, user=user)
        if (tx.transaction_type in ("Return", "Sale"))
        else None
    )
    out["cases"], out["cases_truncated"], out["linked_transactions"] = (
        cases,
        cases_truncated,
        linked,
    )
    out["linked_transactions_truncated"] = linked_truncated
    out["errors"], out["errors_truncated"] = errors, errors_truncated
    out["adjustments"] = [
        {
            "id": a.id,
            "adjustment_type": a.adjustment_type,
            "status": a.status,
            "rationale": a.rationale,
            "proposed_by": a.proposed_by,
            "created_at": a.created_at,
        }
        for a in adjustments
    ]
    out["adjustments_truncated"] = adjustments_truncated
    return redact_sensitive_fields(out)
