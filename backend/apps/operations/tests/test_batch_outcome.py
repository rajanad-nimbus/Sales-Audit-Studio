"""In jobs mode the batch's status follows the jobs it enqueued."""

import asyncio
from datetime import UTC, datetime

from apps.jobs.models import DONE, FAILED, PENDING, AuditJob
from apps.jobs.store_day_jobs import AUDIT, SETTLE
from apps.operations import batch
from apps.system.models import SystemOption
from models import Base, BatchRun
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def sale(record_id: str, store: str) -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "amount": "1.00",
        "store_id": store,
    }


def scenario(go, *, jobs_mode: bool = True):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                if jobs_mode:
                    db.add(
                        SystemOption(
                            key="audit_pipeline", value="jobs", updated_at=datetime.now(UTC)
                        )
                    )
                    await db.commit()
                return await go(db)
        finally:
            await engine.dispose()

    return asyncio.run(run())


async def run_batch(db, feeds=None):
    feeds = feeds or {"POS": [sale("a", "S1"), sale("b", "S2")]}
    return await batch.run_daily_batch(db, DAY, feeds=feeds)


async def jobs(db) -> list[AuditJob]:
    rows = await db.execute(
        select(AuditJob)
        .order_by(AuditJob.kind, AuditJob.store_id)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def finalize(db) -> list[str]:
    outcomes = await batch.finalize_batches(db)
    await db.commit()
    return outcomes


async def status_of(db, run_id: str) -> str:
    return await db.scalar(
        select(BatchRun.status)
        .where(BatchRun.id == run_id)
        .execution_options(populate_existing=True)
    )


def test_the_batch_enqueues_a_settle_job_per_store_day_and_waits_for_them():
    async def go(db):
        run = await run_batch(db)
        return (
            run.status,
            [(j.kind, j.store_id, j.status) for j in await jobs(db)],
            await finalize(db),
        )

    status, queued, outcomes = scenario(go)

    assert status == "Running"
    assert queued == [(SETTLE, "S1", PENDING), (SETTLE, "S2", PENDING)]
    assert outcomes == []


def test_the_batch_succeeds_only_after_the_last_job_finishes():
    async def go(db):
        run = await run_batch(db)
        first, second = await jobs(db)
        first.status = DONE
        await db.commit()
        waiting = (await finalize(db), await status_of(db, run.id))
        second.status = DONE
        await db.commit()
        return waiting, (await finalize(db), await status_of(db, run.id))

    waiting, done = scenario(go)

    assert waiting == ([], "Running")
    assert done == (["Succeeded"], "Succeeded")


def test_a_failed_audit_job_ends_the_batch_partial_and_the_others_still_ran():
    async def go(db):
        run = await run_batch(db)
        s1, s2 = await jobs(db)
        s1.status = DONE
        s2.status = DONE
        db.add(
            AuditJob(
                id="a1",
                kind=AUDIT,
                store_id="S1",
                business_date=DAY,
                status=FAILED,
                finished_at=datetime.now(UTC),
            )
        )
        db.add(AuditJob(id="a2", kind=AUDIT, store_id="S2", business_date=DAY, status=DONE))
        await db.commit()
        return await finalize(db), await status_of(db, run.id)

    assert scenario(go) == (["Partial"], "Partial")


def test_a_batch_whose_ingest_fails_ends_failed(monkeypatch):
    async def broken(*_args, **_kwargs):
        raise RuntimeError("ingest down")

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", broken)

    async def go(db):
        run = await run_batch(db)
        return run.status, await jobs(db)

    status, queued = scenario(go)
    assert (status, queued) == ("Failed", [])
