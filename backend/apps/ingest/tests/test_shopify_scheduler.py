"""When a daily or weekly Shopify sync is due, how far back it pulls, and what a schedule may contain."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.ingest.routes import SourceSettingPatch
from apps.ingest.shopify import scheduler as sch
from models import (
    AuditEvent,
    AuditTotal,
    Base,
    CanonicalTransaction,
    Case,
    SourceRecord,
    SourceSetting,
    StoreDay,
)
from models import (
    Exception as DBException,
)
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

UTC = UTC
# Sunday 1 Nov 2026, noon UTC (a Sunday: weekday() == 6)
NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def row(**kw):
    return SimpleNamespace(
        **{
            "enabled": True,
            "sync_frequency": "daily",
            "sync_time": "02:00",
            "sync_weekday": 0,
            "sync_timezone": "UTC",
            "last_scheduled_run_at": NOW - timedelta(days=2),
            **kw,
        }
    )


def test_nothing_is_scheduled_when_off_or_incomplete():
    assert not sch.is_due(None, NOW) and sch.next_run(None, NOW) is None
    assert not sch.is_due(row(sync_frequency=None), NOW)
    assert not sch.is_due(row(enabled=False), NOW)
    assert not sch.is_due(row(sync_time=None), NOW)


def test_a_daily_run_is_due_once_the_time_has_passed_since_the_last_run():
    assert sch.is_due(row(last_scheduled_run_at=NOW - timedelta(days=2)), NOW)
    assert not sch.is_due(
        row(last_scheduled_run_at=datetime(2026, 11, 1, 2, 0, 1, tzinfo=UTC)), NOW
    )  # already ran today
    assert not sch.is_due(
        row(sync_time="13:00", last_scheduled_run_at=datetime(2026, 10, 31, 13, 0, 1, tzinfo=UTC)),
        NOW,
    )  # 13:00 is still ahead


def test_a_schedule_only_counts_from_when_it_was_saved():
    saved_at = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)  # saved after today's 02:00 passed
    assert not sch.is_due(row(last_scheduled_run_at=saved_at), NOW)
    assert not sch.is_due(
        row(last_scheduled_run_at=None), NOW
    )  # claimed (stamped) on the first tick instead


def test_a_weekly_run_waits_for_its_weekday():
    monday = row(
        sync_frequency="weekly",
        sync_weekday=0,
        last_scheduled_run_at=datetime(2026, 10, 26, 3, 0, tzinfo=UTC),
    )
    assert sch.is_due(monday, datetime(2026, 11, 2, 2, 5, tzinfo=UTC))  # Monday 02:05, after 02:00
    assert not sch.is_due(
        monday, datetime(2026, 11, 2, 1, 55, tzinfo=UTC)
    )  # Monday but before 02:00
    assert not sch.is_due(monday, datetime(2026, 11, 1, 12, 0, tzinfo=UTC))  # Sunday
    assert sch.next_run(monday, NOW) == datetime(2026, 11, 2, 2, 0, tzinfo=UTC)


def test_the_time_of_day_is_in_the_chosen_time_zone():
    london_winter = row(sync_timezone="Asia/Kathmandu", sync_time="08:00")  # UTC+5:45
    assert sch.next_run(london_winter, NOW) == datetime(2026, 11, 2, 2, 15, tzinfo=UTC)


def test_next_run_is_the_next_future_occurrence():
    assert sch.next_run(row(), NOW) == datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
    assert sch.next_run(row(sync_time="13:00"), NOW) == datetime(2026, 11, 1, 13, 0, tzinfo=UTC)


def test_the_window_covers_two_periods_within_a_day_to_a_week():
    assert sch.lookback(row()) == timedelta(days=2)
    assert sch.lookback(row(sync_frequency="weekly")) == timedelta(days=7)


def test_describe_reads_naturally():
    assert sch.describe(row()) == "Every day at 02:00 UTC"
    assert sch.describe(row(sync_frequency="weekly", sync_weekday=4)) == "Every Friday at 02:00 UTC"
    assert sch.describe(row(sync_frequency=None)) == "Off"


def test_scheduled_failure_status_redacts_exception_details():
    error = RuntimeError("request https://shop.example/?token=top-secret failed")
    assert sch.safe_failure_message(error) == "Shopify operation failed (RuntimeError)"
    assert "top-secret" not in sch.safe_failure_message(error)
    assert (
        sch.safe_failure_message(sch.SourceDisabledDuringSync())
        == "Shopify source disabled during sync"
    )


def test_a_schedule_must_be_well_formed():
    assert SourceSettingPatch(
        sync_frequency="weekly", sync_time="23:59", sync_weekday=6, sync_timezone="Europe/London"
    )
    for bad in (
        {"sync_time": "25:00"},
        {"sync_time": "9:00"},
        {"sync_weekday": 7},
        {"sync_timezone": "Mars/Base"},
        {"sync_frequency": "hourly"},
    ):
        with pytest.raises(ValidationError):
            SourceSettingPatch(**bad)


def test_run_outcome_does_not_overwrite_a_schedule_changed_while_sync_was_running():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            claimed_at = NOW - timedelta(minutes=5)
            async with sessions() as db:
                db.add(
                    SourceSetting(
                        source_system="Shopify",
                        sync_frequency="daily",
                        sync_time="02:00",
                        last_scheduled_run_at=NOW,
                        last_scheduled_status=None,
                    )
                )
                await db.commit()
                assert not await sch._record_outcome(db, claimed_at, "Succeeded", "old run")
                await db.rollback()
                row = (await db.execute(select(SourceSetting))).scalar_one()
                assert row.last_scheduled_run_at.replace(tzinfo=UTC) == NOW
                assert row.last_scheduled_status is None

                await db.execute(update(SourceSetting).values(last_scheduled_status="Running"))
                assert await sch._record_outcome(db, NOW, "Succeeded", "current run")
                await db.commit()
                await db.refresh(row)
                assert row.last_scheduled_status == "Succeeded"
                assert row.last_scheduled_message == "current run"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_failed_sync_audit_log_contains_only_safe_store_window_and_status(monkeypatch):
    async def run():
        from apps.agents import agent_settings, investigation_service

        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    SourceSetting(
                        source_system="Shopify",
                        sync_timezone="UTC",
                        store_day_cutoff_time="10:00",
                        store_day_cutoff_timezone="UTC",
                        last_scheduled_run_at=NOW,
                        last_scheduled_status="Running",
                    )
                )
                db.add(
                    StoreDay(
                        id="day",
                        store_id="S1",
                        business_date="2026-11-01",
                        status="Auditing",
                        audit_version=1,
                        totals_stale=False,
                    )
                )
                db.add(
                    AuditTotal(
                        id="total",
                        store_day_id="day",
                        audit_version=1,
                        total_name="Sales",
                        level="Store",
                        calculated_amount=Decimal("0"),
                        declared_amount=Decimal("0"),
                        variance_amount=Decimal("0"),
                        currency="USD",
                    )
                )
                db.add(
                    SourceRecord(
                        id="shopify-source",
                        source_system="Shopify",
                        source_version="1",
                        source_record_id="prior-order",
                        delivery_id="prior-delivery",
                        payload=b'{"order_id":"prior-order"}',
                        payload_hash="prior-hash",
                        received_at=NOW,
                        source_event_time=NOW,
                        status="Processed",
                    )
                )
                db.add(
                    CanonicalTransaction(
                        id="shopify-order",
                        source_record_id="shopify-source",
                        business_date="2026-11-01",
                        transaction_date=NOW.date(),
                        event_timestamp=NOW,
                        processing_timestamp=NOW,
                        settlement_date=NOW.date(),
                        transaction_type="Order",
                        source_lineage="shopify-map-v1",
                        signed_amount=Decimal("0"),
                        store_id="S1",
                        currency="USD",
                        channel_id="ecommerce",
                    )
                )
                await db.commit()

            async def claim(_session_factory, _now):
                return NOW - timedelta(days=1), NOW

            async def fetch(*_args, **_kwargs):
                raise TimeoutError("private request URL")

            investigation_calls = []

            async def settings(_db):
                return {"auto_investigate": True}

            async def investigate(_db, business_date, store_ids=None):
                investigation_calls.append((business_date, store_ids))
                return 1

            monkeypatch.setattr(sch, "_claim", claim)
            monkeypatch.setattr(sch.shopify_adapter, "fetch_shopify_feed", fetch)
            monkeypatch.setattr(agent_settings, "load", settings)
            monkeypatch.setattr(investigation_service, "auto_investigate", investigate)
            monkeypatch.setenv("SHOPIFY_STORE_ID", "S1")
            assert await sch.run_if_due(sessions, NOW) == "Failed"

            async with sessions() as db:
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "SHOPIFY_SCHEDULED_SYNC_FAILED"
                        )
                    )
                ).scalar_one()
                expected_scope = {
                    "source_system": "Shopify",
                    "store_id": "S1",
                    "window_start": (NOW - timedelta(days=1)).isoformat(),
                    "window_end": NOW.isoformat(),
                    "status": "Failed",
                }
                assert all(event.after_state.get(key) == value for key, value in expected_scope.items())
                assert "Shopify request timed out" in event.action_description
                assert "private request URL" not in event.action_description
                case = (await db.execute(select(Case))).scalar_one()
                error = (await db.execute(select(DBException))).scalar_one()
                assert (case.store_id, case.business_date, case.case_type) == (
                    "S1",
                    "2026-11-01",
                    "Connector Failure",
                )
                assert (case.amount_needs_review, case.investigation_status) == (False, "Pending")
                assert (
                    error.exception_type,
                    error.source_system,
                    error.close_impact,
                    error.detection_rule_id,
                ) == ("CONNECTOR_TIMEOUT", "Shopify", "No", "SHOPIFY-SCHEDULED-SYNC")
                from apps.store_days.closures import close_blocker
                from apps.store_days.readiness import readiness

                day = await db.get(StoreDay, "day")
                assert await close_blocker(db, day) is None
                day_readiness = (await readiness(db, [day]))[day.id]
                assert day_readiness["operational_close_ready"] is True, day_readiness
                assert day_readiness["audit"]["open_cases"] == 0

            async with sessions() as db:
                setting = await db.get(SourceSetting, "Shopify")
                setting.last_scheduled_run_at = NOW + timedelta(hours=3)
                setting.last_scheduled_status = "Running"
                await db.commit()
            assert await sch.run_if_due(sessions, NOW + timedelta(hours=3)) == "Failed"
            async with sessions() as db:
                assert len((await db.execute(select(Case))).scalars().all()) == 1
                assert len((await db.execute(select(DBException))).scalars().all()) == 1
            assert investigation_calls == [
                ("2026-11-01", {"S1"}),
                ("2026-11-01", {"S1"}),
            ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_connector_business_date_uses_the_online_cutoff():
    setting = SimpleNamespace(
        store_day_cutoff_time="02:00",
        store_day_cutoff_timezone="Asia/Kathmandu",
        sync_timezone="UTC",
    )
    assert sch.connector_business_date(
        datetime(2026, 11, 1, 19, 0, tzinfo=UTC), setting
    ) == "2026-11-01"
    assert sch.connector_business_date(
        datetime(2026, 11, 1, 19, 59, tzinfo=UTC), setting
    ) == "2026-11-01"
    assert sch.connector_business_date(
        datetime(2026, 11, 1, 20, 15, tzinfo=UTC), setting
    ) == "2026-11-02"


def test_post_import_reconciliation_failure_does_not_create_a_connector_failure(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    SourceSetting(
                        source_system="Shopify",
                        last_scheduled_run_at=NOW,
                        last_scheduled_status="Running",
                    )
                )
                await db.commit()

            async def claim(_session_factory, _now):
                return NOW - timedelta(days=1), NOW

            async def fetch(*_args, **_kwargs):
                return {"Shopify": [{"source_record_id": "order-1"}]}

            async def ingest_records(*_args, **_kwargs):
                return {"received": 1, "canonical_created": 1, "quarantined": 0}

            async def lock_enabled(_db):
                return None

            async def fail_audit(*_args, **_kwargs):
                raise RuntimeError("downstream reconciliation failed")

            monkeypatch.setattr(sch, "_claim", claim)
            monkeypatch.setattr(sch.shopify_adapter, "fetch_shopify_feed", fetch)
            monkeypatch.setattr(sch, "_lock_enabled_source", lock_enabled)
            monkeypatch.setattr(sch.store_day_deliveries.ingest, "ingest", ingest_records)
            monkeypatch.setattr(sch.auto_audit, "reconcile_after_import", fail_audit)
            monkeypatch.setenv("SHOPIFY_STORE_ID", "S1")
            monkeypatch.setenv("NIMBUS_AUTO_INVESTIGATE", "0")

            assert await sch.run_if_due(sessions, NOW) == "Succeeded"
            async with sessions() as db:
                setting = await db.get(SourceSetting, "Shopify")
                assert setting.last_scheduled_status == "Succeeded"
                assert await db.scalar(select(DBException.id)) is None
                events = (await db.execute(select(AuditEvent))).scalars().all()
                assert [event.event_type for event in events] == ["SHOPIFY_SCHEDULED_SYNC"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_final_source_check_stops_ingest_after_source_is_disabled():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(SourceSetting(source_system="Shopify", enabled=False))
                await db.commit()
                with pytest.raises(sch.SourceDisabledDuringSync, match="switched off"):
                    await sch._lock_enabled_source(db)
        finally:
            await engine.dispose()

    asyncio.run(run())
