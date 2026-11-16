"""The Reconciliation Agent records completed runs even when no case is raised."""

import asyncio

from apps.ingest import reconciliation, service
from apps.store_days.models import StoreDay
from models import AuditEvent, Base
from models import Exception as DBException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def test_clean_source_and_bank_reconciliation_runs_are_recorded_in_the_audit_chain():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                source_result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                bank_result = await reconciliation.reconcile_bank_settlements(
                    db, DAY, store_ids={"S1"}
                )

                events = (
                    (
                        await db.execute(
                            select(AuditEvent)
                            .where(AuditEvent.object_type == "ReconciliationRun")
                            .order_by(AuditEvent.seq)
                        )
                    )
                    .scalars()
                    .all()
                )

                assert source_result["cases_created"] == 0
                assert bank_result["cases_created"] == 0
                assert {event.event_type for event in events} == {
                    "RECONCILIATION_RUN_COMPLETED",
                    "BANK_SETTLEMENT_RECONCILIATION_COMPLETED",
                }
                assert all(event.actor == "reconciliation-engine" for event in events)
                by_type = {event.event_type: event for event in events}
                expected_source_state = {
                    "business_date": DAY,
                    "store_ids": ["S1"],
                    **source_result,
                }
                expected_bank_state = {
                    "settlement_date": DAY,
                    "store_ids": ["S1"],
                    **bank_result,
                }
                assert all(
                    by_type["RECONCILIATION_RUN_COMPLETED"].after_state.get(key) == value
                    for key, value in expected_source_state.items()
                )
                assert all(
                    by_type["BANK_SETTLEMENT_RECONCILIATION_COMPLETED"].after_state.get(key)
                    == value
                    for key, value in expected_bank_state.items()
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_source_reconciliation_run_audit_records_variance_and_case_outcome():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await service.ingest(
                    db,
                    "POS",
                    "pos",
                    [
                        {
                            "source_record_id": "sale-1",
                            "event_time": f"{DAY}T10:00:00Z",
                            "record_type": "Sale",
                            "amount": "100.00",
                            "store_id": "S1",
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "POSControl",
                    "pos-control",
                    [
                        {
                            "source_record_id": "control-1",
                            "business_date": DAY,
                            "store_id": "S1",
                            "declared_count": 1,
                            "declared_total": "90.00",
                        }
                    ],
                )

                result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "RECONCILIATION_RUN_COMPLETED"
                        )
                    )
                ).scalar_one()
                balancing_exception = (
                    await db.execute(
                        select(DBException).where(
                            DBException.exception_type == "BALANCING_VARIANCE"
                        )
                    )
                ).scalar_one()

                assert result["cases_created"] >= 1
                assert result["exceptions"]["BALANCING_VARIANCE"] == 1
                assert balancing_exception.source_system == "POSControl"
                assert result["unmatched_transactions_by_source"] == {"POS": 1}
                assert event.actor == "reconciliation-engine"
                assert event.after_state["store_ids"] == ["S1"]
                assert event.after_state["exceptions"] == result["exceptions"]
                assert event.after_state["unmatched_transactions_by_source"] == {"POS": 1}
                assert event.after_state["cases_created"] == result["cases_created"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_additional_control_manifest_reconciles_the_full_store_day_scope():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await service.ingest(
                    db,
                    "POS",
                    "pos",
                    [
                        {
                            "source_record_id": "sale-1",
                            "event_time": f"{DAY}T10:00:00Z",
                            "record_type": "Sale",
                            "amount": "80.00",
                            "store_id": "S1",
                        }
                    ],
                )
                first_control = {
                    "source_record_id": "control-1",
                    "business_date": DAY,
                    "store_id": "S1",
                    "declared_count": 1,
                    "declared_total": "80.00",
                }
                await service.ingest(db, "POSControl", "control-1", [first_control])
                first_run = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert first_run["exceptions"].get("INCOMPLETE_FEED", 0) == 0
                assert first_run["exceptions"].get("BALANCING_VARIANCE", 0) == 0

                await service.ingest(
                    db,
                    "POSControl",
                    "control-2",
                    [{**first_control, "source_record_id": "control-2"}],
                )

                result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})

                assert result["exceptions"].get("INCOMPLETE_FEED") == 1
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "INCOMPLETE_FEED")
                    )
                ).scalar_one()
                assert exception.source_system == "POSControl"
                assert exception.exception_amount == 80

                rerun = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert rerun["exceptions"].get("INCOMPLETE_FEED") == 1
                open_cases = await db.scalar(
                    select(func.count())
                    .select_from(DBException)
                    .where(
                        DBException.exception_type == "INCOMPLETE_FEED",
                        DBException.status.not_in(("Overridden", "Closed", "Resolved")),
                    )
                )
                assert open_cases == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_failed_run_is_audited_without_reopening_a_committed_store_day():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="day-1",
                        store_id="S1",
                        business_date=DAY,
                        status="Closed",
                    )
                )
                await db.commit()

                await reconciliation.record_failed_run(
                    db,
                    operation="source-sales",
                    date_kind="business_date",
                    run_date=DAY,
                    store_ids={"S1"},
                    error=RuntimeError("sensitive error details"),
                )

                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "RECONCILIATION_RUN_FAILED"
                        )
                    )
                ).scalar_one()
                day = await db.get(StoreDay, "day-1")
                assert event.actor == "reconciliation-engine"
                assert event.after_state["status"] == "Failed"
                assert event.after_state["error_type"] == "RuntimeError"
                assert "sensitive error details" not in event.action_description
                assert event.after_state["store_ids"] == ["S1"]
                assert day.status == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(run())
