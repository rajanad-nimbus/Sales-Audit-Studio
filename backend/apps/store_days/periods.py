"""Accounting period close, and the checks that stop a store day reopening behind it."""

import uuid
from datetime import UTC, datetime

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from integrations.ontology.nimbus import audit
from model_base import utcnow
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.ingest.common import LINEAGE
from apps.ingest.manifests import validate_business_date
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.models import PeriodClose, StoreDay
from apps.store_days.readiness import FINAL, audited_day_ids, export_states
from apps.transactions.models import CanonicalTransaction

router = APIRouter(prefix="/api/periods", tags=["Store days"])
OPEN_DAY_SAMPLE = 10


class PeriodCloseBody(BaseModel):
    period_end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("period_end")
    @classmethod
    def valid_date(cls, value: str) -> str:
        return validate_business_date(value)


class PeriodReopenBody(BaseModel):
    rationale: str = Field(min_length=1, max_length=2000)

    @field_validator("rationale")
    @classmethod
    def required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A reason is required")
        return value.strip()


def period_view(row: PeriodClose) -> dict:
    return {
        "id": row.id,
        "period_end": row.period_end,
        "status": row.status,
        "reason": row.reason,
        "closed_by": row.closed_by,
        "closed_at": row.closed_at,
        "reopened_by": row.reopened_by,
        "reopened_reason": row.reopened_reason,
        "reopened_at": row.reopened_at,
    }


async def latest_close(db: AsyncSession) -> PeriodClose | None:
    return (
        (
            await db.execute(
                select(PeriodClose)
                .where(PeriodClose.status == "Closed")
                .order_by(PeriodClose.period_end.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )


async def reopen_guards(db: AsyncSession, day: StoreDay) -> list[str]:
    """Why this closed store day may not be reopened; empty when it may."""
    reasons = []
    period = await latest_close(db)
    if period is not None and day.business_date <= period.period_end:
        reasons.append(
            f"The accounting period is closed through {period.period_end}; "
            "Finance must reopen the period first"
        )
    export = (await export_states(db, [(day.store_id, day.business_date)])).get(
        (day.store_id, day.business_date)
    )
    if export and export["state"] == FINAL:
        reasons.append(
            f"Its exports are final: {export['acknowledged']} record(s) acknowledged by the "
            "destination. Post a correction to a later day instead"
        )
    return reasons


async def financial_close_blockers(db: AsyncSession, period_end: str) -> list[str]:
    """Return audit, reconciliation, and case blockers for Finance close."""
    days = (
        (
            await db.execute(
                select(StoreDay)
                .where(StoreDay.business_date <= period_end)
                .order_by(StoreDay.business_date, StoreDay.store_id)
            )
        )
        .scalars()
        .all()
    )
    if not days:
        return ["No Store Days exist in the period"]

    events = (
        (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "RECONCILIATION_RUN_COMPLETED",
                    AuditEvent.after_state["business_date"].as_string() <= period_end,
                )
            )
        )
        .scalars()
        .all()
    )
    reconciled: dict[tuple[str, str | None], datetime] = {}
    for event in events:
        state = event.after_state or {}
        business_date = state.get("business_date")
        store_ids = state.get("store_ids")
        completed_at = event.created_at
        if completed_at.tzinfo is None:
            completed_at = completed_at.replace(tzinfo=UTC)
        if business_date and store_ids is None:
            key = (business_date, None)
            reconciled[key] = max(reconciled.get(key, completed_at), completed_at)
        elif business_date and isinstance(store_ids, list):
            for store_id in store_ids:
                key = (business_date, store_id)
                reconciled[key] = max(reconciled.get(key, completed_at), completed_at)

    blockers = []
    settlement_scopes = (
        await db.execute(
            select(
                CanonicalTransaction.store_id,
                CanonicalTransaction.settlement_date,
                func.max(CanonicalTransaction.created_at),
            )
            .where(
                CanonicalTransaction.source_lineage.in_((LINEAGE["Processor"], LINEAGE["Bank"])),
                CanonicalTransaction.settlement_date <= period_end,
            )
            .group_by(CanonicalTransaction.store_id, CanonicalTransaction.settlement_date)
        )
    ).all()
    if settlement_scopes:
        bank_events = (
            (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.event_type == "BANK_SETTLEMENT_RECONCILIATION_COMPLETED",
                        AuditEvent.after_state["settlement_date"].as_string() <= period_end,
                    )
                )
            )
            .scalars()
            .all()
        )
        bank_reconciled: dict[tuple[str, str | None], datetime] = {}
        for event in bank_events:
            state = event.after_state or {}
            settlement_date = state.get("settlement_date")
            store_ids = state.get("store_ids")
            completed_at = event.created_at
            if completed_at.tzinfo is None:
                completed_at = completed_at.replace(tzinfo=UTC)
            if settlement_date and store_ids is None:
                key = (settlement_date, None)
                bank_reconciled[key] = max(bank_reconciled.get(key, completed_at), completed_at)
            elif settlement_date and isinstance(store_ids, list):
                for store_id in store_ids:
                    key = (settlement_date, store_id)
                    bank_reconciled[key] = max(bank_reconciled.get(key, completed_at), completed_at)
        for store_id, settlement_date, latest_source_at in settlement_scopes:
            if latest_source_at.tzinfo is None:
                latest_source_at = latest_source_at.replace(tzinfo=UTC)
            reconciled_at = max(
                filter(
                    None,
                    (
                        bank_reconciled.get((settlement_date, store_id)),
                        bank_reconciled.get((settlement_date, None)),
                    ),
                ),
                default=None,
            )
            if reconciled_at is None or reconciled_at < latest_source_at:
                blockers.append(
                    f"{store_id} settlement {settlement_date} needs a completed bank settlement reconciliation"
                )

    audited = await audited_day_ids(db, [day for day in days if day.status == "Closed"])
    for day in days:
        label = f"{day.store_id} {day.business_date}"
        if day.status != "Closed":
            continue  # Existing open-day validation reports this with a bounded sample.
        if day.id not in audited:
            blockers.append(f"{label} is not audited")
        if day.closed_at is None:
            blockers.append(f"{label} has no operational close timestamp")
        else:
            closed_at = day.closed_at
            if closed_at.tzinfo is None:
                closed_at = closed_at.replace(tzinfo=UTC)
            reconciled_at = max(
                filter(
                    None,
                    (
                        reconciled.get((day.business_date, day.store_id)),
                        reconciled.get((day.business_date, None)),
                    ),
                ),
                default=None,
            )
            if reconciled_at is None or reconciled_at < closed_at:
                blockers.append(f"{label} needs a completed post-close source reconciliation")

    open_cases = (
        await db.execute(
            select(Case.store_id, Case.business_date, Case.case_number, Case.status)
            .where(Case.business_date <= period_end, Case.status != "Closed")
            .order_by(Case.business_date, Case.store_id, Case.case_number)
            .limit(OPEN_DAY_SAMPLE)
        )
    ).all()
    blockers.extend(
        f"{store} {business_date} has unresolved case {case_number} ({status})"
        for store, business_date, case_number, status in open_cases
    )
    return blockers[:OPEN_DAY_SAMPLE]


@router.get("")
async def list_periods(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    rows = (
        (await db.execute(select(PeriodClose).order_by(PeriodClose.closed_at.desc())))
        .scalars()
        .all()
    )
    current = await latest_close(db)
    return {
        "closed_through": current.period_end if current else None,
        "periods": [period_view(row) for row in rows],
    }


@router.get("/readiness")
async def period_close_readiness(
    period_end: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    """Preview the controls Finance must clear before approving period close."""
    if scope.scoped(user):
        raise HTTPException(
            status_code=403, detail="Period-close readiness requires full store access"
        )
    period_end = validate_business_date(period_end)
    if period_end >= datetime.now(UTC).date().isoformat():
        raise HTTPException(status_code=422, detail="A period can only close once it has ended")

    open_days = (
        await db.execute(
            select(StoreDay.store_id, StoreDay.business_date)
            .where(StoreDay.business_date <= period_end, StoreDay.status != "Closed")
            .order_by(StoreDay.business_date, StoreDay.store_id)
            .limit(OPEN_DAY_SAMPLE)
        )
    ).all()
    open_count = (
        await db.execute(
            select(func.count()).where(
                StoreDay.business_date <= period_end, StoreDay.status != "Closed"
            )
        )
    ).scalar_one()
    blockers = []
    if open_count:
        sample = ", ".join(f"{store} {day}" for store, day in open_days)
        blockers.append(
            f"Close every store day in the period first: {open_count} still open ({sample})"
        )
    blockers.extend(await financial_close_blockers(db, period_end))
    blockers = list(dict.fromkeys(blockers))[:OPEN_DAY_SAMPLE]
    return {"period_end": period_end, "ready": not blockers, "blockers": blockers}


@router.post("")
async def close_period(
    body: PeriodCloseBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    """Approve financial close after operational close, audit, reconciliation and case review."""
    if scope.scoped(user):
        raise HTTPException(
            status_code=403, detail="Closing a period affects every store; it needs full access"
        )
    if body.period_end >= datetime.now(UTC).date().isoformat():
        raise HTTPException(status_code=422, detail="A period can only close once it has ended")
    current = await latest_close(db)
    if current is not None and body.period_end <= current.period_end:
        raise HTTPException(
            status_code=409, detail=f"The period is already closed through {current.period_end}"
        )
    open_days = (
        await db.execute(
            select(StoreDay.store_id, StoreDay.business_date)
            .where(StoreDay.business_date <= body.period_end, StoreDay.status != "Closed")
            .order_by(StoreDay.business_date, StoreDay.store_id)
            .limit(OPEN_DAY_SAMPLE)
        )
    ).all()
    if open_days:
        total = (
            await db.execute(
                select(func.count()).where(
                    StoreDay.business_date <= body.period_end, StoreDay.status != "Closed"
                )
            )
        ).scalar_one()
        sample = ", ".join(f"{store} {day}" for store, day in open_days)
        raise HTTPException(
            status_code=422,
            detail=f"Close every store day in the period first: {total} still open ({sample})",
        )
    blockers = await financial_close_blockers(db, body.period_end)
    if blockers:
        raise HTTPException(
            status_code=422,
            detail="Financial close is not ready: " + "; ".join(blockers),
        )
    actor = user["user"] or "ontology.user"
    row = PeriodClose(
        id=str(uuid.uuid4()),
        period_end=body.period_end,
        status="Closed",
        reason=(body.reason or "").strip() or None,
        closed_by=actor,
    )
    db.add(row)
    audit(
        db,
        "PERIOD_CLOSED",
        None,
        "PeriodClose",
        row.id,
        f"Accounting period closed through {row.period_end}",
        actor=actor,
        after={"period_end": row.period_end, "reason": row.reason},
    )
    await db.commit()
    return period_view(row)


@router.post("/{period_id}/reopen")
async def reopen_period(
    period_id: str,
    body: PeriodReopenBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    """Reopen the most recent period close, so its store days can be reopened again."""
    if scope.scoped(user):
        raise HTTPException(
            status_code=403, detail="Reopening a period affects every store; it needs full access"
        )
    current = await latest_close(db)
    if current is None or current.id != period_id:
        raise HTTPException(
            status_code=409, detail="Only the most recent closed period can be reopened"
        )
    actor = user["user"] or "ontology.user"
    current.status, current.reopened_by = "Reopened", actor
    current.reopened_reason, current.reopened_at = body.rationale, utcnow()
    audit(
        db,
        "PERIOD_REOPENED",
        None,
        "PeriodClose",
        current.id,
        f"Accounting period through {current.period_end} reopened: {body.rationale}",
        actor=actor,
        after={"period_end": current.period_end, "reason": body.rationale},
    )
    await db.commit()
    return period_view(current)
