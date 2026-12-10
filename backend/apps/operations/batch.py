"""Daily transaction-log batch: load the day's feeds, then reconcile. Entry point for a scheduler (cron)."""

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, investigation_service
from apps.database_errors import violates_unique_constraint
from apps.ingest import reconciliation, source_settings, store_day_deliveries
from apps.ingest.manifests import validate_business_date
from apps.ingest.shopify import adapter as shopify_adapter
from apps.ingest.simulation import simulate_feed
from apps.operations.models import BatchRun

RUN_STALE_AFTER_HOURS = 26
logger = logging.getLogger(__name__)


class BatchRunOwnershipLost(RuntimeError):
    """Raised when a worker's batch claim was recovered by another worker."""


def safe_batch_failure(error: BaseException) -> str:
    """Describe a failed run without persisting source payloads or driver details."""
    if isinstance(error, reconciliation.ReconciliationCapacityError):
        return str(error)
    if isinstance(error, BatchRunOwnershipLost):
        return "Batch ownership was lost; another worker recovered this run"
    if isinstance(error, HTTPException):
        return f"Batch failed with HTTP status {error.status_code}"
    return f"Batch failed ({type(error).__name__})"


def _is_active_batch_conflict(exc: IntegrityError) -> bool:
    """Recognize the one-running-batch-per-date constraint across supported databases."""
    return violates_unique_constraint(
        exc,
        constraint_names={"uq_batch_runs_one_running_per_date"},
        sqlite_messages={"UNIQUE constraint failed: batch_runs.business_date"},
    )


async def run_daily_batch(
    db: AsyncSession,
    business_date: str,
    feeds: dict | None = None,
    trigger: str = "manual",
    rerun: bool = False,
    request=None,
) -> BatchRun:
    validate_batch_date(business_date)
    run = await claim_batch(db, business_date, trigger, rerun)
    try:
        store_days: set[tuple[str, str]] = set()
        counts = await execute_batch(db, run, business_date, feeds, store_days)
        from apps.jobs.store_day_jobs import jobs_pipeline

        if await jobs_pipeline(db):
            return await hand_to_jobs(db, run, business_date, counts, store_days)
        await complete_batch(
            db,
            run,
            business_date,
            counts,
            {"matched_pairs": 0, "cases_created": 0},
        )
    except asyncio.CancelledError as exc:
        await asyncio.shield(record_batch_failure(db, run.id, business_date, exc))
        raise
    except Exception as exc:  # keep the failure visible instead of losing the run
        return await record_batch_failure(db, run.id, business_date, exc)

    if trigger == "schedule":
        try:
            from apps.store_days.automation import open_next_business_day

            opening = await open_next_business_day(
                db, business_date, batch_run_id=run.id
            )
            run.store_day_open_status = opening["status"]
            run.store_days_opened = opening["opened"]
            run.store_days_already_open = opening["already_open"]
            run.store_day_open_error = opening["detail"]
            await db.commit()
        except Exception as exc:
            logger.exception("Automatic next-day Store Day opening failed after batch %s", run.id)
            await db.rollback()
            run = await load_batch(db, run.id)
            run.store_day_open_status = "Failed"
            run.store_day_open_error = f"Store Day opening failed ({type(exc).__name__})"
            await db.commit()

    run_id = run.id
    await run_store_day_agent_safely(db, business_date, run_id)
    await run_reconciliation_safely(db, business_date, run_id)

    try:
        from apps.exports.routes import auto_export_valid_transactions

        await auto_export_valid_transactions(db, request)
    except Exception:
        logger.exception("Automatic transaction export could not start after batch %s", run_id)
        await db.rollback()

    run = await load_batch(db, run_id)
    run = await run_optional_investigation(db, run, business_date)
    return run


async def run_store_day_agent_safely(db: AsyncSession, business_date: str, run_id: str) -> None:
    """Settle store days after a successful batch; never raises."""
    try:
        from apps.store_days.automation import run_store_day_agent

        settled = await run_store_day_agent(db, business_date)
        logger.info("Store-day agent after batch %s: %s", run_id, settled)
    except Exception:
        logger.exception("Store-day agent could not run after batch %s", run_id)
        await db.rollback()


async def run_reconciliation_safely(db: AsyncSession, business_date: str, run_id: str) -> None:
    """Run downstream reconciliation for Store Days the agent actually closed."""
    try:
        from apps.store_days.automation import closed_store_ids_for_date

        closed_store_ids = await closed_store_ids_for_date(db, business_date)
        if not closed_store_ids:
            audit(
                db,
                "BATCH_RECONCILIATION_DEFERRED",
                None,
                "BatchRun",
                run_id,
                "Post-close reconciliation deferred because no Store Day is operationally closed",
                actor="batch-scheduler",
                after={"business_date": business_date, "reason": "store_day_not_closed"},
            )
            await db.commit()
            return
        outcome = await reconciliation.reconcile(db, business_date, store_ids=closed_store_ids)
        await db.execute(
            update(BatchRun)
            .where(BatchRun.id == run_id, BatchRun.status == "Succeeded")
            .values(
                matched_pairs=outcome["matched_pairs"],
                cases_created=outcome["cases_created"],
            )
        )
        audit(
            db,
            "BATCH_RECONCILED",
            None,
            "BatchRun",
            run_id,
            f"Post-close reconciliation completed: {outcome['matched_pairs']} matched pair(s), "
            f"{outcome['cases_created']} case(s) created",
            actor="batch-scheduler",
        )
        await db.commit()
        logger.info("Reconciliation after batch %s: %s", run_id, outcome)
    except Exception as exc:
        logger.exception("Post-close reconciliation failed after batch %s", run_id)
        await db.rollback()
        audit(
            db,
            "BATCH_RECONCILIATION_FAILED",
            None,
            "BatchRun",
            run_id,
            f"Post-close reconciliation failed ({type(exc).__name__}); loaded batch remains successful",
            actor="batch-scheduler",
        )
        await db.commit()


def validate_batch_date(business_date: str) -> None:
    """Translate an invalid business date into the batch API's validation response."""
    try:
        validate_business_date(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def claim_batch(db: AsyncSession, business_date: str, trigger: str, rerun: bool) -> BatchRun:
    """Reject conflicting runs, recover stale ownership, and persist a new run claim."""
    done = (
        (
            await db.execute(
                select(BatchRun).where(
                    BatchRun.business_date == business_date, BatchRun.status == "Succeeded"
                )
            )
        )
        .scalars()
        .first()
    )
    if done and not rerun:
        raise HTTPException(
            status_code=409,
            detail=f"Batch for {business_date} already succeeded; pass rerun=true to repeat",
        )
    now = utcnow()
    running = (
        await db.execute(
            select(BatchRun)
            .where(BatchRun.business_date == business_date, BatchRun.status == "Running")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if running:
        last_activity = running.heartbeat_at or running.started_at
        if last_activity.tzinfo is None:
            last_activity = last_activity.replace(tzinfo=UTC)
        age = now - last_activity
        if age <= timedelta(hours=RUN_STALE_AFTER_HOURS):
            raise HTTPException(
                status_code=409, detail=f"A batch for {business_date} is already running"
            )
        running.status = "Failed"
        running.finished_at = now
        running.error = (
            f"Recovered stale Running batch after {age.total_seconds() / 3600:.1f} hours"
        )
        audit(
            db,
            "BATCH_STALE_RECOVERED",
            None,
            "BatchRun",
            running.id,
            f"Marked abandoned batch {running.id} failed before retrying {business_date}",
            actor="batch-scheduler",
        )

    run = BatchRun(
        id=str(uuid.uuid4()),
        business_date=business_date,
        trigger=trigger,
        status="Running",
        heartbeat_at=now,
    )
    db.add(run)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if _is_active_batch_conflict(exc):
            raise HTTPException(
                status_code=409, detail=f"A batch for {business_date} is already running"
            ) from exc
        raise
    return run


async def hand_to_jobs(
    db: AsyncSession,
    run: BatchRun,
    business_date: str,
    counts: dict,
    store_days: set[tuple[str, str]],
) -> BatchRun:
    """Ingest is done: queue a settle job per store-day. The run stays Running until they finish."""
    from apps.jobs.store_day_jobs import enqueue_settle_jobs

    await enqueue_settle_jobs(db, store_days)
    handed = await db.execute(
        update(BatchRun)
        .where(BatchRun.id == run.id, BatchRun.status == "Running")
        .values(
            source_counts=counts,
            transactions_loaded=sum(count["canonical_created"] for count in counts.values()),
            awaiting_store_days=[list(key) for key in sorted(store_days)],
            heartbeat_at=utcnow(),
        )
    )
    if handed.rowcount != 1:
        raise BatchRunOwnershipLost(f"Batch run {run.id} no longer owns {business_date}")
    await db.commit()
    return await load_batch(db, run.id)


async def finalize_batches(db: AsyncSession) -> list[str]:
    """Decide every jobs-mode run whose store-day jobs are all finished.

    Succeeded when every settle and audit job is Done; Partial when ingest succeeded but a job
    failed; a run with a job still waiting or running is left Running (its heartbeat renewed).
    Returns the outcomes decided. The caller commits.
    """
    from apps.jobs.models import FAILED, PENDING, RUNNING, AuditJob
    from apps.jobs.store_day_jobs import AUDIT, SETTLE

    runs = (
        (
            await db.execute(
                select(BatchRun)
                .where(BatchRun.status == "Running", BatchRun.awaiting_store_days.is_not(None))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    outcomes = []
    for run in runs:
        keys = [tuple(key) for key in run.awaiting_store_days]
        started = run.started_at if run.started_at.tzinfo else run.started_at.replace(tzinfo=UTC)
        rows = (
            await db.execute(
                select(AuditJob.status, AuditJob.finished_at).where(
                    AuditJob.kind.in_((SETTLE, AUDIT)),
                    tuple_(AuditJob.store_id, AuditJob.business_date).in_(keys),
                )
            )
        ).all()
        if any(status in (PENDING, RUNNING) for status, _ in rows):
            run.heartbeat_at = utcnow()
            continue
        failed = any(
            status == FAILED
            and finished is not None
            and (finished if finished.tzinfo else finished.replace(tzinfo=UTC)) >= started
            for status, finished in rows
        )
        run.status = "Partial" if failed else "Succeeded"
        run.finished_at = utcnow()
        run.heartbeat_at = None
        run.awaiting_store_days = None
        audit(
            db,
            "BATCH_COMPLETED",
            None,
            "BatchRun",
            run.id,
            f"Daily batch {run.business_date}: {run.transactions_loaded} transactions loaded; "
            f"store-day jobs {'finished with a failure' if failed else 'all finished'}",
            actor="batch-scheduler",
        )
        outcomes.append(run.status)
    return outcomes


async def execute_batch(
    db: AsyncSession,
    run: BatchRun,
    business_date: str,
    feeds: dict | None,
    store_days: set[tuple[str, str]] | None = None,
):
    """Load each feed as one delivery per store-day, checkpointing after each delivery."""
    if feeds is None:
        feeds = await resolve_batch_feeds(db, business_date)
    counts = {}
    for source, records in feeds.items():

        async def checkpoint(totals: dict, source: str = source) -> None:
            counts[source] = {key: value for key, value in totals.items() if key != "deliveries"}
            await checkpoint_batch_progress(db, run.id, business_date, counts)

        await store_day_deliveries.ingest_store_day_deliveries(
            db,
            source,
            f"BATCH-{business_date}-{run.id[:6]}-{source}",
            records,
            after_each=checkpoint,
            store_days=store_days,
        )
    return counts


async def resolve_batch_feeds(db: AsyncSession, business_date: str) -> dict:
    """Build configured simulated feeds and fetch the live Shopify feed when enabled."""
    wanted = await source_settings.batch_sources(db)
    feeds = {
        source: rows for source, rows in simulate_feed(business_date).items() if source in wanted
    }
    batch_start = datetime.fromisoformat(business_date).replace(tzinfo=UTC)
    if "Shopify" in wanted and os.getenv("SHOPIFY_STORE_URL"):
        feeds.update(
            await shopify_adapter.fetch_shopify_feed(
                store_id=os.getenv("SHOPIFY_STORE_ID", "SHOPIFY-MAIN"),
                created_at_min=batch_start,
                created_at_max=batch_start + timedelta(days=1),
                day_totals=True,
            )
        )
    return feeds


async def checkpoint_batch_progress(
    db: AsyncSession, run_id: str, business_date: str, counts: dict
) -> None:
    """Persist progress and prove the worker still owns the active batch run."""
    checkpoint = await db.execute(
        update(BatchRun)
        .where(
            BatchRun.id == run_id,
            BatchRun.status == "Running",
        )
        .values(
            source_counts=dict(counts),
            transactions_loaded=sum(count["canonical_created"] for count in counts.values()),
            heartbeat_at=utcnow(),
        )
    )
    if checkpoint.rowcount != 1:
        raise BatchRunOwnershipLost(f"Batch run {run_id} no longer owns {business_date}")
    await db.commit()


async def complete_batch(
    db: AsyncSession, run: BatchRun, business_date: str, counts: dict, reconciliation_result: dict
) -> None:
    """Mark the owned batch successful and commit its completion audit event."""
    transactions_loaded = sum(count["canonical_created"] for count in counts.values())
    completion = await db.execute(
        update(BatchRun)
        .where(
            BatchRun.id == run.id,
            BatchRun.status == "Running",
        )
        .values(
            source_counts=counts,
            transactions_loaded=transactions_loaded,
            matched_pairs=reconciliation_result["matched_pairs"],
            cases_created=reconciliation_result["cases_created"],
            status="Succeeded",
            finished_at=utcnow(),
            heartbeat_at=None,
        )
    )
    if completion.rowcount != 1:
        raise BatchRunOwnershipLost(f"Batch run {run.id} no longer owns {business_date}")
    audit(
        db,
        "BATCH_COMPLETED",
        None,
        "BatchRun",
        run.id,
        f"Daily batch {business_date}: {transactions_loaded} transactions loaded; "
        "downstream reconciliation follows as a separate stage",
        actor="batch-scheduler",
    )
    await db.commit()


async def record_batch_failure(
    db: AsyncSession, run_id: str, business_date: str, error: BaseException
) -> BatchRun:
    """Persist the failure of a still-owned run without overwriting recovered ownership."""
    await db.rollback()
    safe_error = safe_batch_failure(error)
    failure = await db.execute(
        update(BatchRun)
        .where(
            BatchRun.id == run_id,
            BatchRun.status == "Running",
        )
        .values(status="Failed", finished_at=utcnow(), error=safe_error, heartbeat_at=None)
    )
    if failure.rowcount == 1:
        audit(
            db,
            "BATCH_FAILED",
            None,
            "BatchRun",
            run_id,
            f"Daily batch {business_date} failed: {safe_error}",
            actor="batch-scheduler",
        )
    await db.commit()
    return await load_batch(db, run_id)


async def load_batch(db: AsyncSession, run_id: str) -> BatchRun:
    """Reload current durable state after a worker commits or recovers its run."""
    return (
        await db.execute(
            select(BatchRun).where(BatchRun.id == run_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def run_optional_investigation(
    db: AsyncSession, run: BatchRun, business_date: str
) -> BatchRun:
    """Run optional investigation after batch success; its failure cannot undo the batch."""
    run_id = run.id
    try:
        if (await agent_settings.load(db))["auto_investigate"]:
            await investigation_service.auto_investigate(db, business_date)
            await investigation_service.resume_waiting_cases(db, business_date)
    except Exception:
        logger.exception("Automatic investigation failed after batch %s completed", run_id)
        await db.rollback()
        return await load_batch(db, run_id)
    return run
