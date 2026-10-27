"""Administrator settings for stores whose POS does not send a Day Close marker."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology.nimbus import audit
from model_base import utcnow
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference
from apps.ingest import pos_cutoffs
from apps.ingest.models import StorePosCutoff
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/ingest/pos-cutoffs", tags=["POS cutoffs"])


class PosCutoffBody(BaseModel):
    cutoff_time: str = Field(max_length=5)
    cutoff_day: str = Field(default="next", max_length=4)
    cutoff_timezone: str = Field(max_length=64)


@router.get("")
async def list_pos_cutoffs(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("it", "finance"))
):
    """Stores whose POS does not send Day Close, with the cutoff that ends each store day."""
    return sorted((await pos_cutoffs.load(db)).values(), key=lambda row: row["store_id"])


@router.put("/{store_id}")
async def set_pos_cutoff(
    store_id: str,
    body: PosCutoffBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("admin")),
):
    """Mark a store as not sending POS Day Close and set the cutoff that ends its store day."""
    try:
        cutoff_time, cutoff_day, cutoff_timezone = pos_cutoffs.validate(
            body.cutoff_time, body.cutoff_day, body.cutoff_timezone
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    store = await db.scalar(
        select(FoundationReference.code).where(
            FoundationReference.category == "Store",
            FoundationReference.code == store_id,
            FoundationReference.active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(
            status_code=404, detail=f"No active store {store_id} in Foundation data"
        )
    actor = user.get("user") or user.get("email") or "admin"
    row = await db.get(StorePosCutoff, store_id, with_for_update=True)
    before = pos_cutoffs.view(row) if row else None
    if row is None:
        row = StorePosCutoff(store_id=store_id)
        db.add(row)
    row.cutoff_time, row.cutoff_day, row.cutoff_timezone = cutoff_time, cutoff_day, cutoff_timezone
    row.updated_by, row.updated_at = actor, utcnow()
    after = {
        "store_id": store_id,
        "cutoff_time": cutoff_time,
        "cutoff_day": cutoff_day,
        "cutoff_timezone": cutoff_timezone,
    }
    audit(
        db,
        "POS_CUTOFF_SET",
        None,
        "StorePosCutoff",
        store_id,
        f"Store {store_id}: POS does not send Day Close; store day ends at {pos_cutoffs.describe(after)}",
        actor=actor,
        before={k: v for k, v in before.items() if k in after} if before else None,
        after=after,
    )
    await db.commit()
    return pos_cutoffs.view(row)


@router.delete("/{store_id}")
async def remove_pos_cutoff(
    store_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("admin")),
):
    """The store's POS sends Day Close again: its store day waits for the marker, not a cutoff."""
    row = await db.get(StorePosCutoff, store_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Store {store_id} has no POS cutoff")
    actor = user.get("user") or user.get("email") or "admin"
    before = pos_cutoffs.view(row)
    await db.delete(row)
    audit(
        db,
        "POS_CUTOFF_REMOVED",
        None,
        "StorePosCutoff",
        store_id,
        f"Store {store_id}: POS sends Day Close; the cutoff was removed",
        actor=actor,
        before={k: before[k] for k in ("store_id", "cutoff_time", "cutoff_day", "cutoff_timezone")},
    )
    await db.commit()
    return {"store_id": store_id, "removed": True}
