"""Browse every canonical transaction, with the raw source record and the cases it relates to."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import String, and_, cast, func, literal, or_, select, union
from sqlalchemy import case as sql_case
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.lineage import case_creation_mentions_transaction
from apps.cases.models import Case
from apps.csv_export import csv_table
from apps.ingest.models import SourceRecord
from apps.search import contains_literal
from apps.security import scope
from apps.security.authentication import require_role
from apps.security.sensitive_data import redact_sensitive_fields
from apps.transactions.comments import router as comments_router
from apps.transactions.detail_routes import (
    MAX_PAYLOAD_CHARS as MAX_PAYLOAD_CHARS,
)
from apps.transactions.detail_routes import (
    MAX_RELATED_CASES as MAX_RELATED_CASES,
)
from apps.transactions.detail_routes import (
    MAX_RELATED_RETURNS as MAX_RELATED_RETURNS,
)
from apps.transactions.detail_routes import (
    MAX_RETURN_ITEM_ROWS as MAX_RETURN_ITEM_ROWS,
)
from apps.transactions.detail_routes import (
    MAX_TRANSACTION_ADJUSTMENTS as MAX_TRANSACTION_ADJUSTMENTS,
)
from apps.transactions.detail_routes import (
    MAX_TRANSACTION_DETAIL_ROWS as MAX_TRANSACTION_DETAIL_ROWS,
)
from apps.transactions.detail_routes import (
    decode_payload as decode_payload,
)
from apps.transactions.detail_routes import (
    fmt_qty as fmt_qty,
)
from apps.transactions.detail_routes import (
    return_context as return_context,
)
from apps.transactions.detail_routes import (
    router as detail_router,
)
from apps.transactions.detail_routes import (
    transaction_detail as transaction_detail,
)
from apps.transactions.detail_routes import (
    transaction_linked_transactions as transaction_linked_transactions,
)
from apps.transactions.models import CanonicalTransaction, TransactionLine, TransactionTender
from apps.transactions.views import row_view as row_view

router = APIRouter(prefix="/api/transactions", tags=["Transactions"])
CSV_MAX_ROWS = 100_000
SORTS = {
    "business_date": CanonicalTransaction.business_date,
    "event_timestamp": CanonicalTransaction.event_timestamp,
    "amount": CanonicalTransaction.signed_amount,
    "store": CanonicalTransaction.store_id,
    "type": CanonicalTransaction.transaction_type,
    "status": CanonicalTransaction.reconciliation_status,
    "tender": CanonicalTransaction.tender_type,
    "source": SourceRecord.source_system,
}


def conditions(
    store_id=None,
    source_system=None,
    transaction_type=None,
    tender_type=None,
    status=None,
    date_from=None,
    date_to=None,
    q=None,
    skip_status=False,
    detail_status=None,
    register_id=None,
    cashier_id=None,
    salesperson_id=None,
    item_code=None,
    item_type=None,
    tender_entry_type=None,
    currency=None,
    audit_case=None,
    db=None,
) -> list:
    c = []
    if store_id:
        c.append(CanonicalTransaction.store_id == store_id)
    if source_system:
        c.append(SourceRecord.source_system == source_system)
    if transaction_type:
        c.append(CanonicalTransaction.transaction_type == transaction_type)
    if tender_type:
        has_tender_rows = (
            select(TransactionTender.id)
            .where(TransactionTender.transaction_id == CanonicalTransaction.id)
            .exists()
        )
        matching_tender_row = (
            select(TransactionTender.id)
            .where(
                TransactionTender.transaction_id == CanonicalTransaction.id,
                TransactionTender.tender_type == tender_type,
            )
            .exists()
        )
        c.append(
            or_(
                matching_tender_row,
                and_(~has_tender_rows, CanonicalTransaction.tender_type == tender_type),
            )
        )
    if status and not skip_status:
        c.append(CanonicalTransaction.reconciliation_status == status)
    if detail_status:
        c.append(CanonicalTransaction.detail_status == detail_status)
    if register_id:
        c.append(CanonicalTransaction.register_id == register_id)
    if cashier_id:
        c.append(CanonicalTransaction.cashier_id == cashier_id)
    if salesperson_id:
        c.append(CanonicalTransaction.salesperson_id == salesperson_id)
    if item_code and item_type:
        c.append(
            select(TransactionLine.transaction_id)
            .where(
                TransactionLine.transaction_id == CanonicalTransaction.id,
                TransactionLine.item_code == item_code,
                TransactionLine.source_attributes["item_type"].as_string() == item_type,
            )
            .exists()
        )
    elif item_code:
        c.append(
            select(TransactionLine.transaction_id)
            .where(
                TransactionLine.transaction_id == CanonicalTransaction.id,
                TransactionLine.item_code == item_code,
            )
            .exists()
        )
    elif item_type:
        c.append(
            select(TransactionLine.transaction_id)
            .where(
                TransactionLine.transaction_id == CanonicalTransaction.id,
                TransactionLine.source_attributes["item_type"].as_string() == item_type,
            )
            .exists()
        )
    if tender_entry_type:
        c.append(
            select(TransactionTender.id)
            .where(
                TransactionTender.transaction_id == CanonicalTransaction.id,
                TransactionTender.tender_type == tender_entry_type,
            )
            .exists()
        )
    if currency:
        c.append(CanonicalTransaction.currency == currency)
    if audit_case:
        # Correlate explicitly: nested two levels deep, the outer transaction is not picked up
        # automatically and each row would count every linked case in its store.
        open_case_ids = (
            select(AuditEvent.case_id)
            .where(
                AuditEvent.event_type == "CASE_CREATED",
                case_creation_mentions_transaction(db, CanonicalTransaction.id),
            )
            .correlate(CanonicalTransaction)
        )
        matching_open_case = (
            select(Case.id)
            .where(
                Case.id.in_(open_case_ids),
                Case.store_id == CanonicalTransaction.store_id,
                Case.status.not_in(("Closed", "Resolved")),
            )
            .correlate(CanonicalTransaction)
            .exists()
        )
        c.append(matching_open_case if audit_case == "open" else ~matching_open_case)
    if date_from:
        c.append(CanonicalTransaction.business_date >= date_from)
    if date_to:
        c.append(CanonicalTransaction.business_date <= date_to)
    if q and q.strip():
        c.append(
            or_(
                contains_literal(CanonicalTransaction.id, q),
                contains_literal(CanonicalTransaction.payment_reference, q),
                contains_literal(CanonicalTransaction.settlement_reference, q),
                contains_literal(CanonicalTransaction.register_id, q),
                contains_literal(CanonicalTransaction.transaction_number, q),
                contains_literal(CanonicalTransaction.cashier_id, q),
                contains_literal(CanonicalTransaction.salesperson_id, q),
                contains_literal(SourceRecord.source_record_id, q),
                *[
                    contains_literal(CanonicalTransaction.paid_out_details[field].as_string(), q)
                    for field in (
                        "vendor_number",
                        "vendor_invoice_number",
                        "proof_of_delivery_number",
                        "payment_reference_number",
                    )
                ],
                select(TransactionTender.id)
                .where(
                    TransactionTender.transaction_id == CanonicalTransaction.id,
                    or_(
                        contains_literal(TransactionTender.reference, q),
                        contains_literal(TransactionTender.authorization, q),
                    ),
                )
                .exists(),
            )
        )
    return c


def canonical_date_filter(value: date | str | None, field: str) -> str | None:
    """Normalize a query date and reject impossible or noncanonical calendar values."""
    if value is None:
        return None
    try:
        parsed = value if isinstance(value, date) else date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail=f"{field} must be a valid YYYY-MM-DD date"
        ) from exc
    normalized = parsed.isoformat()
    if isinstance(value, str) and normalized != value:
        raise HTTPException(status_code=422, detail=f"{field} must use YYYY-MM-DD")
    return normalized


@router.get("")
async def list_transactions(
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    source_system: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    transaction_type: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    tender_type: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    status: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    detail_status: Annotated[str | None, Query(min_length=1, max_length=20)] = None,
    register_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    cashier_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    salesperson_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    item_code: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    item_type: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    tender_entry_type: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    currency: Annotated[str | None, Query(min_length=1, max_length=3)] = None,
    audit_case: Literal["open", "none"] | None = None,
    format: Literal["json", "csv"] = "json",
    sort: Literal[
        "business_date", "event_timestamp", "amount", "store", "type", "status", "tender", "source"
    ] = "business_date",
    dir: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("analyst", "finance", "it")),
):
    date_from = canonical_date_filter(date_from, "date_from")
    date_to = canonical_date_filter(date_to, "date_to")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not be after date_to")
    # Correlated explicitly for the same reason as the audit-case filter in `conditions`.
    causal_case_ids = (
        select(AuditEvent.case_id)
        .where(
            AuditEvent.event_type == "CASE_CREATED",
            case_creation_mentions_transaction(db, CanonicalTransaction.id),
        )
        .correlate(CanonicalTransaction)
    )
    open_case_count = (
        select(func.count(func.distinct(Case.id)))
        .where(
            Case.id.in_(causal_case_ids),
            Case.store_id == CanonicalTransaction.store_id,
            Case.status.not_in(("Closed", "Resolved")),
        )
        .correlate(CanonicalTransaction)
        .scalar_subquery()
    )
    base = select(
        CanonicalTransaction, SourceRecord, open_case_count.label("open_case_count")
    ).outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
    where = conditions(
        store_id,
        source_system,
        transaction_type,
        tender_type,
        status,
        date_from,
        date_to,
        q,
        detail_status=detail_status,
        register_id=register_id,
        cashier_id=cashier_id,
        salesperson_id=salesperson_id,
        item_code=item_code,
        item_type=item_type,
        tender_entry_type=tender_entry_type,
        currency=currency,
        audit_case=audit_case,
        db=db,
    )
    # Status tiles intentionally ignore the selected status, while the result count
    # and net amount honor it. Compute both views in one grouped database pass.
    spread_where = conditions(
        store_id,
        source_system,
        transaction_type,
        tender_type,
        status,
        date_from,
        date_to,
        q,
        skip_status=True,
        detail_status=detail_status,
        register_id=register_id,
        cashier_id=cashier_id,
        salesperson_id=salesperson_id,
        item_code=item_code,
        item_type=item_type,
        tender_entry_type=tender_entry_type,
        currency=currency,
        audit_case=audit_case,
        db=db,
    )
    selected_status = CanonicalTransaction.reconciliation_status == status if status else None
    selected_count = (
        func.count()
        if selected_status is None
        else func.sum(sql_case((selected_status, 1), else_=0))
    )
    active_amount = sql_case(
        (CanonicalTransaction.disposition == "Deleted", 0),
        else_=CanonicalTransaction.signed_amount,
    )
    transaction_amount = (
        active_amount
        if selected_status is None
        else sql_case((selected_status, active_amount), else_=0)
    )
    aggregate_query = (
        select(
            CanonicalTransaction.reconciliation_status,
            func.count().label("status_count"),
            selected_count.label("selected_count"),
            func.coalesce(func.sum(transaction_amount), 0).label("net_amount"),
        )
        .select_from(CanonicalTransaction)
        .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
        .where(*spread_where)
        .group_by(CanonicalTransaction.reconciliation_status)
    )
    aggregate_rows = (
        await db.execute(scope.restrict(aggregate_query, _, CanonicalTransaction.store_id))
    ).all()
    by_status = {status: count for status, count, _, _ in aggregate_rows}
    total = sum(count for _, _, count, _ in aggregate_rows)
    net = sum((Decimal(str(amount or 0)) for _, _, _, amount in aggregate_rows), Decimal("0"))
    col = SORTS.get(sort, CanonicalTransaction.business_date)
    order = col.desc().nulls_last() if dir == "desc" else col.asc().nulls_last()
    rows_query = base.where(*where).order_by(
        order, CanonicalTransaction.event_timestamp.desc(), CanonicalTransaction.id
    )
    rows_query = scope.restrict(rows_query, _, CanonicalTransaction.store_id)
    if format == "csv":
        item_count = (
            select(func.count(TransactionLine.id))
            .where(TransactionLine.transaction_id == CanonicalTransaction.id)
            .correlate(CanonicalTransaction)
            .scalar_subquery()
        )
        csv_query = select(CanonicalTransaction, SourceRecord, item_count).outerjoin(
            SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id
        )
        csv_query = scope.restrict(csv_query.where(*where), _, CanonicalTransaction.store_id)
        csv_query = csv_query.order_by(
            order, CanonicalTransaction.event_timestamp.desc(), CanonicalTransaction.id
        )
        rows = (await db.execute(csv_query.limit(CSV_MAX_ROWS + 1))).all()
        truncated = len(rows) > CSV_MAX_ROWS
        rows = rows[:CSV_MAX_ROWS]
        columns = (
            "business_date",
            "store_id",
            "register_id",
            "cashier_id",
            "salesperson_id",
            "source_system",
            "transaction_type",
            "tender_type",
            "amount",
            "currency",
            "reconciliation_status",
            "detail_status",
            "item_count",
            "reference",
        )
        values = (
            (
                row_view(transaction, source, item_count)[column]
                if column != "reference"
                else redact_sensitive_fields(
                    {
                        "reference": transaction.payment_reference
                        or (source.source_record_id if source else None)
                        or ""
                    }
                )["reference"]
                for column in columns
            )
            for transaction, source, item_count in rows
        )
        return Response(
            content=csv_table(columns, values),
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=transactions.csv",
                "X-Report-Truncated": str(truncated).lower(),
            },
        )
    rows = (await db.execute(rows_query.offset((page - 1) * page_size).limit(page_size))).all()
    transaction_ids = [transaction.id for transaction, _, _ in rows]
    counts = (
        dict(
            (
                await db.execute(
                    select(TransactionLine.transaction_id, func.count())
                    .where(TransactionLine.transaction_id.in_(transaction_ids))
                    .group_by(TransactionLine.transaction_id)
                )
            ).all()
        )
        if rows
        else {}
    )
    tender_types_by_transaction: dict[str, list[str]] = {}
    if transaction_ids:
        tender_rows = (
            await db.execute(
                select(TransactionTender.transaction_id, TransactionTender.tender_type)
                .where(TransactionTender.transaction_id.in_(transaction_ids))
                .order_by(TransactionTender.transaction_id, TransactionTender.tender_type)
            )
        ).all()
        for transaction_id, tender_type in tender_rows:
            types = tender_types_by_transaction.setdefault(transaction_id, [])
            if tender_type not in types:
                types.append(tender_type)
    return {
        "items": [
            {
                **row_view(transaction, source, counts.get(transaction.id, 0)),
                "tender_types": tender_types_by_transaction.get(transaction.id)
                or ([transaction.tender_type] if transaction.tender_type else []),
                "open_case_count": case_count or 0,
            }
            for transaction, source, case_count in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
        "by_status": by_status,
        "net_amount": f"{net:.2f}",
    }


@router.get("/facets")
async def facets(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("analyst", "finance", "it")),
):
    facet_columns = {
        "stores": CanonicalTransaction.store_id,
        "sources": SourceRecord.source_system,
        "types": CanonicalTransaction.transaction_type,
        "tenders": CanonicalTransaction.tender_type,
        "statuses": CanonicalTransaction.reconciliation_status,
        "detail_statuses": CanonicalTransaction.detail_status,
    }
    facet_queries = []
    for name, column in facet_columns.items():
        query = select(literal(name).label("name"), cast(column, String).label("value"))
        query = (
            query.select_from(CanonicalTransaction)
            .outerjoin(
                SourceRecord,
                CanonicalTransaction.source_record_id == SourceRecord.id,
            )
            .where(column.is_not(None))
        )
        facet_queries.append(scope.restrict(query, _, CanonicalTransaction.store_id))
    detail_tenders = (
        select(
            literal("tenders").label("name"),
            cast(TransactionTender.tender_type, String).label("value"),
        )
        .select_from(TransactionTender)
        .join(CanonicalTransaction, TransactionTender.transaction_id == CanonicalTransaction.id)
        .where(TransactionTender.tender_type.is_not(None))
    )
    facet_queries.append(scope.restrict(detail_tenders, _, CanonicalTransaction.store_id))
    facet_values = union(*facet_queries).subquery()
    facet_rows = (await db.execute(select(facet_values.c.name, facet_values.c.value))).all()
    # Sort the one UNION result per facet without issuing one DISTINCT query per column.
    facets_by_name = {name: [] for name in facet_columns}
    for name, value in sorted(facet_rows):
        facets_by_name[name].append(value)
    from apps.security.routes import known_store_codes  # lazy: security.routes imports transactions

    facets_by_name["stores"] = await known_store_codes(
        db, _
    )  # same store list as every other dropdown
    date_query = scope.restrict(
        select(
            func.min(CanonicalTransaction.business_date),
            func.max(CanonicalTransaction.business_date),
        ),
        _,
        CanonicalTransaction.store_id,
    )
    lo, hi = (await db.execute(date_query)).one()
    return {**facets_by_name, "date_min": lo, "date_max": hi}


router.include_router(comments_router)
router.include_router(detail_router)
