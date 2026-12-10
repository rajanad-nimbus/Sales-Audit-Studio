"""Store-day job kinds: settle (open, total, close) and audit (reconcile one closed day)."""

import logging
from collections import Counter
from datetime import UTC, datetime

from model_base import utcnow
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs import queue
from apps.jobs.models import CUTOFF, SWEEP, AuditJob
from apps.system.models import SystemOption
from apps.system.options import AUDIT_PIPELINE_KEY, audit_pipeline

logger = logging.getLogger(__name__)

SETTLE = "settle"
AUDIT = "audit"


async def jobs_pipeline(db: AsyncSession) -> bool:
    return await audit_pipeline(db) == "jobs"


async def enqueue_settle_jobs(db: AsyncSession, store_days: set[tuple[str, str]]) -> int:
    """One settle job per store-day, in the caller's transaction. Returns how many were asked for."""
    for store_id, business_date in sorted(store_days):
        await queue.enqueue(db, SETTLE, store_id, business_date)
    return len(store_days)


async def day_closes_arrived(db: AsyncSession, store_days: set[tuple[str, str]]) -> None:
    """A register Day Close may complete a day's source boundary: settle it now, not later."""
    if store_days and await jobs_pipeline(db):
        await enqueue_settle_jobs(db, store_days)


async def store_day_closed(db: AsyncSession, store_id: str, business_date: str) -> None:
    """Every close leads to an audit: enqueue it in the transaction that closes the day."""
    if await jobs_pipeline(db):
        await queue.enqueue(db, AUDIT, store_id, business_date)


async def run_settle(db: AsyncSession, job: AuditJob) -> None:
    """Open, total and (when its source boundary is met) close this one Store Day."""
    from apps.store_days.automation import run_store_day_agent

    await run_store_day_agent(db, job.business_date, store_ids={job.store_id}, single_day=True)
    await db.commit()


async def run_audit(db: AsyncSession, job: AuditJob) -> None:
    """Reconcile one closed Store Day under its own lock, in one transaction.

    The active reconciliation policy is read once, here, and recorded on the job, so an edit
    made while the job runs applies only to later jobs. Case investigation and exports follow,
    as they do after an inline audit.
    """
    from apps.ingest import reconciliation
    from apps.ingest.auto_audit import after_reconciliation
    from apps.store_days.freshness import lock_store_day_identity
    from apps.store_days.models import StoreDay

    store_id, business_date = job.store_id, job.business_date
    await lock_store_day_identity(db, store_id, business_date)
    status = await db.scalar(
        select(StoreDay.status).where(
            StoreDay.store_id == store_id, StoreDay.business_date == business_date
        )
    )
    if status != "Closed":
        # Reopened since it was enqueued: the next close enqueues a fresh audit.
        logger.info("audit job skipped: %s/%s is %s", store_id, business_date, status)
        return
    policy = await reconciliation.active_reconciliation_policy(db)
    await db.execute(
        update(AuditJob)
        .where(AuditJob.id == job.id)
        .values(policy_id=policy.id if policy is not None else None)
    )
    try:
        await reconciliation.reconcile(
            db, business_date, store_ids={store_id}, store_day_lock=True, policy=policy
        )
    except Exception as error:
        await reconciliation.record_failed_run(
            db,
            operation="source-sales",
            date_kind="business_date",
            run_date=business_date,
            store_ids={store_id},
            error=error,
        )
        raise
    await db.commit()
    await after_reconciliation(db, business_date, {store_id}, reconciled=True)


SWEEP_PAGE = 1000


def _latest(*moments: datetime | None) -> datetime | None:
    present = [moment for moment in moments if moment is not None]
    return max(present) if present else None


def _after(moment: datetime | None, since: datetime | None) -> bool:
    """Whether something happened after the last job: no job yet, or the job came first."""
    if moment is None:
        return False
    if since is None:
        return True
    return _aware(moment) > _aware(since)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def enqueue_due_work(db: AsyncSession, *, now: datetime | None = None) -> dict:
    """The cutoff timer and the safety-net sweep, run on every worker. They only enqueue.

    Reads cheap flags, page by page with no cap, and never totals, closes or checks readiness:

    - cutoff: an open day's configured cutoff (or the end of its business date) has passed
      since its last settle job, so time alone may have made it closable;
    - sweep: an open day has missing or stale totals, or a Day Close arrived, after its last
      settle job; or a day closed after its last audit job. Events should have enqueued these;
      each one found here is counted as missed.

    Every enqueue is guarded by the moment that made it due, so several workers running this
    at once add no duplicate jobs.
    """
    if not await jobs_pipeline(db):
        return {}
    from apps.ingest import pos_cutoffs, source_settings
    from apps.ingest.models import RegisterEvent
    from apps.ingest.pos_formats.standard import DAY_CLOSE
    from apps.store_days.models import StoreDay
    from apps.store_days.readiness import time_boundaries

    now = now or utcnow()
    counts: Counter = Counter()
    settings = await source_settings.load(db)

    def last_job(kind: str):
        return (
            select(func.max(AuditJob.enqueued_at))
            .where(
                AuditJob.kind == kind,
                AuditJob.store_id == StoreDay.store_id,
                AuditJob.business_date == StoreDay.business_date,
            )
            .scalar_subquery()
        )

    last_day_close = (
        select(func.max(RegisterEvent.created_at))
        .where(
            RegisterEvent.store_id == StoreDay.store_id,
            RegisterEvent.business_date == StoreDay.business_date,
            RegisterEvent.event_type == DAY_CLOSE,
        )
        .scalar_subquery()
    )
    after = ("", "")
    while True:
        page = (
            await db.execute(
                select(
                    StoreDay.store_id,
                    StoreDay.business_date,
                    StoreDay.audit_version,
                    StoreDay.totals_stale,
                    StoreDay.updated_at,
                    last_job(SETTLE),
                    last_day_close,
                )
                .where(
                    StoreDay.status != "Closed",
                    StoreDay.reopened_by.is_(None),
                    tuple_(StoreDay.store_id, StoreDay.business_date) > after,
                )
                .order_by(StoreDay.store_id, StoreDay.business_date)
                .limit(SWEEP_PAGE)
            )
        ).all()
        if not page:
            break
        cutoffs = await pos_cutoffs.load(db, {row[0] for row in page})
        for store_id, business_date, version, stale, updated_at, last_settle, day_close in page:
            missed = _latest(updated_at if version < 1 or stale else None, day_close)
            if _after(missed, last_settle):
                outcome = await queue.enqueue(
                    db,
                    SETTLE,
                    store_id,
                    business_date,
                    trigger=SWEEP,
                    unless_enqueued_since=missed,
                    now=now,
                )
                counts["missed_settle"] += outcome == queue.ENQUEUED
                continue
            boundary = _latest(
                *(
                    moment
                    for moment in time_boundaries(
                        business_date,
                        source_settings_by_name=settings,
                        pos_cutoff=cutoffs.get(store_id),
                    )
                    if moment <= now
                )
            )
            if _after(boundary, last_settle):
                outcome = await queue.enqueue(
                    db,
                    SETTLE,
                    store_id,
                    business_date,
                    trigger=CUTOFF,
                    unless_enqueued_since=boundary,
                    now=now,
                )
                counts["cutoff_settle"] += outcome == queue.ENQUEUED
        await db.commit()
        after = (page[-1][0], page[-1][1])

    # Closes before the switch to jobs were audited by the in-process path.
    switched_at = await db.scalar(
        select(SystemOption.updated_at).where(SystemOption.key == AUDIT_PIPELINE_KEY)
    )
    after = ("", "")
    while switched_at is not None:
        page = (
            await db.execute(
                select(
                    StoreDay.store_id, StoreDay.business_date, StoreDay.closed_at, last_job(AUDIT)
                )
                .where(
                    StoreDay.status == "Closed",
                    StoreDay.closed_at >= switched_at,
                    tuple_(StoreDay.store_id, StoreDay.business_date) > after,
                )
                .order_by(StoreDay.store_id, StoreDay.business_date)
                .limit(SWEEP_PAGE)
            )
        ).all()
        if not page:
            break
        for store_id, business_date, closed_at, last_audit in page:
            if _after(closed_at, last_audit):
                outcome = await queue.enqueue(
                    db,
                    AUDIT,
                    store_id,
                    business_date,
                    trigger=SWEEP,
                    unless_enqueued_since=closed_at,
                    now=now,
                )
                counts["missed_audit"] += outcome == queue.ENQUEUED
        await db.commit()
        after = (page[-1][0], page[-1][1])

    result = {key: counts[key] for key in ("cutoff_settle", "missed_settle", "missed_audit")}
    if counts["missed_settle"] or counts["missed_audit"]:
        logger.warning(
            "safety-net sweep found store-days the events missed: settle=%s audit=%s",
            counts["missed_settle"],
            counts["missed_audit"],
        )
    return result
