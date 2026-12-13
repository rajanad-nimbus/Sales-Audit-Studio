"""Enqueue, claim, renew, finish and retry audit jobs.

Every change to which job exists for a key (kind, store, date) happens under that key's
advisory lock, so a key never has more than one Pending or Running job. Claiming only moves an
existing job from Pending to Running, with SKIP LOCKED so workers never wait on each other.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from model_base import utcnow
from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import DBAPIError, DisconnectionError, InterfaceError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.jobs.models import DONE, EVENT, FAILED, ORDINARY, PENDING, RUNNING, AuditJob

logger = logging.getLogger(__name__)

LEASE = timedelta(minutes=10)
LEASE_RENEWAL_SECONDS = 60
# Waits before each retry of a transient failure; after the last, the job fails.
RETRY_BACKOFF = tuple(timedelta(minutes=minutes) for minutes in (1, 2, 4, 8, 16))
MAX_RETRIES = len(RETRY_BACKOFF)
# Postgres deadlock and serialization failures: the work is sound, the timing was not.
TRANSIENT_SQLSTATES = {"40P01", "40001"}

ENQUEUED, ALREADY_PENDING, RERUN_REQUESTED, ALREADY_COVERED = (
    "enqueued",
    "already pending",
    "rerun requested",
    "already covered",
)

Handler = Callable[[AsyncSession, AuditJob], Awaitable[None]]


class LeaseLost(Exception):
    """Another worker reclaimed this job after its lease expired."""


def is_transient(error: BaseException) -> bool:
    """Deadlocks, serialization failures, lost connections, lost leases and rules not yet loaded are worth a retry.

    Anything else (the capacity guard, validation errors, missing reference data, bugs) fails at
    once: running the same work again gives the same answer.
    """
    from integrations.ontology.audit_controls import AuditRulesUnavailable

    # Rules not loaded yet (a release just published, Ontology Studio briefly unreachable): the job is sound.
    if isinstance(
        error,
        LeaseLost | AuditRulesUnavailable | ConnectionError | DisconnectionError | InterfaceError,
    ):
        return True
    if isinstance(error, DBAPIError):
        if error.connection_invalidated:
            return True
        original = getattr(error, "orig", None)
        sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
        return sqlstate in TRANSIENT_SQLSTATES
    return False


def scrub_error(error: BaseException) -> str:
    """Describe a failure without driver details or source data, as batch failures do."""
    from apps.ingest.reconciliation import ReconciliationCapacityError

    if isinstance(error, ReconciliationCapacityError):
        return str(error)
    from integrations.ontology.audit_controls import AuditRulesUnavailable

    if isinstance(error, LeaseLost):
        return "The job's lease expired; another worker took it over"
    if isinstance(error, AuditRulesUnavailable):
        return "Waiting for the approved Sales Audit rules (AuditRulesUnavailable)"
    return f"Audit job failed ({type(error).__name__})"


async def lock_job_key(db: AsyncSession, kind: str, store_id: str, business_date: str) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    key = f"audit-job:{kind}:{len(store_id)}:{store_id}:{business_date}"
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


async def enqueue(
    db: AsyncSession,
    kind: str,
    store_id: str,
    business_date: str,
    *,
    priority: int = ORDINARY,
    trigger: str = EVENT,
    unless_enqueued_since: datetime | None = None,
    transaction_ids: list[str] | None = None,
    now: datetime | None = None,
) -> str:
    """Ask for a job to run, inside the caller's transaction; the caller commits.

    A waiting job already covers the request (it takes the higher priority). A running job may
    have read its data already, so it is asked to run once more when it finishes.

    Timers pass ``unless_enqueued_since``, the moment that made the work due: a job of this kind
    enqueued since then already covers it, so timers on several workers never add another.

    ``transaction_ids`` are merged into a waiting or running job's own list.

    Returns ENQUEUED, ALREADY_PENDING, RERUN_REQUESTED or ALREADY_COVERED.
    """
    await lock_job_key(db, kind, store_id, business_date)
    if unless_enqueued_since is not None:
        covering = await db.scalar(
            select(AuditJob.id)
            .where(
                AuditJob.kind == kind,
                AuditJob.store_id == store_id,
                AuditJob.business_date == business_date,
                AuditJob.enqueued_at >= unless_enqueued_since,
            )
            .limit(1)
        )
        if covering is not None:
            return ALREADY_COVERED
    active = (
        (
            await db.execute(
                select(AuditJob)
                .where(
                    AuditJob.kind == kind,
                    AuditJob.store_id == store_id,
                    AuditJob.business_date == business_date,
                    AuditJob.status.in_((PENDING, RUNNING)),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    pending = next((job for job in active if job.status == PENDING), None)
    if pending is not None:
        pending.priority = min(pending.priority, priority)
        pending.transaction_ids = _merged(pending.transaction_ids, transaction_ids)
        return ALREADY_PENDING
    running = next((job for job in active if job.status == RUNNING), None)
    if running is not None:
        if not running.rerun_requested:
            running.rerun_requested_at = now or utcnow()
        running.rerun_requested = True
        running.priority = min(running.priority, priority)
        running.transaction_ids = _merged(running.transaction_ids, transaction_ids)
        return RERUN_REQUESTED
    now = now or utcnow()
    db.add(
        AuditJob(
            id=str(uuid.uuid4()),
            kind=kind,
            store_id=store_id,
            business_date=business_date,
            status=PENDING,
            priority=priority,
            attempts=0,
            rerun_requested=False,
            trigger=trigger,
            transaction_ids=_merged(None, transaction_ids),
            available_at=now,
            enqueued_at=now,
        )
    )
    await db.flush()
    return ENQUEUED


def _merged(current: list[str] | None, more: list[str] | None) -> list[str] | None:
    if not more:
        return current
    return sorted(set(current or ()) | set(more))


async def claim(
    db: AsyncSession, worker_id: str, *, limit: int = 1, now: datetime | None = None
) -> list[AuditJob]:
    """Take up to `limit` runnable jobs in one short transaction, and commit the claim.

    Runnable: Pending and due, or Running with an expired lease (its worker is gone, which counts
    as a failed attempt). People-waiting jobs go first, then the oldest.
    """
    now = now or utcnow()
    jobs = (
        (
            await db.execute(
                select(AuditJob)
                .where(
                    or_(
                        (AuditJob.status == PENDING) & (AuditJob.available_at <= now),
                        (AuditJob.status == RUNNING) & (AuditJob.lease_until < now),
                    )
                )
                .order_by(AuditJob.priority, AuditJob.enqueued_at, AuditJob.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    claimed = []
    for job in jobs:
        if job.status == RUNNING:
            job.attempts += 1
            if job.attempts > MAX_RETRIES:
                job.status = FAILED
                job.last_error = scrub_error(LeaseLost())
                job.finished_at = now
                job.claimed_by = None
                job.lease_until = None
                continue
        job.status = RUNNING
        job.claimed_by = worker_id
        job.lease_until = now + LEASE
        job.started_at = now
        claimed.append(job)
    await db.commit()
    return claimed


async def renew_lease(
    db: AsyncSession, job_id: str, worker_id: str, *, now: datetime | None = None
) -> bool:
    """Extend the lease while the worker still owns the job; False once it has lost it."""
    now = now or utcnow()
    result = await db.execute(
        update(AuditJob)
        .where(AuditJob.id == job_id, AuditJob.claimed_by == worker_id, AuditJob.status == RUNNING)
        .values(lease_until=now + LEASE)
    )
    await db.commit()
    return result.rowcount == 1


async def _owned(db: AsyncSession, job_id: str, worker_id: str) -> AuditJob:
    job = (
        await db.execute(
            select(AuditJob)
            .where(AuditJob.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if job.status != RUNNING or job.claimed_by != worker_id:
        raise LeaseLost()
    return job


async def finish(db: AsyncSession, job: AuditJob, worker_id: str, *, now: datetime | None = None):
    """Mark the job done in the work's own transaction, so the work and its record commit together.

    A rerun request made while it ran becomes a fresh waiting job.
    """
    now = now or utcnow()
    await lock_job_key(db, job.kind, job.store_id, job.business_date)
    owned = await _owned(db, job.id, worker_id)
    owned.status = DONE
    owned.finished_at = now
    owned.lease_until = None
    owned.last_error = None
    rerun, owned.rerun_requested = owned.rerun_requested, False
    requested_at, owned.rerun_requested_at = owned.rerun_requested_at, None
    await db.flush()
    if rerun:
        # Timed from the request, so the latency clock counts the wait behind this run.
        await enqueue(
            db,
            owned.kind,
            owned.store_id,
            owned.business_date,
            priority=owned.priority,
            transaction_ids=owned.transaction_ids,
            now=requested_at or now,
        )


async def record_failure(
    db: AsyncSession,
    job_id: str,
    worker_id: str,
    error: BaseException,
    *,
    now: datetime | None = None,
) -> AuditJob | None:
    """After the work rolled back: schedule a retry for a transient error, else fail the job.

    Returns None when the job is no longer this worker's to record.
    """
    now = now or utcnow()
    job = await db.get(AuditJob, job_id)
    if job is None:
        return None
    await lock_job_key(db, job.kind, job.store_id, job.business_date)
    try:
        job = await _owned(db, job_id, worker_id)
    except LeaseLost:
        await db.rollback()
        return None
    job.last_error = scrub_error(error)
    job.claimed_by = None
    job.lease_until = None
    retry = is_transient(error) and job.attempts < MAX_RETRIES
    if retry:
        job.status = PENDING
        job.available_at = now + RETRY_BACKOFF[job.attempts]
    else:
        job.status = FAILED
        job.finished_at = now
    job.attempts += 1
    await db.commit()
    return job


async def run_job(
    sessions: async_sessionmaker,
    job: AuditJob,
    handler: Handler,
    worker_id: str,
    *,
    clock: Callable[[], datetime] = utcnow,
) -> str:
    """Run one claimed job: work and finish in one transaction, else record the failure."""
    started = clock()
    logger.info(
        "audit job start kind=%s store=%s date=%s attempt=%s id=%s",
        job.kind,
        job.store_id,
        job.business_date,
        job.attempts + 1,
        job.id,
    )
    try:
        async with sessions() as db:
            await handler(db, job)
            await finish(db, job, worker_id, now=clock())
            await db.commit()
        outcome = DONE
    except Exception as error:
        # Every failure is recorded on the job: retried if transient, failed otherwise.
        async with sessions() as db:
            recorded = await record_failure(db, job.id, worker_id, error, now=clock())
        outcome = recorded.status if recorded is not None else "LeaseLost"
        if outcome == FAILED:
            logger.error(
                "audit job failed kind=%s store=%s date=%s id=%s error=%s",
                job.kind,
                job.store_id,
                job.business_date,
                job.id,
                scrub_error(error),
            )
    logger.info(
        "audit job finish kind=%s store=%s date=%s attempt=%s outcome=%s duration=%.2fs id=%s",
        job.kind,
        job.store_id,
        job.business_date,
        job.attempts + 1,
        outcome,
        (clock() - started).total_seconds(),
        job.id,
    )
    return outcome
