"""Read-only case endpoints for immutable transaction source lineage."""

import json
from datetime import UTC, datetime
from typing import Annotated

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from apps.audit.models import AuditEvent
from apps.cases.lineage import case_creation_has_transactions, case_transaction_ids_table
from apps.cases.models import Case, EvidenceSnapshot
from apps.cases.models import Exception as AuditException
from apps.ingest.models import SourceRecord
from apps.security import scope
from apps.security.authentication import require_role
from apps.transactions.models import CanonicalTransaction, TransactionLine, TransactionTender

router = APIRouter()


def source_store_identifier(source: SourceRecord | None) -> str | None:
    """Read a Store code from an original POS/OMS payload without guessing from case scope."""
    if source is None or source.source_system.upper() not in {"POS", "OMS"}:
        return None
    try:
        payload = json.loads(source.payload or b"")
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    for key in ("store_id", "store_code"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def source_pos_identifier(source: SourceRecord | None, *keys: str) -> str | None:
    """Read a POS identifier from its preserved payload without normalizing or guessing it."""
    if source is None or source.source_system.upper() != "POS":
        return None
    try:
        payload = json.loads(source.payload or b"")
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


@router.get("/api/cases/{case_id}/related")
async def related_cases(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor_case_number: str | None = None,
    cursor_case_id: str | None = None,
):
    """Find cases linked to the same exact transactions; same-day context is not enough."""
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    if (cursor_case_number is None) != (cursor_case_id is None):
        raise HTTPException(
            status_code=422,
            detail="Both related-case cursor fields must be supplied together",
        )

    has_lineage = (
        await db.execute(
            select(case_creation_has_transactions(db, AuditEvent))
            .where(
                AuditEvent.case_id == case_id,
                AuditEvent.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                case_creation_has_transactions(db, AuditEvent),
            )
            .limit(1)
        )
    ).scalar()
    if not has_lineage:
        return {
            "case_id": case_id,
            "linked": False,
            "items": [],
            "has_more": False,
            "next_cursor": None,
        }

    source_events = aliased(AuditEvent)
    source_ids = case_transaction_ids_table(db, source_events)
    source_transactions = (
        select(source_ids.c.value)
        .select_from(source_events)
        .join(source_ids, true())
        .where(
            source_events.case_id == case_id,
            source_events.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
            case_creation_has_transactions(db, source_events),
        )
        .distinct()
        .subquery()
    )

    related_event = aliased(AuditEvent)
    related_ids = case_transaction_ids_table(db, related_event)
    query = (
        select(
            Case.id,
            Case.case_number,
            Case.case_type,
            Case.status,
            func.count(func.distinct(related_ids.c.value)).label("shared_transaction_count"),
        )
        .select_from(Case)
        .join(related_event, related_event.case_id == Case.id)
        .join(related_ids, true())
        .join(source_transactions, source_transactions.c.value == related_ids.c.value)
        .where(
            Case.id != case_id,
            Case.store_id == case.store_id,
            Case.business_date == case.business_date,
            related_event.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
            case_creation_has_transactions(db, related_event),
        )
        .group_by(Case.id, Case.case_number, Case.case_type, Case.status)
    )
    if cursor_case_number is not None and cursor_case_id is not None:
        query = query.where(
            or_(
                Case.case_number > cursor_case_number,
                and_(Case.case_number == cursor_case_number, Case.id > cursor_case_id),
            )
        )
    query = query.order_by(Case.case_number, Case.id).limit(limit + 1)
    rows = (await db.execute(query)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    related_case_ids = [row.id for row in rows]
    exception_rows = (
        (
            await db.execute(
                select(AuditException.case_id, AuditException.exception_type)
                .where(AuditException.case_id.in_(related_case_ids))
                .order_by(AuditException.case_id, AuditException.exception_type)
            )
        ).all()
        if related_case_ids
        else []
    )
    exception_types: dict[str, list[str]] = {}
    for related_case_id, exception_type in exception_rows:
        exception_types.setdefault(related_case_id, []).append(exception_type)

    return {
        "case_id": case_id,
        "linked": True,
        "items": [
            {
                "case_id": row.id,
                "case_number": row.case_number,
                "case_type": row.case_type,
                "status": row.status,
                "shared_transaction_count": row.shared_transaction_count,
                "exception_types": exception_types.get(row.id, []),
            }
            for row in rows
        ],
        "has_more": has_more,
        "next_cursor": (
            {"case_number": rows[-1].case_number, "case_id": rows[-1].id}
            if has_more and rows
            else None
        ),
    }


@router.get("/api/cases/{case_id}/reconciliation")
async def case_reconciliation(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    cursor_timestamp: datetime | None = None,
    cursor_id: str | None = None,
):
    """Return immutable source-record lineage recorded when a case was raised or updated."""
    if (cursor_timestamp is None) != (cursor_id is None):
        raise HTTPException(
            status_code=422, detail="cursor_timestamp and cursor_id must be provided together"
        )
    if cursor_timestamp is not None and cursor_timestamp.tzinfo is None:
        raise HTTPException(status_code=422, detail="cursor_timestamp must include a timezone")
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    has_linked_transactions = (
        await db.execute(
            select(case_creation_has_transactions(db, AuditEvent))
            .where(
                AuditEvent.case_id == case_id,
                or_(
                    AuditEvent.event_type == "CASE_CREATED", AuditEvent.event_type == "CASE_UPDATED"
                ),
                case_creation_has_transactions(db, AuditEvent),
            )
            .limit(1)
        )
    ).scalar()
    contextual = not bool(has_linked_transactions)
    if has_linked_transactions:
        created_event = aliased(AuditEvent)
        transaction_ids = case_transaction_ids_table(db, created_event)
        # De-duplicate the linked ids, not the joined rows: canonical_transactions has json
        # columns, and Postgres cannot DISTINCT over json.
        linked_ids = (
            select(transaction_ids.c.value)
            .select_from(created_event)
            .join(transaction_ids, true())
            .where(
                created_event.case_id == case_id,
                or_(
                    created_event.event_type == "CASE_CREATED",
                    created_event.event_type == "CASE_UPDATED",
                ),
            )
            .distinct()
            .subquery()
        )
        query = (
            select(CanonicalTransaction, SourceRecord)
            .join(linked_ids, CanonicalTransaction.id == linked_ids.c.value)
            .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .where(CanonicalTransaction.store_id == case.store_id)
        )
    else:
        # Legacy/demo cases cannot claim a causal link; return only relevant context.
        query = (
            select(CanonicalTransaction, SourceRecord)
            .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .where(
                CanonicalTransaction.store_id == case.store_id,
                CanonicalTransaction.business_date == case.business_date,
            )
        )
        # Narrow the context to records the case's evidence actually references.
        snapshots = (
            (
                await db.execute(
                    select(EvidenceSnapshot.evidence_data).where(
                        EvidenceSnapshot.case_id == case_id
                    )
                )
            )
            .scalars()
            .all()
        )
        evidence_ids = {
            rid for data in snapshots for rid in (data or {}).get("source_record_ids", [])
        }
        if evidence_ids:
            query = query.where(CanonicalTransaction.source_record_id.in_(evidence_ids))
        # A case about something missing, such as a day with no orders, has no transaction that
        # caused it: the day's own records are not evidence for it, however much the
        # investigation gathered, so list none rather than the whole store day.
        families = set(
            (
                await db.execute(
                    select(AuditException.exception_family).where(AuditException.case_id == case_id)
                )
            )
            .scalars()
            .all()
        )
        if families and families == {"Non Transactional"}:
            query = query.where(false())
    if cursor_timestamp is not None and cursor_id is not None:
        query = query.where(
            or_(
                CanonicalTransaction.event_timestamp > cursor_timestamp,
                and_(
                    CanonicalTransaction.event_timestamp == cursor_timestamp,
                    CanonicalTransaction.id > cursor_id,
                ),
            )
        )
    rows = (
        await db.execute(
            query.order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id).limit(
                limit + 1
            )
        )
    ).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    transaction_ids = [transaction.id for transaction, _source in rows]
    lines_by_transaction: dict[str, list[dict]] = {}
    tenders_by_transaction: dict[str, list[dict]] = {}
    if transaction_ids:
        lines = (
            (
                await db.execute(
                    select(TransactionLine)
                    .where(TransactionLine.transaction_id.in_(transaction_ids))
                    .order_by(TransactionLine.transaction_id, TransactionLine.line_no)
                )
            )
            .scalars()
            .all()
        )
        for line in lines:
            lines_by_transaction.setdefault(line.transaction_id, []).append(
                {
                    "line_no": line.line_no,
                    "item_code": line.item_code,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "gross_amount": line.gross_amount,
                    "tax_code": line.tax_code,
                    "tax_amount": line.tax_amount,
                }
            )
        tenders = (
            (
                await db.execute(
                    select(TransactionTender)
                    .where(TransactionTender.transaction_id.in_(transaction_ids))
                    .order_by(TransactionTender.transaction_id, TransactionTender.id)
                )
            )
            .scalars()
            .all()
        )
        for tender in tenders:
            tenders_by_transaction.setdefault(tender.transaction_id, []).append(
                {
                    "tender_type": tender.tender_type,
                    "amount": tender.amount,
                    "reference": tender.reference,
                }
            )

    records = [
        {
            "transaction_id": tx.id,
            "source_system": source.source_system if source else "Unknown",
            "source_record_id": source.source_record_id if source else None,
            "source_record_key": source.id if source else None,
            "source_store_id": source_store_identifier(source),
            "source_register_id": source_pos_identifier(
                source, "register_id", "registerId", "terminal_id", "terminalId"
            ),
            "source_cashier_id": source_pos_identifier(
                source, "cashier_id", "cashierId", "operator_id", "operatorId"
            ),
            "transaction_type": tx.transaction_type,
            "transaction_number": tx.transaction_number,
            "register_id": tx.register_id,
            "cashier_id": tx.cashier_id,
            "business_date": tx.business_date,
            "event_timestamp": tx.event_timestamp,
            "amount": tx.signed_amount,
            "currency": tx.currency,
            "payment_reference": tx.payment_reference,
            "original_reference": tx.original_reference,
            "settlement_reference": tx.settlement_reference,
            "settlement_date": tx.settlement_date,
            "reconciliation_status": tx.reconciliation_status,
            "source_lineage": tx.source_lineage,
            "lines": lines_by_transaction.get(tx.id, []),
            "tenders": tenders_by_transaction.get(tx.id, []),
        }
        for tx, source in rows
    ]
    next_cursor = None
    if has_more and rows:
        last_transaction = rows[-1][0]
        event_timestamp = last_transaction.event_timestamp
        if event_timestamp.tzinfo is None:
            event_timestamp = event_timestamp.replace(tzinfo=UTC)
        next_cursor = {"event_timestamp": event_timestamp, "transaction_id": last_transaction.id}
    return {
        "case_id": case_id,
        "linked": not contextual,
        "message": (
            "Records recorded by the reconciliation run that created this case."
            if not contextual
            else "No source links were recorded for this legacy case; showing same-store, same-date context only."
        ),
        "records": records,
        "sources": sorted({record["source_system"] for record in records}),
        "has_more": has_more,
        "next_cursor": next_cursor,
    }
