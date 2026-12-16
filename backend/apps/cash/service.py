"""Cash declaration calculations and store-day write rules."""

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cash.models import CashControl, CashDeposit
from apps.corrections.effects import sum_effective_amounts
from apps.ingest.models import RegisterEvent
from apps.ingest.pos_formats.standard import PAID_IN, PAID_OUT
from apps.store_days.freshness import lock_store_day
from apps.totals.currency import single_currency
from apps.transactions.models import CanonicalTransaction, TransactionTender
from apps.transactions.scope import counts_in_audit


async def calculate_declaration(db: AsyncSession, declaration: CashControl) -> None:
    """Reconcile one declaration to tender detail, falling back for header-only legacy data."""
    await ensure_store_day_currency(db, declaration.store_id, declaration.business_date)
    filters = [
        CanonicalTransaction.store_id == declaration.store_id,
        CanonicalTransaction.business_date == declaration.business_date,
        counts_in_audit(),
    ]
    if declaration.register_id:
        filters.append(CanonicalTransaction.register_id == declaration.register_id)
    if declaration.cashier_id:
        filters.append(CanonicalTransaction.cashier_id == declaration.cashier_id)

    tender_amount = (
        await db.execute(
            select(func.coalesce(func.sum(TransactionTender.amount), 0))
            .join(CanonicalTransaction, CanonicalTransaction.id == TransactionTender.transaction_id)
            .where(*filters, TransactionTender.tender_type == declaration.tender_type)
        )
    ).scalar_one()
    has_tender_detail = (
        select(TransactionTender.id)
        .where(TransactionTender.transaction_id == CanonicalTransaction.id)
        .exists()
    )
    legacy_query = select(CanonicalTransaction).where(
        *filters,
        CanonicalTransaction.tender_type == declaration.tender_type,
        ~has_tender_detail,
    )
    legacy_amount = await sum_effective_amounts(db, legacy_query)
    expected = tender_amount + legacy_amount
    # Paid ins and paid outs come from the POS, as in the standard sales audit process, not from what the cashier typed. Cash paid in
    # is in the till to be counted; cash paid out is accounted for. With no POS movement for this scope the
    # declared paid out is kept.
    paid_in, paid_out, seen = await pos_cash_movements(db, declaration)
    if seen:
        declaration.paid_out = paid_out
        expected += paid_in
    accounted = declaration.declared_cash + declaration.paid_out + declaration.safe_drop
    declaration.expected_amount = expected
    declaration.variance_amount = expected - accounted
    declaration.status = "Balanced" if declaration.variance_amount == 0 else "Over/Short"


async def pos_cash_movements(
    db: AsyncSession, declaration: CashControl
) -> tuple[Decimal, Decimal, bool]:
    """Paid in, paid out and whether any exist, for the declaration's scope and tender."""
    query = select(RegisterEvent).where(
        RegisterEvent.store_id == declaration.store_id,
        RegisterEvent.business_date == declaration.business_date,
        RegisterEvent.event_type.in_((PAID_IN, PAID_OUT)),
        RegisterEvent.amount.is_not(None),
    )
    if declaration.register_id:
        query = query.where(RegisterEvent.register_id == declaration.register_id)
    if declaration.cashier_id:
        query = query.where(RegisterEvent.cashier_id == declaration.cashier_id)
    paid_in = paid_out = Decimal("0")
    seen = False
    for event in (await db.scalars(query)).all():
        tender = ((event.details or {}).get("movement_tender") or {}).get("tender_type") or "Cash"
        if tender != declaration.tender_type:
            continue
        seen = True
        if event.event_type == PAID_OUT:
            paid_out += abs(event.amount)
        else:
            paid_in += abs(event.amount)
    return paid_in, paid_out, seen


async def effective_cash_controls(
    db: AsyncSession,
    store_id: str,
    business_date: str,
) -> list[CashControl]:
    """The most detailed non-overlapping Cash declarations for a store day.

    Only the latest count per register/cashier scope is kept (a recount replaces the earlier one). A store-wide
    declaration covers the whole day; otherwise register declarations are used, with cashier declarations
    added for registers that have none.
    """
    await ensure_store_day_currency(db, store_id, business_date)
    controls = (
        (
            await db.execute(
                select(CashControl)
                .where(
                    CashControl.store_id == store_id,
                    CashControl.business_date == business_date,
                    CashControl.tender_type == "Cash",
                )
                .order_by(CashControl.created_at, CashControl.id)
            )
        )
        .scalars()
        .all()
    )
    latest_by_scope: dict[tuple[str | None, str | None], CashControl] = {}
    for control in controls:
        latest_by_scope[(control.register_id, control.cashier_id)] = control

    store_wide = [c for (reg, cash), c in latest_by_scope.items() if reg is None and cash is None]
    if store_wide:
        return store_wide
    register_wide = {
        reg: c for (reg, cash), c in latest_by_scope.items() if reg is not None and cash is None
    }
    cashier_level = [
        c
        for (reg, cash), c in latest_by_scope.items()
        if cash is not None and (reg is None or reg not in register_wide)
    ]
    return [*register_wide.values(), *cashier_level]


async def expected_cash_deposit(
    db: AsyncSession,
    store_id: str,
    business_date: str,
) -> Decimal:
    """Cash that should be banked: declared cash plus safe drops from the effective declarations."""
    controls = await effective_cash_controls(db, store_id, business_date)
    return sum((c.declared_cash + c.safe_drop for c in controls), Decimal("0"))


async def ensure_store_day_currency(
    db: AsyncSession,
    store_id: str,
    business_date: str,
) -> str:
    """Reject cash calculations when a store day contains incompatible currencies."""
    currencies = (
        (
            await db.execute(
                select(CanonicalTransaction.currency)
                .where(
                    CanonicalTransaction.store_id == store_id,
                    CanonicalTransaction.business_date == business_date,
                    counts_in_audit(),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    try:
        return single_currency(currencies)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def refresh_cash_deposits(
    db: AsyncSession,
    store_id: str,
    business_date: str,
) -> list[CashDeposit]:
    """Reconcile recorded deposits to the latest cash declarations for an open day."""
    deposits = (
        (
            await db.execute(
                select(CashDeposit)
                .where(CashDeposit.store_id == store_id, CashDeposit.business_date == business_date)
                .order_by(CashDeposit.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not deposits:
        return []

    expected = await expected_cash_deposit(db, store_id, business_date)
    changed = []
    for deposit in deposits:
        variance = expected - deposit.deposited_amount
        status = "Balanced" if variance == 0 else "Over/Short"
        if (deposit.expected_amount, deposit.variance_amount, deposit.status) == (
            expected,
            variance,
            status,
        ):
            continue
        deposit.expected_amount = expected
        deposit.variance_amount = variance
        deposit.status = status
        changed.append(deposit)
    return changed


async def require_writable_store_day(
    db: AsyncSession,
    store_id: str,
    business_date: str,
) -> None:
    """Lock an open store day before a cash-office write."""
    day = await lock_store_day(db, store_id, business_date)
    if day is None:
        raise HTTPException(
            status_code=409,
            detail="Open the store day before recording cash controls",
        )
    if day.status == "Closed":
        raise HTTPException(
            status_code=409,
            detail="Reopen the store day with a rationale before changing cash controls",
        )
