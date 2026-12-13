"""Audit job worker: `python -m apps.jobs.worker`. Runs one job at a time until stopped."""

import asyncio
import logging
import os
import signal
import socket
from contextlib import suppress
from datetime import UTC, datetime

from integrations.ontology.ontology_integration import (
    integration,
    refresh_loop,
    refresh_loop_enabled,
)
from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.jobs.handlers import DEMO, HANDLERS, unknown_kind
from apps.jobs.models import AuditJob
from apps.jobs.queue import LEASE_RENEWAL_SECONDS, Handler, claim, renew_lease, run_job
from apps.jobs.store_day_jobs import enqueue_due_work
from apps.system.options import audit_pipeline

logger = logging.getLogger("apps.jobs.worker")

IDLE_POLL_SECONDS = float(os.getenv("NIMBUS_WORKER_POLL_SECONDS", "2"))
# How often each worker runs the cutoff timer and the safety-net sweep.
TIMER_SECONDS = float(os.getenv("NIMBUS_SWEEP_SECONDS", "300"))


# A worker that finds no release loaded looks again at most this often, so an unreachable Ontology Studio
# is not hit once per claimed job.
RULES_RECHECK_SECONDS = 30.0


async def ensure_rules(target=integration, *, now=None) -> bool:
    """Load the approved rule release when this worker has none; True when one is loaded.

    The release lives in each process, so a worker needs its own. Jobs that cannot get one fail safe
    (`AuditRulesUnavailable`, retried later); a worker never audits on a stale or built-in rule set.
    """
    if target.has_release:
        return True
    if not target.configured:
        return False
    now = now or datetime.now(UTC)
    checked = target.last_checked_at
    if checked is not None and (now - checked).total_seconds() < RULES_RECHECK_SECONDS:
        return False
    await target.refresh()
    if target.has_release:
        logger.info("Ontology release in use: %s", target.release_id)
    return target.has_release


def worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


async def keep_lease(sessions: async_sessionmaker, job: AuditJob, worker_id: str) -> None:
    """Renew the lease every minute while the job runs; stop once it has been lost."""
    while True:
        await asyncio.sleep(LEASE_RENEWAL_SECONDS)
        async with sessions() as db:
            if not await renew_lease(db, job.id, worker_id):
                logger.warning("audit job lease lost id=%s", job.id)
                return


async def run_once(
    sessions: async_sessionmaker,
    worker_id: str,
    *,
    handlers: dict[str, Handler] = HANDLERS,
) -> bool:
    """Claim and run one job. False when there was nothing to do, or the pipeline is "current"."""
    async with sessions() as db:
        if await audit_pipeline(db) != "jobs":
            return False
        jobs = await claim(db, worker_id, limit=1)
    if not jobs:
        return False
    job = jobs[0]
    if job.kind != DEMO:
        await ensure_rules()
    lease = asyncio.create_task(keep_lease(sessions, job, worker_id))
    try:
        await run_job(sessions, job, handlers.get(job.kind, unknown_kind), worker_id)
    finally:
        lease.cancel()
        with suppress(asyncio.CancelledError):
            await lease
    return True


async def run_timers(sessions: async_sessionmaker) -> dict:
    """The cutoff timer and the safety-net sweep. Every worker runs them; enqueuing dedupes."""
    from apps.jobs.partitions import ensure_partitions
    from apps.jobs.store_day_jobs import enqueue_due_polls
    from apps.operations.batch import finalize_batches

    async with sessions() as db:
        result = await enqueue_due_work(db)
        result["polls_enqueued"] = await enqueue_due_polls(db)
        result["batches_finished"] = len(await finalize_batches(db))
        result["partitions"] = await ensure_partitions(db)
        await db.commit()
        return result


async def serve(sessions: async_sessionmaker, worker_id: str, stop: asyncio.Event) -> None:
    logger.info("audit job worker started id=%s", worker_id)
    loop = asyncio.get_running_loop()
    timers_due = loop.time()
    while not stop.is_set():
        if loop.time() >= timers_due:
            timers_due = loop.time() + TIMER_SECONDS
            try:
                await run_timers(sessions)
            except Exception:
                logger.exception("audit job timers failed id=%s", worker_id)
        try:
            worked = await run_once(sessions, worker_id)
        except Exception:
            logger.exception("audit job worker loop error id=%s", worker_id)
            worked = False
        if not worked:
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=IDLE_POLL_SECONDS)
    logger.info("audit job worker stopped id=%s", worker_id)


async def main() -> None:
    from database import async_session, engine

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    # Load the approved release now, then keep it current: a release published later takes effect without a restart.
    await integration.refresh()
    logger.info(
        "Ontology release in use: %s%s",
        integration.release_id,
        "" if integration.has_release else f" (not loaded: {integration.last_error})",
    )
    refresher = asyncio.create_task(refresh_loop()) if refresh_loop_enabled() else None
    try:
        await serve(async_session, worker_name(), stop)
    finally:
        if refresher is not None:
            refresher.cancel()
            with suppress(asyncio.CancelledError):
                await refresher
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(main())
