import asyncio
from datetime import timedelta

import httpx
import pytest
from apps.ingest.contracts import json_payload_size
from apps.operations import batch, batch_routes
from apps.operations.batch_routes import RunRequest
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base, BatchRun, utcnow
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_batch_feed_size_validation_counts_utf8_and_enforces_limit(monkeypatch):
    feeds = {"POS": [{"source_record_id": "sale", "note": "é"}]}
    size = json_payload_size(feeds, 10_000)
    monkeypatch.setattr(batch_routes, "MAX_BATCH_BYTES", size)

    assert RunRequest(feeds=feeds).feeds == feeds

    monkeypatch.setattr(batch_routes, "MAX_BATCH_BYTES", size - 1)
    with pytest.raises(ValidationError, match="Batch payload exceeds"):
        RunRequest(feeds=feeds)


def test_batch_retry_route_uses_the_failed_runs_business_date(monkeypatch):
    from types import SimpleNamespace

    captured = {}

    async def retry(_db, business_date, feeds=None, trigger="manual", rerun=False, request=None):
        captured.update(
            business_date=business_date,
            feeds=feeds,
            trigger=trigger,
            rerun=rerun,
        )
        return SimpleNamespace(
            id="retry-run",
            business_date=business_date,
            status="Succeeded",
            trigger=trigger,
            started_at=utcnow(),
            heartbeat_at=utcnow(),
            finished_at=utcnow(),
            transactions_loaded=14,
            matched_pairs=3,
            cases_created=2,
            store_day_open_status=None,
            store_days_opened=0,
            store_days_already_open=0,
            store_day_open_error=None,
            source_counts={"POS": {"received": 14}},
            error=None,
        )

    monkeypatch.setattr(batch_routes, "run_daily_batch", retry)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(batch_routes.router)

            async def identity():
                return {"user": "it@example.test", "role": "it"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post("/api/batch/run", json={"business_date": "2026-10-01"})
            assert response.status_code == 200
            assert response.json()["id"] == "retry-run"
            assert response.json()["business_date"] == "2026-10-01"
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert captured == {
        "business_date": "2026-10-01",
        "feeds": None,
        "trigger": "api",
        "rerun": False,
    }


def test_successful_batch_remains_successful_if_investigation_fails(monkeypatch, caplog):
    from apps.store_days import automation

    phases = []

    async def reconcile(_db, _date, *, store_ids=None):
        phases.append("reconciliation")
        return {"matched_pairs": 0, "cases_created": 0}

    async def closed_scope(_db, _date, store_ids=None):
        return {"S1"}

    async def close_store_day(_db, _date, _run_id):
        phases.append("store-day-close")

    async def settings(_db):
        return {"auto_investigate": True}

    async def investigate(_db, _date):
        raise RuntimeError("investigation unavailable")

    monkeypatch.setattr(batch.reconciliation, "reconcile", reconcile)
    monkeypatch.setattr(automation, "closed_store_ids_for_date", closed_scope)
    monkeypatch.setattr(batch, "run_store_day_agent_safely", close_store_day)
    monkeypatch.setattr(batch.agent_settings, "load", settings)
    monkeypatch.setattr(batch.investigation_service, "auto_investigate", investigate)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={})
                assert result.status == "Succeeded"
                assert result.error is None
                events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
                assert events == ["BATCH_COMPLETED", "BATCH_RECONCILED"]
                stored = (await db.execute(select(BatchRun))).scalar_one()
                assert stored.status == "Succeeded"
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert phases == ["store-day-close", "reconciliation"]
    assert "Automatic investigation failed after batch" in caplog.text


def test_batch_defers_reconciliation_until_a_store_day_is_closed(monkeypatch):
    async def no_close(_db, _date, _run_id):
        return None

    async def settings(_db):
        return {"auto_investigate": False}

    async def unexpected_reconcile(*_args, **_kwargs):
        raise AssertionError("reconciliation must wait for operational close")

    monkeypatch.setattr(batch, "run_store_day_agent_safely", no_close)
    monkeypatch.setattr(batch.agent_settings, "load", settings)
    monkeypatch.setattr(batch.reconciliation, "reconcile", unexpected_reconcile)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={})
                assert result.status == "Succeeded"
                event_rows = (await db.execute(select(AuditEvent))).scalars().all()
                assert [row.event_type for row in event_rows] == [
                    "BATCH_COMPLETED",
                    "BATCH_RECONCILIATION_DEFERRED",
                ]
                assert event_rows[-1].after_state["reason"] == "store_day_not_closed"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_failed_batch_is_recorded_after_rollback(monkeypatch):
    async def ingest(_db, _source, _delivery, _records):
        raise RuntimeError("source unavailable")

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", ingest)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={"POS": []})
                assert result.status == "Failed"
                assert result.error == "Batch failed (RuntimeError)"
                events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
                assert events == ["BATCH_FAILED"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_cancelled_batch_is_recorded_failed_before_cancellation_propagates(monkeypatch):
    started = asyncio.Event()

    async def wait_for_shutdown(_db, _source, _delivery, _records):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", wait_for_shutdown)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                task = asyncio.create_task(
                    batch.run_daily_batch(db, "2026-10-01", feeds={"POS": []})
                )
                await started.wait()
                task.cancel()

                with pytest.raises(asyncio.CancelledError):
                    await task

                stored = (await db.execute(select(BatchRun))).scalar_one()
                assert stored.status == "Failed"
                assert stored.error == "Batch failed (CancelledError)"
                events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
                assert events == ["BATCH_FAILED"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_failure_preserves_counts_for_feeds_already_committed(monkeypatch):
    async def ingest(_db, source, _delivery, _records):
        if source == "Processor":
            raise RuntimeError("processor unavailable")
        return {"received": 3, "canonical_created": 2, "quarantined": 1}

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", ingest)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(
                    db, "2026-10-01", feeds={"POS": [], "Processor": []}
                )
                assert result.status == "Failed"
                assert result.error == "Batch failed (RuntimeError)"
                assert result.source_counts == {
                    "POS": {"received": 3, "canonical_created": 2, "quarantined": 1}
                }
                assert result.transactions_loaded == 2
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_batch_failure_does_not_persist_sensitive_exception_text(monkeypatch):
    secret = "https://feed.example/?token=top-secret"

    async def ingest(_db, _source, _delivery, _records):
        raise RuntimeError(f"failed to fetch {secret}")

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", ingest)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={"POS": []})
                assert result.error == "Batch failed (RuntimeError)"
                event = (await db.execute(select(AuditEvent))).scalar_one()
                assert secret not in event.action_description
                assert result.error == event.action_description.removeprefix(
                    "Daily batch 2026-10-01 failed: "
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_recovered_batch_worker_cannot_checkpoint_or_report_success(monkeypatch):
    async def ingest(db, _source, _delivery, _records):
        run_id = (
            await db.execute(select(BatchRun.id).where(BatchRun.status == "Running"))
        ).scalar_one()
        await db.execute(
            update(BatchRun)
            .where(BatchRun.id == run_id)
            .values(status="Failed", error="recovered by replacement worker")
        )
        await db.commit()
        return {"received": 1, "canonical_created": 1}

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", ingest)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={"POS": [{}]})
                assert result.status == "Failed"
                assert result.error == "recovered by replacement worker"
                events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
                assert "BATCH_COMPLETED" not in events
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_recovered_batch_worker_cannot_commit_reconciliation(monkeypatch):
    async def reconcile(db, _business_date):
        run_id = (
            await db.execute(select(BatchRun.id).where(BatchRun.status == "Running"))
        ).scalar_one()
        await db.execute(
            update(BatchRun)
            .where(BatchRun.id == run_id)
            .values(status="Failed", error="recovered during reconciliation")
        )
        await db.commit()
        return {"matched_pairs": 1, "cases_created": 2}

    monkeypatch.setattr(batch.reconciliation, "reconcile", reconcile)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={})
                assert result.status == "Succeeded"
                assert result.error is None
                assert result.matched_pairs == 0
                assert result.cases_created == 0
                events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
                assert "BATCH_COMPLETED" in events
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_active_heartbeat_prevents_recovery_of_long_running_batch():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                now = utcnow()
                db.add(
                    BatchRun(
                        id="active-run",
                        business_date="2026-10-01",
                        status="Running",
                        started_at=now - timedelta(days=3),
                        heartbeat_at=now - timedelta(minutes=1),
                    )
                )
                await db.commit()
                try:
                    await batch.run_daily_batch(db, "2026-10-01", feeds={})
                except Exception as exc:
                    assert getattr(exc, "status_code", None) == 409
                else:
                    raise AssertionError("active batch should keep its claim")
                stored = (await db.execute(select(BatchRun))).scalar_one()
                assert stored.status == "Running"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_stale_heartbeat_is_recovered_before_retry():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session = async_sessionmaker(engine, expire_on_commit=False)
            async with session() as db:
                now = utcnow()
                db.add(
                    BatchRun(
                        id="stale-run",
                        business_date="2026-10-01",
                        status="Running",
                        started_at=now - timedelta(days=3),
                        heartbeat_at=now - timedelta(days=2),
                    )
                )
                await db.commit()
                result = await batch.run_daily_batch(db, "2026-10-01", feeds={})
                assert result.status == "Succeeded"
                old_run = (
                    await db.execute(select(BatchRun).where(BatchRun.id == "stale-run"))
                ).scalar_one()
                assert old_run.status == "Failed"
                assert "Recovered stale Running batch" in old_run.error
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_latest_successful_batch_lookup_uses_composite_index():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
                plan = await connection.exec_driver_sql(
                    "EXPLAIN QUERY PLAN SELECT id FROM batch_runs "
                    "WHERE status = 'Succeeded' ORDER BY finished_at DESC LIMIT 1"
                )
                details = " ".join(row[3] for row in plan.fetchall())
                assert "ix_batch_runs_status_finished_at" in details
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_a_batch_writes_one_delivery_per_store_day_and_checkpoints_after_each(monkeypatch):
    delivered = []
    checkpoints = []

    async def ingest(_db, source, delivery, records):
        delivered.append((source, delivery, len(records)))
        return {"received": len(records), "canonical_created": len(records)}

    original_checkpoint = batch.checkpoint_batch_progress

    async def checkpoint(db, run_id, business_date, counts):
        checkpoints.append({source: dict(count) for source, count in counts.items()})
        await original_checkpoint(db, run_id, business_date, counts)

    monkeypatch.setattr(batch.store_day_deliveries.ingest, "ingest", ingest)
    monkeypatch.setattr(batch, "checkpoint_batch_progress", checkpoint)

    def sale(record_id, store):
        return {
            "source_record_id": record_id,
            "record_type": "Sale",
            "event_time": "2026-10-01T10:00:00Z",
            "amount": "1.00",
            "store_id": store,
        }

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                return await batch.run_daily_batch(
                    db,
                    "2026-10-01",
                    feeds={"POS": [sale("a", "S1"), sale("b", "S2"), sale("c", "S1")]},
                )
        finally:
            await engine.dispose()

    result = asyncio.run(run())

    prefix = f"BATCH-2026-10-01-{result.id[:6]}-POS"
    assert delivered == [
        ("POS", f"{prefix}-S1-2026-10-01", 2),
        ("POS", f"{prefix}-S2-2026-10-01", 1),
    ]
    assert [count["POS"]["received"] for count in checkpoints] == [2, 3]
    assert result.transactions_loaded == 3


def test_a_batch_over_50k_records_is_accepted_when_each_delivery_is_under_it(monkeypatch):
    feeds = {
        "POS": [{"source_record_id": str(n), "store_id": f"S{n % 2}"} for n in range(50_001)]
    }

    assert len(RunRequest(feeds=feeds).feeds["POS"]) == 50_001
    monkeypatch.setattr(batch_routes, "MAX_BATCH_RECORDS", 50_000)
    with pytest.raises(ValidationError, match="50,000-record batch limit"):
        RunRequest(feeds=feeds)
