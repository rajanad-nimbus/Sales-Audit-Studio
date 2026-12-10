"""Store-day job kinds: settle (open, total, close) and audit (reconcile one closed day)."""

import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs import queue
from apps.jobs.models import AuditJob
from apps.system.options import audit_pipeline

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
