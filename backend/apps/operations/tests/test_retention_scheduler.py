"""Scheduled retention follows the configured sales audit maximum-days policy."""

import asyncio
from datetime import UTC, datetime

from apps.operations import retention_scheduler
from apps.operations.models import RetentionPolicy, RetentionRun
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_retention_sweep_runs_daily_after_utc_window_and_is_idempotent(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(
                RetentionPolicy(
                    id="policy-1",
                    dataset="batch_runs",
                    retain_days=365,
                    archive_before_purge=True,
                    updated_by="it@example.test",
                )
            )
            await db.commit()

        lock_calls = []

        async def acquire_lock():
            lock_calls.append("acquire")
            return None, True

        async def release_lock(connection, acquired):
            lock_calls.append("release")

        applied = []

        async def execute(dataset, body, db, user):
            applied.append((dataset, body.confirm_purge, user["user"]))
            db.add(
                RetentionRun(
                    id=f"run-{len(applied)}",
                    dataset=dataset,
                    retain_days=365,
                    eligible_records=1,
                    archived_records=1,
                    purged_records=1,
                    status="Succeeded",
                    performed_by=user["user"],
                )
            )
            await db.commit()
            return {"purged_records": 1, "more_eligible": False}

        monkeypatch.setattr(retention_scheduler, "_try_lock", acquire_lock)
        monkeypatch.setattr(retention_scheduler, "_release_lock", release_lock)
        monkeypatch.setattr(retention_scheduler, "execute_retention", execute)

        before_window = await retention_scheduler.sweep_once(
            datetime(2026, 11, 29, 1, 59, tzinfo=UTC), sessions
        )
        assert before_window == {"status": "not_due", "datasets": {}}
        assert lock_calls == []

        current = datetime(2026, 11, 29, 2, 0, tzinfo=UTC)
        first = await retention_scheduler.sweep_once(current, sessions)
        second = await retention_scheduler.sweep_once(current, sessions)

        assert first == {
            "status": "completed",
            "run_date": "2026-11-29",
            "datasets": {
                "batch_runs": {
                    "status": "succeeded",
                    "batches": 1,
                    "purged_records": 1,
                }
            },
        }
        assert second["datasets"]["batch_runs"] == {"status": "already_ran"}
        assert applied == [
            (
                "batch_runs",
                True,
                "retention-scheduler:2026-11-29",
            )
        ]
        assert lock_calls == ["acquire", "release", "acquire", "release"]
        async with sessions() as db:
            rows = (await db.execute(select(RetentionRun))).scalars().all()
            assert len(rows) == 1
        await engine.dispose()

    asyncio.run(run())


def test_retention_scheduler_releases_lock_when_not_acquired(monkeypatch):
    async def run():
        released = []

        async def acquire_lock():
            return None, False

        async def release_lock(connection, acquired):
            released.append(acquired)

        monkeypatch.setattr(retention_scheduler, "_try_lock", acquire_lock)
        monkeypatch.setattr(retention_scheduler, "_release_lock", release_lock)
        result = await retention_scheduler.sweep_once(
            datetime(2026, 11, 29, 3, 0, tzinfo=UTC),
            session_factory=lambda: None,
        )
        assert result == {"status": "already_running", "datasets": {}}
        assert released == []

    asyncio.run(run())


def test_retention_scheduler_is_quiet_when_no_policies_exist(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        lock_calls = []

        async def acquire_lock():
            lock_calls.append("acquire")
            return None, True

        async def release_lock(connection, acquired):
            lock_calls.append("release")

        monkeypatch.setattr(retention_scheduler, "_try_lock", acquire_lock)
        monkeypatch.setattr(retention_scheduler, "_release_lock", release_lock)
        result = await retention_scheduler.sweep_once(
            datetime(2026, 11, 29, 3, 0, tzinfo=UTC), sessions
        )
        assert result == {"status": "no_policies", "run_date": "2026-11-29"}
        assert lock_calls == ["acquire", "release"]
        await engine.dispose()

    asyncio.run(run())
