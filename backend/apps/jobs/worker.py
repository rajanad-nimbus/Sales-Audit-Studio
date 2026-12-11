"""Audit job worker: `python -m apps.jobs.worker`. Runs one job at a time until stopped."""

import asyncio
import logging
import os
import signal
import socket
from contextlib import suppress

from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.jobs.handlers import HANDLERS, unknown_kind
from apps.jobs.models import AuditJob
from apps.jobs.queue import LEASE_RENEWAL_SECONDS, Handler, claim, renew_lease, run_job
from apps.jobs.store_day_jobs import enqueue_due_work
from apps.system.options import audit_pipeline

logger = logging.getLogger("apps.jobs.worker")

IDLE_POLL_SECONDS = float(os.getenv("NIMBUS_WORKER_POLL_SECONDS", "2"))
# How often each worker runs the cutoff timer and the safety-net sweep.
TIMER_SECONDS = float(os.getenv("NIMBUS_SWEEP_SECONDS", "300"))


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
    try:
        await serve(async_session, worker_name(), stop)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(main())
