"""Audit jobs serialize per Store Day and nothing else; set ZETSA_TEST_POSTGRES_URL to run."""

import asyncio
import os
import uuid
from collections import Counter
from types import SimpleNamespace

import pytest
from apps.ingest import auto_audit, reconciliation
from apps.jobs.store_day_jobs import run_audit
from models import Base, StoreDay
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")

DAY = "2026-10-01"


def test_audit_jobs_overlap_across_stores_but_never_within_one_store_day(monkeypatch):
    running: Counter = Counter()
    most_at_once: Counter = Counter()
    peak = {"all": 0}

    async def slow_reconcile(_db, business_date, *, store_ids, store_day_lock, policy):
        assert store_day_lock
        [store] = store_ids
        running[store] += 1
        most_at_once[store] = max(most_at_once[store], running[store])
        peak["all"] = max(peak["all"], sum(running.values()))
        await asyncio.sleep(0.4)
        running[store] -= 1

    async def global_lock(_db):
        raise AssertionError("the global reconciliation lock was taken")

    async def no_follow_ups(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(reconciliation, "reconcile", slow_reconcile)
    monkeypatch.setattr(reconciliation, "lock_reconciliation", global_lock)
    monkeypatch.setattr(auto_audit, "after_reconciliation", no_follow_ups)

    async def run():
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
            async with sessions() as db:
                db.add_all(
                    StoreDay(id=store, store_id=store, business_date=DAY, status="Closed")
                    for store in ("S1", "S2")
                )
                await db.commit()

            async def audit(store):
                job = SimpleNamespace(id=str(uuid.uuid4()), store_id=store, business_date=DAY)
                async with sessions() as db:
                    await run_audit(db, job)

            await asyncio.gather(audit("S1"), audit("S1"), audit("S2"))
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
    assert most_at_once == {"S1": 1, "S2": 1}
    assert peak["all"] == 2


def test_timers_on_several_workers_create_no_duplicate_jobs():
    from datetime import UTC, datetime

    from apps.jobs.models import AuditJob
    from apps.jobs.store_day_jobs import enqueue_due_work
    from apps.system.models import SystemOption
    from sqlalchemy import func, select

    now = datetime(2026, 10, 10, 12, tzinfo=UTC)

    async def run():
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
            async with sessions() as db:
                db.add(SystemOption(key="audit_pipeline", value="jobs", updated_at=now))
                # Stale totals (sweep), and an old open day whose end of date passed (cutoff).
                db.add_all(
                    StoreDay(
                        id=f"S{number:02d}",
                        store_id=f"S{number:02d}",
                        business_date="2026-10-01",
                        status="Open",
                        audit_version=1,
                        totals_stale=number % 2 == 0,
                    )
                    for number in range(20)
                )
                await db.commit()

            async def worker():
                async with sessions() as db:
                    return await enqueue_due_work(db, now=now)

            results = await asyncio.gather(*(worker() for _ in range(4)))
            async with sessions() as db:
                per_day = (
                    await db.execute(
                        select(AuditJob.store_id, func.count())
                        .group_by(AuditJob.store_id)
                        .order_by(AuditJob.store_id)
                    )
                ).all()
            return results, per_day
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    results, per_day = asyncio.run(run())
    assert [count for _, count in per_day] == [1] * 20
    assert sum(result["missed_settle"] for result in results) == 10
    assert sum(result["cutoff_settle"] for result in results) == 10
