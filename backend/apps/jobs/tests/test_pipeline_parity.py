"""The jobs pipeline reaches the same findings as the current one (cutover proof).

Intended differences are listed in docs/wayfinder/audit-scale/cutover-proof.md before this ran:
older closed days are audited only by jobs, and run grouping and timing are not compared.
"""

import asyncio
from datetime import UTC, datetime, timedelta

from apps.agents.models import AgentSetting
from apps.ingest import reconciliation
from apps.ingest import service as ingest
from apps.ingest.models import SourceSetting
from apps.jobs.handlers import HANDLERS
from apps.jobs.models import AuditJob
from apps.jobs.queue import claim, run_job
from apps.jobs.store_day_jobs import enqueue_settle_jobs
from apps.jobs.worker import run_once
from apps.store_days import automation
from apps.store_days.tests.test_store_day_agent import shopify_feed
from apps.system.models import SystemOption
from models import Base, Case, StoreDay
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

TODAY = datetime.now(UTC).date()
DAYS = [(TODAY - timedelta(days=4)).isoformat(), (TODAY - timedelta(days=3)).isoformat()]
# (store, reported orders, day): CLEAN agrees with Shopify, SHORT reports more orders than arrived.
FEEDS = [("CLEAN", 1, 0), ("SHORT", 2, 0), ("SHORT", 3, 1), ("CLEAN2", 1, 1)]


async def seed(sessions, pipeline: str) -> None:
    async with sessions() as db:
        # The AI investigation is not part of the comparison: findings are the deterministic ones.
        db.add(AgentSetting(key="auto_investigate", value={"v": False}, updated_by="test"))
        db.add_all(
            [
                SystemOption(key="audit_pipeline", value=pipeline, updated_at=datetime.now(UTC)),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="00:00",
                    sync_timezone="UTC",
                ),
            ]
        )
        for n, (store, reported, day) in enumerate(FEEDS):
            feed = shopify_feed(store, reported_orders=reported, date=DAYS[day])
            await ingest.ingest(db, "Shopify", f"d{n}", feed["Shopify"])
        await db.commit()


async def run_current(sessions) -> None:
    async with sessions() as db:
        for day in DAYS:
            result = await automation.run_store_day_agent(db, day)
            await db.commit()
            closed = {
                row.store_id
                for row in (
                    await db.execute(
                        select(StoreDay).where(
                            StoreDay.business_date == day, StoreDay.status == "Closed"
                        )
                    )
                ).scalars()
            }
            if closed:
                await reconciliation.reconcile(db, day, store_ids=closed)
                await db.commit()
            assert result is not None


async def run_jobs(sessions) -> None:
    async with sessions() as db:
        await enqueue_settle_jobs(db, {(store, DAYS[day]) for store, _, day in FEEDS})
        await db.commit()
    for _ in range(50):
        async with sessions() as db:
            jobs = await claim(db, "w1", limit=1)
        if not jobs:
            break
        await run_job(sessions, jobs[0], HANDLERS[jobs[0].kind], "w1")
    async with sessions() as db:
        left = (await db.execute(select(AuditJob).where(AuditJob.status != "Done"))).scalars().all()
        assert not left, [(j.kind, j.store_id, j.status) for j in left]


async def findings(sessions) -> dict:
    async with sessions() as db:
        days = {
            (d.store_id, d.business_date): d.status
            for d in (await db.execute(select(StoreDay))).scalars()
        }
        cases = (await db.execute(select(Case))).scalars().all()
        exceptions = (await db.execute(select(DBException))).scalars().all()
        by_case = {c.id: (c.store_id, c.business_date) for c in cases}
        return {
            "days": days,
            "cases": sorted((c.store_id, c.business_date, c.case_type, c.status) for c in cases),
            "exceptions": sorted(
                (
                    *by_case.get(e.case_id, ("-", "-")),
                    e.exception_type,
                    e.status,
                    str(e.exception_amount),
                )
                for e in exceptions
            ),
        }


def outcome(pipeline: str) -> dict:
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            await seed(sessions, pipeline)
            await (run_current if pipeline == "current" else run_jobs)(sessions)
            return await findings(sessions)
        finally:
            await engine.dispose()

    return asyncio.run(asyncio.wait_for(run(), 60))


def test_both_pipelines_reach_the_same_findings_per_store_day():
    current, jobs = outcome("current"), outcome("jobs")

    assert current["days"], "the scenario produced no store days"
    assert current["cases"], "the scenario produced no findings to compare"
    assert jobs == current


def test_web_sweep_audits_nothing_in_jobs_mode_and_workers_claim_nothing_in_current():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            await seed(sessions, "jobs")
            await automation.sweep_once(sessions)
            async with sessions() as db:
                assert (await db.execute(select(StoreDay))).scalars().all() == []
            await seed_pending_job(sessions)
            async with sessions() as db:
                await db.merge(
                    SystemOption(
                        key="audit_pipeline", value="current", updated_at=datetime.now(UTC)
                    )
                )
                await db.commit()
            assert not await run_once(sessions, "w1")
            # Rollback leaves the pending job alone; flipping back to jobs picks it up.
            async with sessions() as db:
                await db.merge(
                    SystemOption(key="audit_pipeline", value="jobs", updated_at=datetime.now(UTC))
                )
                await db.commit()
            assert await run_once(sessions, "w1")
        finally:
            await engine.dispose()

    asyncio.run(run())


async def seed_pending_job(sessions) -> None:
    async with sessions() as db:
        await enqueue_settle_jobs(db, {("CLEAN", DAYS[0])})
        await db.commit()


def test_the_shipped_default_is_jobs(monkeypatch):
    import importlib

    from apps.system import options

    monkeypatch.undo()  # drop the suite-wide pin to "current"
    assert importlib.import_module("apps.system.options").DEFAULT_AUDIT_PIPELINE == "jobs"
    assert options.AUDIT_PIPELINES == ("current", "jobs")
