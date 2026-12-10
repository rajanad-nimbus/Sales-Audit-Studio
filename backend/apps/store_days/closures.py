"""Store-day closure request and approval endpoints."""

import uuid

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology.nimbus import audit
from model_base import utcnow
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.ingest import reconciliation
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.models import AuditTotal, StoreDay, StoreDayClosureRequest
from apps.store_days.periods import reopen_guards
from apps.store_days.readiness import readiness
from apps.store_days.service import (
    get_day,
    store_day_view,
)
from apps.system.options import store_days_worked_in_order

closure_router = APIRouter(prefix="/api/store-days", tags=["Store days"])


class ReopenRequest(BaseModel):
    rationale: str = Field(min_length=1, max_length=2000)


class ClosureRequestBody(BaseModel):
    evidence_basis: str = Field(min_length=1, max_length=5000)


class ClosureReviewBody(BaseModel):
    rationale: str = Field(min_length=1, max_length=2000)


async def close_blocker(db: AsyncSession, day: StoreDay) -> str | None:
    """Block operational close only when its own totals are absent or stale.

    Source reconciliation and open exception cases are handled after the source day
    closes. Finance owns ledger comparisons and posting follow-up.
    """
    if day.totals_stale:
        return "Cannot close: totals are stale; re-total the store day"
    if day.audit_version < 1:
        return "Cannot close: current Store Day totals have not been generated"
    total_count = await db.scalar(
        select(func.count(AuditTotal.id)).where(
            AuditTotal.store_day_id == day.id,
            AuditTotal.audit_version == day.audit_version,
        )
    )
    if not total_count:
        return "Cannot close: current Store Day totals have not been generated"
    return None


async def earlier_open_day(db: AsyncSession, day: StoreDay) -> tuple[str, str] | None:
    """The oldest earlier store day of this store still open, when days must close in date order."""
    if not await store_days_worked_in_order(db):
        return None
    return (
        await db.execute(
            select(StoreDay.business_date, StoreDay.status)
            .where(
                StoreDay.store_id == day.store_id,
                StoreDay.business_date < day.business_date,
                StoreDay.status != "Closed",
            )
            .order_by(StoreDay.business_date)
            .limit(1)
        )
    ).first()


@closure_router.post("/{store_id}/{business_date}/closure-requests")
async def request_store_day_closure(
    store_id: str,
    business_date: str,
    body: ClosureRequestBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    scope.require_store(user, store_id)
    if not body.evidence_basis.strip():
        raise HTTPException(status_code=422, detail="Closure evidence basis is required")
    await reconciliation.lock_reconciliation(db)
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status == "Closed":
        raise HTTPException(status_code=409, detail="Store day is already closed")
    earlier = await earlier_open_day(db, day)
    if earlier:
        earlier_date, earlier_status = earlier
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot close {business_date}: earlier store day {earlier_date} "
                f"is still {earlier_status}. Close store days in date order."
            ),
        )
    current_readiness = (await readiness(db, [day]))[day.id]
    blocker = await close_blocker(db, day)
    if blocker:
        raise HTTPException(status_code=422, detail=blocker)
    if not current_readiness["operational_close_ready"]:
        raise HTTPException(
            status_code=422,
            detail=(
                "Cannot request operational close: the source boundary is incomplete or "
                "current totals are not ready"
            ),
        )
    pending = (
        (
            await db.execute(
                select(StoreDayClosureRequest.id).where(
                    StoreDayClosureRequest.store_day_id == day.id,
                    StoreDayClosureRequest.status == "Pending",
                )
            )
        )
        .scalars()
        .first()
    )
    if pending:
        raise HTTPException(
            status_code=409, detail="A closure request is already pending Finance review"
        )
    request = StoreDayClosureRequest(
        id=str(uuid.uuid4()),
        store_day_id=day.id,
        requested_by=user["user"] or "ontology.user",
        evidence_basis=body.evidence_basis.strip(),
    )
    db.add(request)
    audit(
        db,
        "STORE_DAY_CLOSURE_REQUESTED",
        None,
        "StoreDay",
        day.id,
        "Store day closure requested",
        actor=request.requested_by,
    )
    await db.commit()
    return {"id": request.id, "status": request.status}


@closure_router.post("/{store_id}/{business_date}/closure-requests/{request_id}/reject")
async def reject_store_day_closure(
    store_id: str,
    business_date: str,
    request_id: str,
    body: ClosureReviewBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    scope.require_store(user, store_id)
    if not body.rationale.strip():
        raise HTTPException(status_code=422, detail="A rejection rationale is required")
    day = await get_day(db, store_id, business_date, lock=True)
    request = (
        await db.execute(
            select(StoreDayClosureRequest).where(
                StoreDayClosureRequest.id == request_id,
                StoreDayClosureRequest.store_day_id == day.id,
            )
        )
    ).scalar_one_or_none()
    if not request or request.status != "Pending":
        raise HTTPException(status_code=409, detail="Pending closure request not found")
    request.status, request.reviewed_by, request.reviewed_at, request.review_reason = (
        "Rejected",
        user["user"] or "ontology.user",
        utcnow(),
        body.rationale.strip(),
    )
    audit(
        db,
        "STORE_DAY_CLOSURE_REJECTED",
        None,
        "StoreDay",
        day.id,
        f"Closure request rejected: {request.review_reason}",
        actor=request.reviewed_by,
    )
    await db.commit()
    return {"id": request.id, "status": request.status}


@closure_router.post("/{store_id}/{business_date}/close")
async def close_store_day(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    scope.require_store(user, store_id)
    await reconciliation.lock_reconciliation(db)
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status == "Closed":
        raise HTTPException(status_code=409, detail="Store day is already closed")
    blocker = await close_blocker(db, day)
    if blocker:
        raise HTTPException(status_code=422, detail=blocker)
    current_readiness = (await readiness(db, [day]))[day.id]
    if not current_readiness["operational_close_ready"]:
        raise HTTPException(
            status_code=422,
            detail=(
                "Cannot close operational day: the source boundary is incomplete or "
                "current totals are not ready"
            ),
        )
    earlier = await earlier_open_day(db, day)
    if earlier:
        earlier_date, earlier_status = earlier
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot close {business_date}: earlier store day {earlier_date} "
                f"is still {earlier_status}. Close store days in date order."
            ),
        )
    request = (
        (
            await db.execute(
                select(StoreDayClosureRequest)
                .where(
                    StoreDayClosureRequest.store_day_id == day.id,
                    StoreDayClosureRequest.status == "Pending",
                )
                .order_by(StoreDayClosureRequest.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    if not request:
        raise HTTPException(
            status_code=422, detail="A pending closure request with evidence is required"
        )
    actor = user["user"] or "ontology.user"
    if actor == request.requested_by:
        raise HTTPException(
            status_code=403,
            detail="A different user from the one who requested closure must approve it",
        )
    request.status, request.reviewed_by, request.reviewed_at = "Approved", actor, utcnow()
    day.status, day.closed_at, day.closed_by = "Closed", utcnow(), actor
    audit(
        db,
        "STORE_DAY_CLOSED",
        None,
        "StoreDay",
        day.id,
        f"Store day {store_id}/{business_date} closed",
        actor=actor,
    )
    from apps.jobs.store_day_jobs import store_day_closed
    from apps.store_days.automation import open_following_day

    await open_following_day(db, store_id, business_date, actor=actor)
    await store_day_closed(db, store_id, business_date)
    await db.commit()
    await db.refresh(day)
    return store_day_view(day)


@closure_router.post("/{store_id}/{business_date}/reopen")
async def reopen_store_day(
    store_id: str,
    business_date: str,
    body: ReopenRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    scope.require_store(user, store_id)
    if not body.rationale.strip():
        raise HTTPException(status_code=422, detail="A reopen rationale is required")
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status != "Closed":
        raise HTTPException(status_code=409, detail="Only a closed store day can be reopened")
    guards = await reopen_guards(db, day)
    if guards:
        raise HTTPException(status_code=409, detail=f"Cannot reopen: {'; '.join(guards)}")
    closed_at, closed_by = day.closed_at, day.closed_by
    day.status, day.closed_at, day.reopened_reason, day.reopened_by = (
        "Reopened",
        None,
        body.rationale.strip(),
        user["user"] or "ontology.user",
    )
    audit(
        db,
        "STORE_DAY_REOPENED",
        None,
        "StoreDay",
        day.id,
        f"Store day reopened: {body.rationale.strip()}",
        actor=user["user"] or "ontology.user",
        # The reopen history is read back from these events.
        after={
            "reason": body.rationale.strip(),
            "audit_version": day.audit_version,
            "closed_at": closed_at.isoformat() if closed_at else None,
            "closed_by": closed_by,
        },
    )
    await db.commit()
    await db.refresh(day)
    return store_day_view(day)
