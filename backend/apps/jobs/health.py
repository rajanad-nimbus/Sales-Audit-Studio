"""What operators see of the audit job pipeline, and when it counts as degraded."""

from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs import failed_audits
from apps.jobs.models import DONE, FAILED, PENDING, RUNNING, SWEEP, AuditJob
from apps.jobs.store_day_jobs import AUDIT
from apps.store_days.models import StoreDay

STALLED_AFTER = timedelta(minutes=30)
# A lease lasts 10 minutes and is renewed every minute.
WORKER_SILENT_AFTER = timedelta(minutes=5)
LEASE = timedelta(minutes=10)
TARGET_FAST, TARGET_ALL = timedelta(hours=1), timedelta(hours=2)
LATENCY_DAYS = 30
SWEEP_WINDOW = timedelta(hours=24)


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def pipeline_figures(db: AsyncSession, now: datetime | None = None) -> dict:
    """Queue depth, the oldest wait, running jobs, live workers, failures and sweep finds."""
    now = now or datetime.now(UTC)
    queue = dict(
        (
            await db.execute(
                select(AuditJob.kind, func.count())
                .where(AuditJob.status == PENDING)
                .group_by(AuditJob.kind)
            )
        ).all()
    )
    # A job backing off after a transient error is not yet waiting: age runs from when it is due.
    oldest = await db.scalar(
        select(func.min(AuditJob.available_at)).where(
            AuditJob.status == PENDING, AuditJob.available_at <= now
        )
    )
    leases = (
        await db.execute(
            select(AuditJob.claimed_by, AuditJob.lease_until).where(AuditJob.status == RUNNING)
        )
    ).all()
    # A lease with more than WORKER_SILENT_AFTER left was renewed within that long ago.
    alive = {
        worker
        for worker, lease in leases
        if worker and lease is not None and _aware(lease) > now + (LEASE - WORKER_SILENT_AFTER)
    }
    failed = len(await failed_audits.failed_jobs(db, {}, limit=10_000))
    swept = await db.scalar(
        select(func.count())
        .select_from(AuditJob)
        .where(AuditJob.trigger == SWEEP, AuditJob.enqueued_at >= now - SWEEP_WINDOW)
    )
    from apps.jobs.partitions import partition_figures

    return {
        **await partition_figures(db, now.date()),
        "queue_by_kind": queue,
        "oldest_pending_seconds": int((now - _aware(oldest)).total_seconds()) if oldest else None,
        "running": len(leases),
        "workers_alive": len(alive),
        "failed": failed,
        "found_by_sweep": swept or 0,
    }


async def latency_by_date(db: AsyncSession, now: datetime | None = None) -> list[dict]:
    """For each business date in the last 30 days, how fast audits followed the close.

    Each audit job is one sample. A store-day's first audit is timed from its operational close;
    a re-audit (a later job for the same store-day) from its own enqueue, since that is when new
    data asked for it. A job not yet finished is timed to now. Failed ones are never in time.
    """
    now = now or datetime.now(UTC)
    first_day = (now.date() - timedelta(days=LATENCY_DAYS - 1)).isoformat()
    rows = (
        await db.execute(
            select(
                AuditJob.store_id,
                AuditJob.business_date,
                AuditJob.status,
                AuditJob.enqueued_at,
                AuditJob.finished_at,
                StoreDay.closed_at,
            )
            .outerjoin(
                StoreDay,
                (StoreDay.store_id == AuditJob.store_id)
                & (StoreDay.business_date == AuditJob.business_date),
            )
            .where(AuditJob.kind == AUDIT, AuditJob.business_date >= first_day)
            .order_by(AuditJob.business_date, AuditJob.store_id, AuditJob.enqueued_at)
        )
    ).all()
    seen: Counter = Counter()
    dates: dict[str, dict] = {}
    for store, day, status, enqueued, finished, closed in rows:
        enqueued, finished, closed = _aware(enqueued), _aware(finished), _aware(closed)
        first = seen[(store, day)] == 0
        seen[(store, day)] += 1
        start = (closed or enqueued) if first else enqueued
        end = finished if status in (DONE, FAILED) and finished else now
        elapsed = end - start
        row = dates.setdefault(
            day, {"business_date": day, "audited": 0, "within_1h": 0, "within_2h": 0, "late": []}
        )
        row["audited"] += 1
        if status == DONE:
            row["within_1h"] += elapsed <= TARGET_FAST
            row["within_2h"] += elapsed <= TARGET_ALL
        if elapsed > TARGET_ALL or status == FAILED:
            row["late"].append(
                {"store_id": store, "minutes": int(elapsed.total_seconds() // 60), "status": status}
            )
    for row in dates.values():
        row["share_within_1h"] = round(row["within_1h"] / row["audited"], 4)
        row["share_within_2h"] = round(row["within_2h"] / row["audited"], 4)
    return [dates[day] for day in sorted(dates, reverse=True)]


def degraded_reasons(figures: dict) -> list[str]:
    """Codes for what is wrong with the pipeline; empty when it is healthy."""
    reasons = []
    oldest = figures["oldest_pending_seconds"]
    if oldest is not None and oldest > STALLED_AFTER.total_seconds():
        reasons.append("audit_queue_stalled")
    if sum(figures.get("queue_by_kind", {}).values()) and not figures["workers_alive"]:
        reasons.append("audit_workers_missing")
    if figures["running"] and not figures["workers_alive"]:
        reasons.append("audit_workers_silent")
    if figures["failed"]:
        reasons.append("audit_jobs_failed")
    if figures.get("default_partition_rows"):
        reasons.append("partition_default_rows")
    if figures.get("missing_partitions"):
        reasons.append("partitions_missing")
    return reasons


async def panel(db: AsyncSession, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    figures = await pipeline_figures(db, now)
    return {
        **figures,
        "degraded_reasons": degraded_reasons(figures),
        "latency": await latency_by_date(db, now),
        "targets": {"fast_minutes": 60, "all_minutes": 120, "share_fast": 0.95},
        "checked_at": now,
    }
