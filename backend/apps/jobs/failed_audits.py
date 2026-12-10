"""Failed audit jobs: what Finance and IT see, and the one action they have, retry."""

from datetime import datetime

from fastapi import HTTPException
from model_base import utcnow
from sqlalchemy import and_, exists, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from apps.jobs import queue
from apps.jobs.models import FAILED, PENDING, PERSON_WAITING, RUNNING, AuditJob
from apps.security import scope

LIST_LIMIT = 200


def _not_superseded():
    """A failed job counts until a later job for the same store-day and kind exists."""
    later = aliased(AuditJob)
    return ~exists().where(
        and_(
            later.kind == AuditJob.kind,
            later.store_id == AuditJob.store_id,
            later.business_date == AuditJob.business_date,
            later.enqueued_at > AuditJob.enqueued_at,
        )
    )


def view(job: AuditJob) -> dict:
    return {
        "id": job.id,
        "kind": job.kind,
        "store_id": job.store_id,
        "business_date": job.business_date,
        "attempts": job.attempts,
        "error": job.last_error,
        "failed_at": job.finished_at,
    }


async def failed_jobs(db: AsyncSession, user: dict, limit: int = LIST_LIMIT) -> list[dict]:
    """Failed jobs not since replaced by a later one, oldest first. The error is already scrubbed."""
    rows = await db.execute(
        scope.restrict(
            select(AuditJob).where(AuditJob.status == FAILED, _not_superseded()),
            user,
            AuditJob.store_id,
        )
        .order_by(AuditJob.business_date, AuditJob.store_id, AuditJob.kind)
        .limit(limit)
    )
    return [view(job) for job in rows.scalars()]


async def failed_store_days(
    db: AsyncSession, keys: list[tuple[str, str]]
) -> dict[tuple[str, str], str]:
    """Which of these store-days have a failed job still standing, with its error text."""
    if not keys:
        return {}
    rows = await db.execute(
        select(AuditJob.store_id, AuditJob.business_date, AuditJob.last_error).where(
            AuditJob.status == FAILED,
            tuple_(AuditJob.store_id, AuditJob.business_date).in_(keys),
            _not_superseded(),
        )
    )
    return {(store, day): error or "" for store, day, error in rows.all()}


async def retry_failed_job(
    db: AsyncSession, job_id: str, user: dict, *, now: datetime | None = None
) -> dict:
    """Put a failed job back in the queue with its attempts reset, ahead of ordinary jobs.

    There is no way to skip or dismiss one. The caller commits.
    """
    found = await db.scalar(
        scope.restrict(select(AuditJob).where(AuditJob.id == job_id), user, AuditJob.store_id)
    )
    if found is None:
        raise HTTPException(status_code=404, detail="Audit job not found")
    await queue.lock_job_key(db, found.kind, found.store_id, found.business_date)
    job = await db.scalar(
        select(AuditJob)
        .where(AuditJob.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job.status != FAILED:
        raise HTTPException(status_code=409, detail="Only a failed audit job can be retried")
    active = await db.scalar(
        select(AuditJob.id)
        .where(
            AuditJob.kind == job.kind,
            AuditJob.store_id == job.store_id,
            AuditJob.business_date == job.business_date,
            AuditJob.status.in_((PENDING, RUNNING)),
        )
        .limit(1)
    )
    if active is not None:
        raise HTTPException(status_code=409, detail="This store-day is already queued again")
    now = now or utcnow()
    job.status, job.attempts, job.priority = PENDING, 0, PERSON_WAITING
    job.last_error, job.claimed_by, job.lease_until = None, None, None
    job.finished_at, job.available_at, job.enqueued_at = None, now, now
    job.rerun_requested = False
    await db.flush()
    return view(job)
