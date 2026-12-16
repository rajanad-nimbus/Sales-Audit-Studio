"""Store-day job kinds: settle (open, total, close) and audit (reconcile one closed day)."""

import logging
import os
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

from model_base import utcnow
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs import queue
from apps.jobs.models import CUTOFF, EVENT, PERSON_WAITING, SWEEP, AuditJob
from apps.system.models import SystemOption
from apps.system.options import AUDIT_PIPELINE_KEY, audit_pipeline

logger = logging.getLogger(__name__)

SETTLE = "settle"
AUDIT = "audit"
RETURN_REAUDIT = "return_reaudit"
# Keyed by store and settlement date (held in the job's business_date).
BANK_SETTLEMENT = "bank_settlement"
# Keyed by source (in store_id) and the day it was asked for.
POLL = "poll"
INTRADAY_AUDIT = "intraday_audit"


async def jobs_pipeline(db: AsyncSession) -> bool:
    return await audit_pipeline(db) == "jobs"


async def enqueue_settle_jobs(db: AsyncSession, store_days: set[tuple[str, str]]) -> int:
    """One settle job per store-day, in the caller's transaction. Returns how many were asked for."""
    for store_id, business_date in sorted(store_days):
        await queue.enqueue(db, SETTLE, store_id, business_date)
    return len(store_days)


async def enqueue_imported_store_days(
    db: AsyncSession, store_days: set[tuple[str, str]]
) -> tuple[int, int]:
    """After an import: settle each open day, and re-audit each day already closed.

    A late delivery leaves a closed day closed with its totals marked stale: recalculating
    them stays a person's action, since they feed Finance. Its findings are refreshed by an
    audit job, whose clock starts now. Returns (settle jobs, audit jobs) asked for.
    """
    from apps.store_days.models import StoreDay

    closed: set[tuple[str, str]] = set()
    for batch in _chunks(sorted(store_days)):
        rows = await db.execute(
            select(StoreDay.store_id, StoreDay.business_date).where(
                tuple_(StoreDay.store_id, StoreDay.business_date).in_(batch),
                StoreDay.status == "Closed",
            )
        )
        closed.update((store_id, business_date) for store_id, business_date in rows.all())
    for store_id, business_date in sorted(closed):
        await queue.enqueue(db, AUDIT, store_id, business_date)
    return await enqueue_settle_jobs(db, store_days - closed), len(closed)


def _chunks(items: list, size: int = 500):
    for start in range(0, len(items), size):
        yield items[start : start + size]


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


async def enqueue_return_reaudit(
    db: AsyncSession, store_id: str, business_date: str, transaction_ids: list[str]
) -> None:
    """Another store-day's audit found these returns over-sold: this store-day's job flags them."""
    await queue.enqueue(
        db, RETURN_REAUDIT, store_id, business_date, transaction_ids=transaction_ids
    )


async def run_return_reaudit(db: AsyncSession, job: AuditJob) -> None:
    """Re-audit the listed returns against what their sales carried, under this store-day's lock.

    Only returns that belong to this store-day are written. It runs whether the day is open or
    closed, as the direct re-audit does.
    """
    from apps.ingest.audit_rules import flag_returns_over_sold, load_lines
    from apps.ingest.reconciliation import create_reconciliation_cases
    from apps.store_days.freshness import lock_store_day_identity
    from apps.transactions.models import CanonicalTransaction

    await lock_store_day_identity(db, job.store_id, job.business_date)
    returns = [
        transaction
        for transaction in (
            await db.execute(
                select(CanonicalTransaction)
                .where(
                    CanonicalTransaction.id.in_(job.transaction_ids or []),
                    CanonicalTransaction.store_id == job.store_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
        if str(transaction.business_date)[:10] == job.business_date
    ]
    findings = []

    def flag(exception_type, amount, transaction):
        findings.append(
            (
                exception_type,
                transaction.store_id,
                transaction.business_date,
                amount,
                [transaction.id],
                transaction.currency,
            )
        )
        transaction.reconciliation_status, transaction.disposition = "Exception", "Awaiting"

    lines = await load_lines(db, [transaction.id for transaction in returns])
    await flag_returns_over_sold(db, returns, lines, flag)
    await create_reconciliation_cases(db, findings)
    await db.commit()


async def enqueue_bank_settlement_jobs(
    db: AsyncSession, scopes: set[tuple[str, str]], *, trigger: str = EVENT
) -> int:
    """One bank-settlement job per (store, settlement date). Returns how many were asked for."""
    for store_id, settlement_date in sorted(scopes):
        await queue.enqueue(db, BANK_SETTLEMENT, store_id, settlement_date, trigger=trigger)
    return len(scopes)


async def run_bank_settlement(db: AsyncSession, job: AuditJob) -> None:
    """Reconcile one store's bank evidence for one settlement date, in one transaction.

    The cases it raises are then investigated, as they are after a Store Day audit.
    """
    from apps.ingest import reconciliation
    from apps.ingest.auto_audit import investigate_bank_cases

    try:
        await reconciliation.reconcile_bank_settlements(
            db, job.business_date, store_ids={job.store_id}, store_day_lock=True
        )
    except Exception as error:
        await reconciliation.record_failed_run(
            db,
            operation="bank-settlement",
            date_kind="settlement_date",
            run_date=job.business_date,
            store_ids={job.store_id},
            error=error,
        )
        raise
    await db.commit()
    await investigate_bank_cases(db, job.business_date, {job.store_id})


async def _trickle_days(db: AsyncSession, page: list, lineages: set[str]) -> set[tuple[str, str]]:
    """Which of a page's store-days hold records from a trickle source."""
    if not lineages:
        return set()
    from apps.transactions.models import CanonicalTransaction

    keys = [(row[0], row[1]) for row in page]
    rows = await db.execute(
        select(CanonicalTransaction.store_id, CanonicalTransaction.business_date)
        .where(
            tuple_(CanonicalTransaction.store_id, CanonicalTransaction.business_date).in_(keys),
            CanonicalTransaction.source_lineage.in_(lineages),
        )
        .distinct()
    )
    return {(store, day) for store, day in rows.all()}


async def trickle_lineages(db: AsyncSession) -> set[str]:
    from apps.ingest import source_settings
    from apps.ingest.common import LINEAGE

    return {
        LINEAGE[source]
        for source, state in (await source_settings.load(db)).items()
        if source_settings.is_trickle(state) and source in LINEAGE
    }


async def is_open_trickle_day(db: AsyncSession, store_id: str, business_date: str) -> bool:
    """An Open Store Day that holds records from a trickle source."""
    from apps.store_days.models import StoreDay

    status = await db.scalar(
        select(StoreDay.status).where(
            StoreDay.store_id == store_id, StoreDay.business_date == business_date
        )
    )
    if status != "Open":
        return False
    return bool(await _trickle_days(db, [(store_id, business_date)], await trickle_lineages(db)))


async def enqueue_intraday_audit(db: AsyncSession, store_id: str, business_date: str) -> str:
    """A person asked for an audit of an open trickle day now: run it ahead of ordinary jobs."""
    return await queue.enqueue(db, INTRADAY_AUDIT, store_id, business_date, priority=PERSON_WAITING)


async def run_intraday_audit(db: AsyncSession, job: AuditJob) -> None:
    """Deterministic rules only, on a day that stays open.

    Unlike ``run_audit`` it never runs the AI case investigation or exports, and it does not
    close the day: the real audit still follows the close.
    """
    from apps.ingest import reconciliation
    from apps.store_days.freshness import lock_store_day_identity

    store_id, business_date = job.store_id, job.business_date
    await lock_store_day_identity(db, store_id, business_date)
    if not await is_open_trickle_day(db, store_id, business_date):
        logger.info(
            "intraday audit skipped: %s/%s is not an open trickle day", store_id, business_date
        )
        return
    policy = await reconciliation.active_reconciliation_policy(db)
    await reconciliation.reconcile(
        db, business_date, store_ids={store_id}, store_day_lock=True, policy=policy
    )
    await db.commit()


async def enqueue_due_polls(db: AsyncSession, *, now: datetime | None = None) -> int:
    """A poll job for each trickle source Nimbus pulls from, once per its interval.

    Run on every worker; a poll job enqueued within the interval already covers the moment.
    Returns how many were added.
    """
    if not await jobs_pipeline(db):
        return 0
    from apps.ingest import source_settings

    now = now or utcnow()
    added = 0
    for source, state in sorted((await source_settings.load(db)).items()):
        if source not in source_settings.PULLED or not state["enabled"]:
            continue
        if not source_settings.is_trickle(state) or not source_settings.shopify_configured():
            continue
        interval = timedelta(minutes=state["poll_interval_minutes"])
        outcome = await queue.enqueue(
            db,
            POLL,
            source,
            now.date().isoformat(),
            trigger=SWEEP,
            # Due again exactly one interval after the last poll was asked for.
            unless_enqueued_since=now - interval + timedelta(seconds=1),
            now=now,
        )
        added += outcome == queue.ENQUEUED
    await db.commit()
    return added


async def run_poll(db: AsyncSession, job: AuditJob, *, now: datetime | None = None) -> None:
    """Pull a trickle source's recent records and file them as small store-day deliveries.

    Nothing is enqueued: a trickle day is settled only by its Day Close, its online cutoff or a
    person's intra-day audit. A rate-limited poll just waits for the next interval.
    """
    from apps.ingest import source_settings, store_day_deliveries
    from apps.ingest.shopify import adapter as shopify_adapter
    from apps.ingest.shopify.scheduler import SourceDisabledDuringSync

    if job.store_id != "Shopify":
        raise ValueError(f"No poller for source {job.store_id}")
    state = (await source_settings.load(db))["Shopify"]
    if not state["enabled"] or not source_settings.is_trickle(state):
        return  # switched off or back to end-of-day since it was enqueued
    now = now or utcnow()
    interval = timedelta(minutes=state["poll_interval_minutes"])
    try:
        # Two intervals back, so a poll that ran late still sees what the last one missed.
        feed = await shopify_adapter.fetch_shopify_feed(
            os.getenv("SHOPIFY_STORE_ID", "SHOPIFY-MAIN"),
            created_at_min=now - 2 * interval,
            created_at_max=now,
        )
    except shopify_adapter.ShopifyAPIError as error:
        if str(error).startswith("Status 429"):
            logger.info("Shopify poll rate-limited; waiting for the next interval")
            return
        raise

    async def still_enabled() -> None:
        """Hold the source's settings through each delivery's commit, so a switch-off waits."""
        row = await source_settings.lock_source_settings(db, "Shopify", shared=True)
        if row is not None and not row.enabled:
            raise SourceDisabledDuringSync("Shopify was switched off while polling")

    async def commit_delivery(_totals: dict) -> None:
        await db.commit()

    try:
        await store_day_deliveries.ingest_store_day_deliveries(
            db,
            "Shopify",
            f"SHOPIFY-POLL-{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}",
            feed.get("Shopify", []),
            before_each=still_enabled,
            after_each=commit_delivery,
        )
    except SourceDisabledDuringSync:
        await db.rollback()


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
    lineages = await trickle_lineages(db)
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
        trickle_days = await _trickle_days(db, page, lineages)
        for store_id, business_date, version, stale, updated_at, last_settle, day_close in page:
            # Data trickling into a day is not a reason to settle it: only its Day Close, its
            # cutoff or a person's request is.
            totals_due = (version < 1 or stale) and (store_id, business_date) not in trickle_days
            missed = _latest(updated_at if totals_due else None, day_close)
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
