"""Audit job queue on Postgres; set ZETSA_TEST_POSTGRES_URL to run."""

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from apps.jobs import queue
from apps.jobs.models import DONE, FAILED, ORDINARY, PENDING, PERSON_WAITING, RUNNING, AuditJob
from apps.jobs.worker import run_once
from apps.system.models import SystemOption
from models import Base
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")

T0 = datetime(2026, 10, 2, 6, 0, tzinfo=UTC)


@asynccontextmanager
async def database(*, pipeline: str | None = "jobs"):
    schema = "zetsa_test_" + uuid.uuid4().hex
    admin = create_async_engine(POSTGRES_URL)
    engine = None
    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(
            POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}}
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        if pipeline is not None:
            async with sessions() as db:
                db.add(SystemOption(key="audit_pipeline", value=pipeline, updated_at=T0))
                await db.commit()
        yield sessions
    finally:
        if engine is not None:
            await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


async def enqueue(sessions, store_id="S1", *, priority=ORDINARY, now=T0, kind="demo"):
    async with sessions() as db:
        await queue.enqueue(db, kind, store_id, "2026-10-01", priority=priority, now=now)
        await db.commit()


async def jobs(sessions) -> list[AuditJob]:
    async with sessions() as db:
        return list(
            (await db.execute(select(AuditJob).order_by(AuditJob.enqueued_at, AuditJob.id)))
            .scalars()
            .all()
        )


async def claim(sessions, worker_id="w1", *, now=T0, limit=1) -> list[AuditJob]:
    async with sessions() as db:
        return await queue.claim(db, worker_id, limit=limit, now=now)


async def no_op(_db, _job):
    return None


def deadlock() -> DBAPIError:
    class Deadlock(Exception):
        sqlstate = "40P01"

    return DBAPIError("SELECT 1", {}, Deadlock())


def test_two_workers_never_claim_the_same_job():
    async def run():
        async with database() as sessions:
            for index in range(30):
                await enqueue(sessions, f"S{index:02d}", now=T0 + timedelta(seconds=index))

            async def drain(worker_id):
                taken = []
                while batch := await claim(
                    sessions, worker_id, limit=3, now=T0 + timedelta(hours=1)
                ):
                    taken.extend(job.id for job in batch)
                return taken

            first, second = await asyncio.gather(drain("w1"), drain("w2"))
            return first, second

    first, second = asyncio.run(run())
    assert not set(first) & set(second)
    assert len(first) + len(second) == 30


def test_an_expired_lease_is_reclaimed_with_its_attempts_raised():
    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            [job] = await claim(sessions, "w1")
            still_leased = await claim(sessions, "w2", now=T0 + timedelta(minutes=9))
            [reclaimed] = await claim(sessions, "w2", now=T0 + timedelta(minutes=11))
            # The first worker comes back too late: its work is rolled back, not recorded.
            outcome = await queue.run_job(sessions, job, no_op, "w1")
            return still_leased, reclaimed, outcome

    still_leased, reclaimed, outcome = asyncio.run(run())
    assert still_leased == []
    assert (reclaimed.claimed_by, reclaimed.attempts, reclaimed.status) == ("w2", 1, RUNNING)
    assert outcome == "LeaseLost"


def test_a_renewed_lease_is_not_reclaimed():
    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            [job] = await claim(sessions, "w1")
            async with sessions() as db:
                renewed = await queue.renew_lease(db, job.id, "w1", now=T0 + timedelta(minutes=8))
            return renewed, await claim(sessions, "w2", now=T0 + timedelta(minutes=11))

    assert asyncio.run(run()) == (True, [])


def test_enqueueing_a_waiting_job_again_does_nothing():
    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            await enqueue(sessions, now=T0 + timedelta(minutes=1))
            return [(job.status, job.enqueued_at) for job in await jobs(sessions)]

    assert asyncio.run(run()) == [(PENDING, T0)]


def test_enqueueing_a_running_job_runs_it_exactly_once_more():
    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            [job] = await claim(sessions)
            await enqueue(sessions)
            await enqueue(sessions)
            await queue.run_job(sessions, job, no_op, "w1", clock=lambda: T0)
            after_first = sorted(job.status for job in await jobs(sessions))
            [rerun] = await claim(sessions)
            await queue.run_job(sessions, rerun, no_op, "w1", clock=lambda: T0)
            return after_first, sorted(job.status for job in await jobs(sessions))

    after_first, after_rerun = asyncio.run(run())
    assert after_first == [DONE, PENDING]
    assert after_rerun == [DONE, DONE]


def test_transient_errors_back_off_on_schedule_then_fail():
    async def failing(_db, _job):
        raise deadlock()

    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            now, waits = T0, []
            while True:
                [job] = await claim(sessions, now=now)
                await queue.run_job(sessions, job, failing, "w1", clock=lambda at=now: at)
                [job] = await jobs(sessions)
                if job.status == FAILED:
                    return waits, job
                waits.append(job.available_at - now)
                assert await claim(sessions, now=job.available_at - timedelta(seconds=1)) == []
                now = job.available_at

    waits, job = asyncio.run(run())
    assert waits == [timedelta(minutes=minutes) for minutes in (1, 2, 4, 8, 16)]
    assert (job.attempts, job.last_error) == (6, "Audit job failed (DBAPIError)")


def test_a_permanent_error_fails_the_job_at_once():
    async def broken(_db, _job):
        raise ValueError("missing reference data for S1")

    async def run():
        async with database() as sessions:
            await enqueue(sessions)
            [job] = await claim(sessions)
            outcome = await queue.run_job(sessions, job, broken, "w1")
            return outcome, await jobs(sessions)

    outcome, [job] = asyncio.run(run())
    assert outcome == FAILED
    # The scrubbed error never carries the exception's text, which may hold source data.
    assert (job.status, job.attempts, job.last_error) == (
        FAILED,
        1,
        "Audit job failed (ValueError)",
    )


def test_a_job_a_person_waits_on_is_claimed_before_older_jobs():
    async def run():
        async with database() as sessions:
            await enqueue(sessions, "OLD")
            await enqueue(sessions, "WAITING", priority=PERSON_WAITING, now=T0 + timedelta(hours=1))
            [job] = await claim(sessions, now=T0 + timedelta(hours=2))
            return job.store_id

    assert asyncio.run(run()) == "WAITING"


def test_workers_claim_nothing_while_the_pipeline_is_current():
    async def run(pipeline):
        async with database(pipeline=pipeline) as sessions:
            await enqueue(sessions)
            worked = await run_once(sessions, "w1", handlers={"demo": no_op})
            return worked, [job.status for job in await jobs(sessions)]

    assert asyncio.run(run(None)) == (False, [PENDING])
    assert asyncio.run(run("current")) == (False, [PENDING])
    assert asyncio.run(run("jobs")) == (True, [DONE])


def test_four_workers_share_a_queue_of_demo_jobs():
    async def run():
        async with database() as sessions:
            for index in range(40):
                await enqueue(sessions, f"S{index:02d}", now=T0 + timedelta(seconds=index))

            async def worker(worker_id):
                while await run_once(sessions, worker_id):
                    await asyncio.sleep(0)

            await asyncio.gather(*(worker(f"w{number}") for number in range(4)))
            return await jobs(sessions)

    finished = asyncio.run(run())
    assert {job.status for job in finished} == {DONE}
    assert len({job.claimed_by for job in finished}) > 1
