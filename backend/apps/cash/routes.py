"""Cash-office declarations and over/short reconciliation."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from integrations.ontology.nimbus import audit
from sqlalchemy import case, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cash.models import CashControl, CashDeposit
from apps.cash.schemas import CashControlBody, CashDepositBody
from apps.cash.service import (
    calculate_declaration,
    effective_cash_controls,
    ensure_store_day_currency,
    expected_cash_deposit,
    refresh_cash_deposits,
    require_writable_store_day,
)
from apps.csv_export import csv_row, csv_table
from apps.database_errors import violates_unique_constraint
from apps.security import scope
from apps.security.authentication import require_role
from apps.transactions.models import CanonicalTransaction
from apps.transactions.scope import counts_in_audit

router = APIRouter(prefix="/api/cash-controls", tags=["Cash office"])
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500
MAX_CASH_EXPORT = 50_000
MAX_OVER_SHORT_EXPORT_ROWS = 50_000
DEFAULT_OVER_SHORT_PAGE_SIZE = 50


def view(row: CashControl, currency: str | None = None):
    return {
        "id": row.id,
        "store_id": row.store_id,
        "business_date": row.business_date,
        "currency": currency,
        "register_id": row.register_id,
        "cashier_id": row.cashier_id,
        "tender_type": row.tender_type,
        "declared_cash": row.declared_cash,
        "paid_out": row.paid_out,
        "safe_drop": row.safe_drop,
        "expected_amount": row.expected_amount,
        "variance_amount": row.variance_amount,
        "status": row.status,
        "declared_by": row.declared_by,
        "updated_at": row.updated_at,
    }


def deposit_view(row: CashDeposit, currency: str | None = None):
    return {
        "id": row.id,
        "store_id": row.store_id,
        "business_date": row.business_date,
        "currency": currency,
        "deposit_reference": row.deposit_reference,
        "bank_account": row.bank_account,
        "deposited_amount": row.deposited_amount,
        "expected_amount": row.expected_amount,
        "variance_amount": row.variance_amount,
        "status": row.status,
        "recorded_by": row.recorded_by,
        "created_at": row.created_at,
    }


@router.get("")
async def list_controls(
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    business_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    start_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    end_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    response: Response = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    format: Literal["json", "csv"] = "json",
):
    filters = []
    if store_id:
        filters.append(CashControl.store_id == store_id)
    _append_business_date_filters(filters, CashControl, business_date, start_date, end_date)
    query = scope.restrict(select(CashControl).where(*filters), user, CashControl.store_id)
    total_query = scope.restrict(
        select(func.count()).select_from(CashControl).where(*filters), user, CashControl.store_id
    )
    total = (await db.execute(total_query)).scalar_one()
    ordering = (CashControl.business_date.desc(), CashControl.store_id, CashControl.id)
    if format == "csv":
        if total > MAX_CASH_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=f"Export contains {total:,} cash controls; limit is {MAX_CASH_EXPORT:,}.",
            )
        columns = (
            "store_id",
            "business_date",
            "register_id",
            "cashier_id",
            "tender_type",
            "declared_cash",
            "paid_out",
            "safe_drop",
            "expected_amount",
            "variance_amount",
            "status",
            "declared_by",
            "updated_at",
        )

        async def generate():
            yield csv_row(columns)
            result = await db.stream(query.order_by(*ordering).execution_options(yield_per=1000))
            try:
                async for row in result.scalars():
                    item = view(row)
                    yield csv_row(item[column] for column in columns)
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="cash-controls.csv"'},
        )
    rows = (await db.execute(query.order_by(*ordering).offset(skip).limit(limit))).scalars().all()
    _set_page_headers(response, total, skip, len(rows))
    currencies = await _store_day_currencies(db, rows)
    return [view(row, currencies[(row.store_id, row.business_date)]) for row in rows]


OVER_SHORT_GROUPS = {
    "store": (CashControl.store_id,),
    "date": (CashControl.business_date,),
    "register": (CashControl.store_id, CashControl.register_id),
    "cashier": (CashControl.store_id, CashControl.cashier_id),
}


def over_short_filters(
    group_by: str,
    start: str | None,
    end: str | None,
    store_id: str | None,
    register_id: str | None = None,
    cashier_id: str | None = None,
):
    """Build the shared cash-only over/short filters and grouping keys."""
    filters = [CashControl.variance_amount.is_not(None), CashControl.tender_type == "Cash"]
    for value in (start, end):
        if value:
            _validate_date_filter(value)
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="start must be on or before end")
    if start:
        filters.append(CashControl.business_date >= start)
    if end:
        filters.append(CashControl.business_date <= end)
    if store_id:
        filters.append(CashControl.store_id == store_id)
    if register_id and group_by != "register":
        raise HTTPException(status_code=422, detail="register_id requires group_by=register")
    if cashier_id and group_by != "cashier":
        raise HTTPException(status_code=422, detail="cashier_id requires group_by=cashier")
    if register_id:
        filters.append(CashControl.register_id == register_id)
    if cashier_id:
        filters.append(CashControl.cashier_id == cashier_id)
    return filters, OVER_SHORT_GROUPS[group_by]


def _cash_currency_expression():
    currency_count = (
        select(func.count(func.distinct(CanonicalTransaction.currency)))
        .where(
            CanonicalTransaction.store_id == CashControl.store_id,
            CanonicalTransaction.business_date == CashControl.business_date,
            counts_in_audit(),
        )
        .correlate(CashControl)
        .scalar_subquery()
    )
    currency_code = (
        select(func.max(CanonicalTransaction.currency))
        .where(
            CanonicalTransaction.store_id == CashControl.store_id,
            CanonicalTransaction.business_date == CashControl.business_date,
            counts_in_audit(),
        )
        .correlate(CashControl)
        .scalar_subquery()
    )
    currency = case(
        (currency_count == 0, "USD"),
        (currency_count == 1, currency_code),
        else_=None,
    )
    return currency


def over_short_group_query(filters: list, keys: tuple, user: dict):
    currency = _cash_currency_expression()
    short_total = func.coalesce(
        func.sum(case((CashControl.variance_amount > 0, CashControl.variance_amount), else_=0)), 0
    )
    over_total = func.coalesce(
        func.sum(case((CashControl.variance_amount < 0, -CashControl.variance_amount), else_=0)), 0
    )
    short = case((currency.is_(None), None), else_=short_total)
    over = case((currency.is_(None), None), else_=over_total)
    net_short = case((currency.is_(None), None), else_=func.sum(CashControl.variance_amount))
    return scope.restrict(
        select(
            *keys,
            currency.label("currency"),
            func.count().label("declarations"),
            func.sum(case((CashControl.variance_amount != 0, 1), else_=0)).label("out_of_balance"),
            short.label("short"),
            over.label("over"),
            net_short.label("net_short"),
        )
        .where(*filters)
        .group_by(*keys, currency)
        .order_by(func.sum(func.abs(CashControl.variance_amount)).desc(), *keys, currency),
        user,
        CashControl.store_id,
    )


@router.get("/over-short")
async def over_short_report(
    group_by: Annotated[str, Query(pattern="^(store|date|register|cashier)$")] = "store",
    start: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    end: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_OVER_SHORT_PAGE_SIZE,
    register_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    cashier_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
):
    """Over and short cash by store, register, cashier or day.

    A declaration is short when expected cash exceeds what was accounted for, and over when it
    falls below. Short and over are summed separately: an over in one till does not hide a short
    in another. Only Cash declarations are included.
    """
    filters, keys = over_short_filters(group_by, start, end, store_id, register_id, cashier_id)
    query = over_short_group_query(filters, keys, user)
    found = (await db.execute(query.offset((page - 1) * page_size).limit(page_size + 1))).all()
    has_more = len(found) > page_size
    rows = found[:page_size]
    labels = [key.key for key in keys]
    report_currency = _cash_currency_expression()
    short_total = func.coalesce(
        func.sum(case((CashControl.variance_amount > 0, CashControl.variance_amount), else_=0)), 0
    )
    over_total = func.coalesce(
        func.sum(case((CashControl.variance_amount < 0, -CashControl.variance_amount), else_=0)), 0
    )
    totals_query = scope.restrict(
        select(
            report_currency.label("currency"),
            func.count(CashControl.id).label("declarations"),
            case((report_currency.is_(None), None), else_=short_total).label("short"),
            case((report_currency.is_(None), None), else_=over_total).label("over"),
        )
        .where(*filters)
        .group_by(report_currency)
        .order_by(report_currency),
        user,
        CashControl.store_id,
    )
    totals_rows = (await db.execute(totals_query)).all()
    currency_totals = [
        {
            "currency": row.currency,
            "declarations": row.declarations,
            "short": row.short,
            "over": row.over,
        }
        for row in totals_rows
    ]
    return {
        "group_by": group_by,
        "page": page,
        "page_size": page_size,
        "has_more": has_more,
        "truncated": has_more,
        "rows": [
            {
                **dict(zip(labels, row[: len(labels)], strict=True)),
                "currency": row.currency,
                "declarations": row.declarations,
                "out_of_balance": row.out_of_balance,
                "short": row.short,
                "over": row.over,
                "net_short": row.net_short,
            }
            for row in rows
        ],
        "totals": {
            "declarations": sum(row["declarations"] for row in currency_totals),
            "by_currency": currency_totals,
        },
    }


@router.get("/over-short/export.csv")
async def export_over_short_report(
    group_by: Annotated[str, Query(pattern="^(store|date|register|cashier)$")] = "store",
    start: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    end: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    register_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    cashier_id: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
):
    """Export all matching over/short groups allowed by the caller's business role."""
    filters, keys = over_short_filters(group_by, start, end, store_id, register_id, cashier_id)
    query = over_short_group_query(filters, keys, user).limit(MAX_OVER_SHORT_EXPORT_ROWS + 1)
    found = (await db.execute(query)).all()
    truncated = len(found) > MAX_OVER_SHORT_EXPORT_ROWS
    rows = found[:MAX_OVER_SHORT_EXPORT_ROWS]
    labels = [key.key for key in keys]
    columns = [*labels, "currency", "declarations", "out_of_balance", "short", "over", "net_short"]
    csv_rows = [
        [
            *row[: len(labels)],
            row.currency,
            row.declarations,
            row.out_of_balance,
            row.short,
            row.over,
            row.net_short,
        ]
        for row in rows
    ]
    return Response(
        csv_table(columns, csv_rows),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="over-short-{group_by}_{start or "start"}_{end or "now"}.csv"',
            "X-Over-Short-Truncated": "true" if truncated else "false",
        },
    )


@router.post("")
async def declare_cash(
    body: CashControlBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    scope.require_store(user, body.store_id)
    if min(body.declared_cash, body.paid_out, body.safe_drop) < 0:
        raise HTTPException(status_code=422, detail="Cash amounts must be non-negative")
    await require_writable_store_day(db, body.store_id, body.business_date)
    row = CashControl(
        id=str(uuid.uuid4()), **body.model_dump(), declared_by=user["user"] or "ontology.user"
    )
    db.add(row)
    await db.flush()
    currency = await ensure_store_day_currency(db, row.store_id, row.business_date)
    await calculate_declaration(db, row)
    if row.tender_type == "Cash":
        refreshed_deposits = await refresh_cash_deposits(db, row.store_id, row.business_date)
        for deposit in refreshed_deposits:
            audit(
                db,
                "CASH_DEPOSIT_RECONCILED",
                None,
                "CashDeposit",
                deposit.id,
                f"Cash deposit reconciled after a declaration for {row.store_id}/{row.business_date}",
                actor=row.declared_by,
                after={
                    "deposit_reference": deposit.deposit_reference,
                    "deposited_amount": str(deposit.deposited_amount),
                    "expected_amount": str(deposit.expected_amount),
                    "variance_amount": str(deposit.variance_amount),
                    "status": deposit.status,
                },
            )
    audit(
        db,
        "CASH_CONTROL_DECLARED",
        None,
        "CashControl",
        row.id,
        f"Cash control declared for {row.store_id}/{row.business_date}",
        actor=row.declared_by,
        after={
            "store_id": row.store_id,
            "business_date": row.business_date,
            "register_id": row.register_id,
            "cashier_id": row.cashier_id,
            "tender_type": row.tender_type,
            "declared_cash": str(row.declared_cash),
            "paid_out": str(row.paid_out),
            "safe_drop": str(row.safe_drop),
            "expected_amount": str(row.expected_amount),
            "variance_amount": str(row.variance_amount),
            "status": row.status,
        },
    )
    await db.commit()
    await db.refresh(row)
    return view(row, currency)


@router.get("/deposits")
async def list_deposits(
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    business_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    start_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    end_date: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    response: Response = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    format: Literal["json", "csv"] = "json",
):
    filters = []
    if store_id:
        filters.append(CashDeposit.store_id == store_id)
    _append_business_date_filters(filters, CashDeposit, business_date, start_date, end_date)
    query = scope.restrict(select(CashDeposit).where(*filters), user, CashDeposit.store_id)
    total_query = scope.restrict(
        select(func.count()).select_from(CashDeposit).where(*filters), user, CashDeposit.store_id
    )
    total = (await db.execute(total_query)).scalar_one()
    ordering = (CashDeposit.business_date.desc(), CashDeposit.store_id, CashDeposit.id)
    if format == "csv":
        if total > MAX_CASH_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=f"Export contains {total:,} deposits; limit is {MAX_CASH_EXPORT:,}.",
            )
        columns = (
            "store_id",
            "business_date",
            "deposit_reference",
            "bank_account",
            "deposited_amount",
            "expected_amount",
            "variance_amount",
            "status",
            "recorded_by",
            "created_at",
        )

        async def generate():
            yield csv_row(columns)
            result = await db.stream(query.order_by(*ordering).execution_options(yield_per=1000))
            try:
                async for row in result.scalars():
                    item = deposit_view(row)
                    yield csv_row(item[column] for column in columns)
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="cash-deposits.csv"'},
        )
    rows = (await db.execute(query.order_by(*ordering).offset(skip).limit(limit))).scalars().all()
    _set_page_headers(response, total, skip, len(rows))
    currencies = await _store_day_currencies(db, rows)
    return [deposit_view(row, currencies[(row.store_id, row.business_date)]) for row in rows]


async def _store_day_currencies(db: AsyncSession, rows: list) -> dict[tuple[str, str], str | None]:
    """Attach the store-day currency without guessing across mixed-currency days."""
    from apps.totals.currency import single_currency

    keys = {(row.store_id, row.business_date) for row in rows}
    result: dict[tuple[str, str], str | None] = {key: "USD" for key in keys}
    if not keys:
        return result
    currency_rows = await db.execute(
        select(
            CanonicalTransaction.store_id,
            CanonicalTransaction.business_date,
            CanonicalTransaction.currency,
        )
        .where(tuple_(CanonicalTransaction.store_id, CanonicalTransaction.business_date).in_(keys))
        .where(counts_in_audit())
        .distinct()
    )
    by_day: dict[tuple[str, str], set[str]] = {key: set() for key in keys}
    for store, business_date, currency in currency_rows:
        by_day[(store, business_date)].add(currency)
    for key, codes in by_day.items():
        try:
            result[key] = single_currency(codes)
        except ValueError:
            result[key] = None
    return result


def _validate_date_filter(value: str) -> None:
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Cash history dates must be valid YYYY-MM-DD values"
        ) from exc


def _append_business_date_filters(
    filters: list,
    model: type[CashControl] | type[CashDeposit],
    business_date: str | None,
    start_date: str | None,
    end_date: str | None,
) -> None:
    for value in (business_date, start_date, end_date):
        if value:
            _validate_date_filter(value)
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must be on or before end_date")
    if business_date:
        filters.append(model.business_date == business_date)
    if start_date:
        filters.append(model.business_date >= start_date)
    if end_date:
        filters.append(model.business_date <= end_date)


def _set_page_headers(response: Response, total: int, skip: int, returned: int) -> None:
    if response is None:
        return
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Has-More"] = str(skip + returned < total).lower()


def _is_duplicate_deposit_reference(exc: IntegrityError) -> bool:
    """Recognize only the deposit-reference unique constraint across supported databases."""
    return violates_unique_constraint(
        exc,
        constraint_names={"cash_deposits_deposit_reference_key"},
        sqlite_messages={"UNIQUE constraint failed: cash_deposits.deposit_reference"},
    )


@router.get("/position")
async def store_day_position(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Where a store day's cash stands: what POS says it should have, what is accounted for, and what is banked."""
    scope.require_store(user, store_id)
    currency = await ensure_store_day_currency(db, store_id, business_date)
    controls = await effective_cash_controls(db, store_id, business_date)
    expected = sum((c.expected_amount or 0 for c in controls), Decimal("0"))
    accounted = sum((c.declared_cash + c.paid_out + c.safe_drop for c in controls), Decimal("0"))
    to_bank = sum((c.declared_cash + c.safe_drop for c in controls), Decimal("0"))
    banked = (
        await db.execute(
            select(func.coalesce(func.sum(CashDeposit.deposited_amount), 0)).where(
                CashDeposit.store_id == store_id, CashDeposit.business_date == business_date
            )
        )
    ).scalar_one()
    return {
        "store_id": store_id,
        "business_date": business_date,
        "currency": currency,
        "declarations": len(controls),
        "expected_amount": str(expected),
        "accounted_amount": str(accounted),
        # Same sign as a declaration's variance: positive means short, negative means over.
        "variance_amount": str(expected - accounted) if controls else None,
        "to_bank_amount": str(to_bank),
        "banked_amount": str(banked),
        "left_to_bank_amount": str(to_bank - Decimal(banked)),
    }


@router.post("/deposits")
async def record_deposit(
    body: CashDepositBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    scope.require_store(user, body.store_id)
    if body.deposited_amount < 0 or not body.deposit_reference.strip():
        raise HTTPException(
            status_code=422, detail="Deposit amount must be non-negative and reference is required"
        )
    await require_writable_store_day(db, body.store_id, body.business_date)
    expected = await expected_cash_deposit(db, body.store_id, body.business_date)
    currency = await ensure_store_day_currency(db, body.store_id, body.business_date)
    variance = expected - body.deposited_amount
    row = CashDeposit(
        id=str(uuid.uuid4()),
        **body.model_dump(),
        expected_amount=expected,
        variance_amount=variance,
        status="Balanced" if variance == 0 else "Over/Short",
        recorded_by=user["user"] or "ontology.user",
    )
    db.add(row)
    audit(
        db,
        "CASH_DEPOSIT_RECORDED",
        None,
        "CashDeposit",
        row.id,
        f"Cash deposit recorded for {row.store_id}/{row.business_date}",
        actor=row.recorded_by,
        after={
            "store_id": row.store_id,
            "business_date": row.business_date,
            "deposit_reference": row.deposit_reference,
            "deposited_amount": str(row.deposited_amount),
            "expected_amount": str(row.expected_amount),
            "variance_amount": str(row.variance_amount),
            "status": row.status,
        },
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if _is_duplicate_deposit_reference(exc):
            raise HTTPException(status_code=409, detail="Deposit reference already exists") from exc
        raise
    await db.refresh(row)
    return deposit_view(row, currency)
