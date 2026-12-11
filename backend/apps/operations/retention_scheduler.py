"""Daily execution of configured Sales Audit retention limits."""

import asyncio
import logging
import os
from datetime import UTC, datetime, time
from uuid import uuid4

from database import async_session, engine
from fastapi import HTTPException
from sqlalchemy import select, text

from apps.operations.models import RetentionPolicy, RetentionRun
from apps.operations.retention import audit_retention_run
from apps.operations.routes import RetentionRunBody, execute_retention

log = logging.getLogger(__name__)
TICK_SECONDS = 60
RUN_AFTER_UTC = time(hour=2)
MAX_BATCHES_PER_DATASET = 10
LOCK_KEY = "retention-daily-sweep"
_local_sweep_lock = asyncio.Lock()


def _actor(run_date) -> str:
    return f"retention-scheduler:{run_date.isoformat()}"


async def _try_lock():
    """Hold a cross-process lock on PostgreSQL, or a process lock on SQLite/dev."""
    if engine.dialect.name != "postgresql":
        if _local_sweep_lock.locked():
            return None, False
        await _local_sweep_lock.acquire()
        return None, True

    connection = await engine.connect()
    try:
        acquired = bool(
            (
                await connection.execute(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"),
                    {"key": LOCK_KEY},
                )
            ).scalar()
        )
        await connection.commit()
        if not acquired:
            await connection.close()
            return None, False
        return connection, True
    except BaseException:
        await connection.close()
        raise


async def _release_lock(connection, acquired: bool) -> None:
    if not acquired:
        return
    if connection is None:
        _local_sweep_lock.release()
        return
    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": LOCK_KEY}
        )
        await connection.commit()
    finally:
        await connection.close()


async def _already_ran(db, dataset: str, actor: str) -> bool:
    return bool(
        await db.scalar(
            select(RetentionRun.id)
            .where(RetentionRun.dataset == dataset, RetentionRun.performed_by == actor)
            .limit(1)
        )
    )


async def _record_failure(db, dataset: str, actor: str, message: str) -> None:
    policy = (
        await db.execute(select(RetentionPolicy).where(RetentionPolicy.dataset == dataset))
    ).scalar_one_or_none()
    if policy is None:
        return
    run = RetentionRun(
        id=str(uuid4()),
        dataset=dataset,
        retain_days=policy.retain_days,
        eligible_records=0,
        archived_records=0,
        purged_records=0,
        status="Failed",
        error=message[:2000],
        performed_by=actor,
    )
    db.add(run)
    audit_retention_run(db, run, dataset)
    await db.commit()


async def sweep_once(now: datetime | None = None, session_factory=None) -> dict:
    """Purge expired configured datasets after the daily UTC run time.

    Existing retention controls still archive before deletion, protect referenced rows,
    preserve append-only audit history, and cap work to ten bounded batches per dataset.
    """
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    if now.time() < RUN_AFTER_UTC:
        return {"status": "not_due", "datasets": {}}

    session_factory = session_factory or async_session
    lock, acquired = await _try_lock()
    if not acquired:
        return {"status": "already_running", "datasets": {}}

    actor = _actor(now.date())
    results = {}
    try:
        async with session_factory() as db:
            policies = (
                (
                    await db.execute(
                        select(RetentionPolicy.dataset).where(
                            RetentionPolicy.dataset.in_(
                                [
                                    "canonical_transactions",
                                    "source_payloads",
                                    "batch_runs",
                                    "transaction_months",
                                ]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
        if not policies:
            return {"status": "no_policies", "run_date": now.date().isoformat()}

        for dataset in sorted(policies):
            async with session_factory() as db:
                if await _already_ran(db, dataset, actor):
                    results[dataset] = {"status": "already_ran"}
                    continue

            dataset_result = {"status": "succeeded", "batches": 0, "purged_records": 0}
            if dataset == "transaction_months":
                from apps.operations.month_retention import run_month_retention

                try:
                    async with session_factory() as db:
                        months = await run_month_retention(db, today=now.date(), actor=actor)
                    dataset_result.update(
                        months_dropped=months["dropped"], months_held=months["held"]
                    )
                except Exception:
                    dataset_result["status"] = "failed"
                    dataset_result["error"] = "Month retention failed; see service logs."
                    log.exception("Scheduled month retention failed")
                results[dataset] = dataset_result
                continue
            try:
                for _ in range(MAX_BATCHES_PER_DATASET):
                    async with session_factory() as db:
                        result = await execute_retention(
                            dataset,
                            RetentionRunBody(confirm_purge=True),
                            db,
                            {"user": actor},
                        )
                    dataset_result["batches"] += 1
                    dataset_result["purged_records"] += int(result.get("purged_records", 0))
                    if not result.get("more_eligible", False):
                        break
                else:
                    dataset_result["status"] = "batch_limit_reached"
            except HTTPException as exc:
                dataset_result["status"] = "failed"
                dataset_result["error"] = str(exc.detail)
                async with session_factory() as db:
                    try:
                        await _record_failure(db, dataset, actor, str(exc.detail))
                    except Exception:
                        await db.rollback()
                        log.exception(
                            "Could not record scheduled retention failure for %s", dataset
                        )
            except Exception:
                dataset_result["status"] = "failed"
                dataset_result["error"] = "Scheduled retention run failed; see service logs."
                log.exception("Scheduled retention run failed for %s", dataset)
                async with session_factory() as db:
                    try:
                        await _record_failure(
                            db,
                            dataset,
                            actor,
                            dataset_result["error"],
                        )
                    except Exception:
                        await db.rollback()
                        log.exception(
                            "Could not record scheduled retention failure for %s", dataset
                        )
            results[dataset] = dataset_result
        return {"status": "completed", "run_date": now.date().isoformat(), "datasets": results}
    finally:
        await _release_lock(lock, acquired)


async def loop(session_factory=None, interval: float = TICK_SECONDS) -> None:
    """Check once a minute; PostgreSQL locking keeps app replicas from overlapping."""
    while True:
        await asyncio.sleep(interval)
        try:
            result = await sweep_once(session_factory=session_factory)
            if result.get("status") == "completed" and any(
                dataset.get("status") != "already_ran"
                for dataset in result.get("datasets", {}).values()
            ):
                log.info("Scheduled retention sweep: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Scheduled retention sweep failed")


def loop_enabled() -> bool:
    return os.getenv("NIMBUS_SCHEDULER", "1") != "0"
