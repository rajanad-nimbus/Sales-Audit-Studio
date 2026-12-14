"""Audited dispositions for register sequence gaps."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology.nimbus import audit
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.ingest.sequence import (
    GAP_DECISION_EVENTS,
    MAX_GAP_SPAN,
    find_gaps,
    latest_gap_decisions,
)
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.service import get_day

router = APIRouter(prefix="/api/store-days", tags=["Missing transactions"])


class SequenceGapDecision(BaseModel):
    decision: str = Field(pattern="^(dismiss|restore)$")
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def reason_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A reason is required")
        return value


@router.post("/{store_id}/{business_date}/sequence-gaps/{register_id}/{transaction_number}")
async def decide_sequence_gap(
    store_id: str,
    business_date: str,
    register_id: str,
    transaction_number: int,
    body: SequenceGapDecision,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    scope.require_store(user, store_id)
    day = await get_day(db, store_id, business_date, lock=True)
    if transaction_number < 0 or transaction_number > 2_147_483_647:
        raise HTTPException(status_code=422, detail="Transaction number is out of range")
    current = (await find_gaps(db, business_date, store_id=store_id)).get(
        (store_id, business_date), {}
    )
    if transaction_number not in current.get(register_id, []):
        raise HTTPException(status_code=409, detail="This transaction number is no longer a gap")

    latest = (await latest_decisions_for_day(db, day.id)).get(
        (day.id, register_id, transaction_number)
    )
    is_dismissed = latest is not None and latest.event_type == "REGISTER_SEQUENCE_GAP_DISMISSED"
    if body.decision == "dismiss" and is_dismissed:
        raise HTTPException(status_code=409, detail="This gap is already marked not a transaction")
    if body.decision == "restore" and not is_dismissed:
        raise HTTPException(status_code=409, detail="This sequence gap is not dismissed")

    event_type = (
        "REGISTER_SEQUENCE_GAP_DISMISSED"
        if body.decision == "dismiss"
        else "REGISTER_SEQUENCE_GAP_RESTORED"
    )
    audit(
        db,
        event_type,
        None,
        "RegisterSequenceGap",
        day.id,
        f"Register {register_id} transaction number {transaction_number}: {body.decision}",
        actor=user.get("user") or "ontology.user",
        after={
            "register_id": register_id,
            "transaction_number": transaction_number,
            "status": "Dismissed" if body.decision == "dismiss" else "Missing",
            "reason": body.reason,
        },
    )
    await db.commit()
    return {
        "store_id": store_id,
        "business_date": business_date,
        "register_id": register_id,
        "transaction_number": transaction_number,
        "status": "Dismissed" if body.decision == "dismiss" else "Missing",
    }


async def latest_decisions_for_day(db: AsyncSession, day_id: str) -> dict:
    events = (
        (
            await db.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.object_type == "RegisterSequenceGap",
                    AuditEvent.object_id == day_id,
                    AuditEvent.event_type.in_(GAP_DECISION_EVENTS),
                )
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return latest_gap_decisions(events)


class SequenceGapRangeDismissal(BaseModel):
    transaction_number_from: int = Field(ge=0, le=2_147_483_647)
    transaction_number_to: int = Field(ge=0, le=2_147_483_647)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def reason_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A reason is required")
        return value


@router.post("/{store_id}/{business_date}/sequence-gaps/{register_id}/dismiss-range")
async def dismiss_sequence_gap_range(
    store_id: str,
    business_date: str,
    register_id: str,
    body: SequenceGapRangeDismissal,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Mark every open gap in one contiguous range as not a transaction, with one reason.

    For a numbering jump or a register reset, where thousands of numbers were never used.
    One audited decision covers the range; a single number can still be restored afterwards.
    """
    scope.require_store(user, store_id)
    low, high = body.transaction_number_from, body.transaction_number_to
    if high < low:
        raise HTTPException(status_code=422, detail="The range must end at or after its start")
    if high - low > MAX_GAP_SPAN:
        raise HTTPException(
            status_code=422, detail=f"A range can cover at most {MAX_GAP_SPAN + 1} numbers"
        )
    day = await get_day(db, store_id, business_date, lock=True)
    current = (await find_gaps(db, business_date, store_id=store_id)).get(
        (store_id, business_date), {}
    )
    latest = await latest_decisions_for_day(db, day.id)
    open_numbers = [
        number
        for number in current.get(register_id, [])
        if low <= number <= high
        and getattr(latest.get((day.id, register_id, number)), "event_type", None)
        != "REGISTER_SEQUENCE_GAP_DISMISSED"
    ]
    if not open_numbers:
        raise HTTPException(status_code=409, detail="No open gaps in this range")
    first, last = min(open_numbers), max(open_numbers)
    # One decision covers first..last, so it must not reach a number that was received: a later
    # deletion of that transaction would otherwise be dismissed without anyone looking at it.
    # Numbers already dismissed inside the run are still missing, so they do not break it.
    missing = set(current.get(register_id, []))
    if any(number not in missing for number in range(first, last + 1)):
        raise HTTPException(
            status_code=409,
            detail="The open gaps in this range are not one unbroken run; dismiss them separately",
        )
    audit(
        db,
        "REGISTER_SEQUENCE_GAP_DISMISSED",
        None,
        "RegisterSequenceGap",
        day.id,
        f"Register {register_id} transaction numbers {first}-{last}: dismiss "
        f"{len(open_numbers)} gap(s)",
        actor=user.get("user") or "ontology.user",
        after={
            "register_id": register_id,
            "transaction_number_from": first,
            "transaction_number_to": last,
            "gap_count": len(open_numbers),
            "status": "Dismissed",
            "reason": body.reason,
        },
    )
    await db.commit()
    return {
        "store_id": store_id,
        "business_date": business_date,
        "register_id": register_id,
        "transaction_number_from": first,
        "transaction_number_to": last,
        "dismissed": len(open_numbers),
        "status": "Dismissed",
    }
