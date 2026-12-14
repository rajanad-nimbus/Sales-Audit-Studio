import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from apps.ingest import auto_audit, reconciliation, service
from apps.ingest.models import SourceSetting
from apps.store_days import automation
from models import AuditEvent, Base, CanonicalTransaction, Case, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

# Bank settlement checks investigate the cases they raise; keep that offline and deterministic.
pytestmark = pytest.mark.usefixtures("offline_investigation")


def test_processor_and_bank_imports_trigger_scoped_bank_settlement_reconciliation(monkeypatch):
    calls = []

    async def reconcile_store_scope(_db, business_date, store_ids, *, request=None):
        return {"business_date": business_date, "store_ids": sorted(store_ids or ())}

    async def reconcile_bank_settlements(_db, settlement_date, *, store_ids=None):
        calls.append((settlement_date, set(store_ids or ())))
        return {
            "settlement_date": settlement_date,
            "exceptions": {},
            "cases_created": 0,
        }

    monkeypatch.setattr(auto_audit, "reconcile_store_scope", reconcile_store_scope)
    monkeypatch.setattr(
        auto_audit.reconciliation,
        "reconcile_bank_settlements",
        reconcile_bank_settlements,
    )

    async def investigate_bank_cases(_db, settlement_date, store_ids):
        calls.append(("investigate", settlement_date, set(store_ids or ())))
        return {"enabled": True, "new_cases_investigated": 0, "new_cases_failed": 0}

    monkeypatch.setattr(auto_audit, "investigate_bank_cases", investigate_bank_cases)

    class Session:
        async def scalar(self, _query):
            return None  # no system option stored: the "current" audit pipeline

        async def commit(self):
            pass

        async def rollback(self):
            pass

    async def scenario():
        db = Session()
        processor_result = await auto_audit.reconcile_after_import(
            db,
            "Processor",
            [
                {
                    "source_record_id": "capture-1",
                    "event_time": "2026-10-01T23:30:00Z",
                    "record_type": "Capture",
                    "amount": "100.00",
                    "store_id": "S1",
                    "business_date": "2026-10-01",
                    "settled_on": "2026-10-02T00:00:00Z",
                },
                {
                    "source_record_id": "capture-2",
                    "event_time": "2026-10-01T23:45:00Z",
                    "record_type": "Capture",
                    "amount": "50.00",
                    "store_id": "S2",
                    "business_date": "2026-10-01",
                    "settled_on": "2026-10-02T08:00:00Z",
                },
            ],
            force=True,
        )
        bank_result = await auto_audit.reconcile_after_import(
            db,
            "Bank",
            [
                {
                    "source_record_id": "deposit-1",
                    "event_time": "2026-10-02T09:00:00Z",
                    "record_type": "Deposit",
                    "amount": "95.00",
                    "store_id": "S1",
                    "business_date": "2026-10-02",
                    "settled_on": "2026-10-02T09:00:00Z",
                }
            ],
            force=True,
        )

        assert processor_result["runs"][0]["business_date"] == "2026-10-01"
        assert bank_result["runs"][0]["business_date"] == "2026-10-02"
        assert processor_result["bank_settlement_runs"] == [
            {
                "settlement_date": "2026-10-02",
                "store_ids": ["S1", "S2"],
                "exceptions": {},
                "cases_created": 0,
                "case_investigation": {
                    "enabled": True,
                    "new_cases_investigated": 0,
                    "new_cases_failed": 0,
                },
            }
        ]
        assert bank_result["bank_settlement_runs"][0]["store_ids"] == ["S1"]
        # Each committed bank check investigates the cases it raised, for the same scope.
        assert calls == [
            ("2026-10-02", {"S1", "S2"}),
            ("investigate", "2026-10-02", {"S1", "S2"}),
            ("2026-10-02", {"S1"}),
            ("investigate", "2026-10-02", {"S1"}),
        ]

    asyncio.run(scenario())


def test_source_sales_reconciliation_runs_only_for_closed_store_scopes(monkeypatch):
    from apps.agents import agent_settings
    from apps.exports import routes as export_routes

    async def no_close(_db, _date, *, store_ids=None):
        return {"closed": 0, "needs_review": len(store_ids or ())}

    async def settings(_db):
        return {"auto_investigate": False}

    async def no_export(*_args, **_kwargs):
        return {"started": 0}

    calls = []

    async def reconcile(_db, business_date, *, store_ids=None):
        calls.append((business_date, store_ids))
        return {"transactions_examined": 0, "matched_pairs": 0, "cases_created": 0}

    monkeypatch.setattr(automation, "run_store_day_agent", no_close)
    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(export_routes, "auto_export_valid_transactions", no_export)
    monkeypatch.setattr(reconciliation, "reconcile", reconcile)

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(
                            id="open-day",
                            store_id="S1",
                            business_date="2026-10-01",
                            status="Auditing",
                        ),
                        StoreDay(
                            id="closed-day",
                            store_id="S2",
                            business_date="2026-10-01",
                            status="Closed",
                        ),
                    ]
                )
                await db.commit()

                partial = await auto_audit.reconcile_store_scope(db, "2026-10-01", {"S1", "S2"})
                deferred = await auto_audit.reconcile_store_scope(db, "2026-10-02", {"S1"})

                assert partial["reconciliation_scope"] == {
                    "closed_stores": 1,
                    "deferred_stores": 1,
                }
                assert deferred["reconciliation"] == {
                    "deferred": True,
                    "reason": "Source day is not operationally closed",
                    "closed_stores": 0,
                }
                assert calls == [("2026-10-01", {"S2"})]
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_closed_import_scope_investigates_new_cases_and_resumes_waiting_cases(monkeypatch):
    from apps.agents import agent_settings, investigation_service
    from apps.exports import routes as export_routes

    calls = []
    closed_scope = {"S1"}

    async def settings(_db):
        return {"auto_investigate": True}

    async def no_close(*_args, **_kwargs):
        return {"opened": 0, "totaled": 0, "closed": 0, "needs_review": 0, "failed": 0}

    async def closed_stores(_db, _date, _store_ids):
        return closed_scope

    async def reconcile(_db, _date, *, store_ids=None):
        assert store_ids == {"S1"}
        return {"transactions_examined": 2, "cases_created": 1}

    async def resume(_db, date, *, store_ids=None, outcomes=None):
        calls.append(("resume", store_ids))
        if outcomes is not None:
            failed = 1 if date == "2026-10-01" else 0
            outcomes.update({"selected": 2 + failed, "resumed": 2, "failed": failed})
        return 2

    async def investigate(_db, _date, *, store_ids=None, outcomes=None):
        calls.append(("investigate", store_ids))
        if outcomes is not None:
            outcomes.update({"selected": 1, "investigated": 1, "failed": 0})
        return 1

    async def no_export(*_args, **_kwargs):
        return {"started": 0}

    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(automation, "run_store_day_agent", no_close)
    monkeypatch.setattr(automation, "closed_store_ids_for_date", closed_stores)
    monkeypatch.setattr(reconciliation, "reconcile", reconcile)
    monkeypatch.setattr(investigation_service, "resume_waiting_cases", resume)
    monkeypatch.setattr(investigation_service, "auto_investigate", investigate)
    monkeypatch.setattr(export_routes, "auto_export_valid_transactions", no_export)

    class Session:
        async def commit(self):
            pass

    async def scenario():
        db = Session()
        result = await auto_audit.reconcile_store_scope(
            db, "2026-10-01", {"S1"}
        )
        assert result["case_investigation"] == {
            "enabled": True,
            "new_cases_investigated": 1,
            "new_cases_failed": 0,
            "waiting_cases_resumed": 2,
            "waiting_cases_failed": 1,
        }
        assert calls == [("resume", {"S1"}), ("investigate", {"S1"})]

        closed_scope.clear()
        deferred = await auto_audit.reconcile_store_scope(db, "2026-10-02", {"S1"})
        assert deferred["reconciliation"]["deferred"] is True
        assert deferred["case_investigation"] == {
            "enabled": True,
            "new_cases_investigated": 0,
            "new_cases_failed": 0,
            "waiting_cases_resumed": 2,
            "waiting_cases_failed": 0,
        }
        assert calls == [
            ("resume", {"S1"}),
            ("investigate", {"S1"}),
            ("resume", {"S1"}),
        ]

    asyncio.run(scenario())


def test_bank_import_handoff_creates_settlement_case_without_reopening_closed_day(monkeypatch):
    async def skip_store_day_handoff(_db, business_date, store_ids, *, request=None):
        return {"business_date": business_date, "store_ids": sorted(store_ids or ())}

    monkeypatch.setattr(auto_audit, "reconcile_store_scope", skip_store_day_handoff)

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                settlement_time = datetime(2026, 10, 2, 10, tzinfo=UTC)
                db.add_all(
                    [
                        StoreDay(
                            id="closed-day",
                            store_id="S1",
                            business_date="2026-10-01",
                            status="Closed",
                        ),
                        CanonicalTransaction(
                            id="processor-capture",
                            source_lineage=service.LINEAGE["Processor"],
                            transaction_type="Capture",
                            reconciliation_status="Matched",
                            disposition="Closed",
                            signed_amount=Decimal("100.00"),
                            store_id="S1",
                            currency="USD",
                            business_date="2026-10-01",
                            channel_id="online",
                            transaction_date=settlement_time,
                            event_timestamp=settlement_time,
                            processing_timestamp=settlement_time,
                            settlement_date="2026-10-02",
                            settlement_reference="batch-1",
                        ),
                    ]
                )
                await db.flush()
                bank_record = {
                    "source_record_id": "bank-deposit",
                    "event_time": "2026-10-02T10:00:00Z",
                    "record_type": "Deposit",
                    "amount": "95.00",
                    "store_id": "S1",
                    "business_date": "2026-10-02",
                    "settled_on": "2026-10-02T10:00:00Z",
                    "settlement_reference": "batch-1",
                }
                await service.ingest(db, "Bank", "bank-delivery", [bank_record])
                await db.commit()

                result = await auto_audit.reconcile_after_import(
                    db, "Bank", [bank_record], force=True
                )

                assert result["bank_settlement_runs"][0]["exceptions"] == {
                    "BANK_VARIANCE": 1
                }
                assert result["bank_settlement_runs"][0]["cases_created"] == 1
                assert (await db.get(StoreDay, "closed-day")).status == "Closed"
                assert await db.scalar(
                    select(Case.id).where(
                        Case.store_id == "S1",
                        Case.business_date == "2026-10-02",
                    )
                )
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_online_close_then_source_and_bank_reconciliation_keeps_day_closed(monkeypatch):
    from apps.agents import investigation_service

    async def no_investigation(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(investigation_service, "auto_investigate", no_investigation)
    monkeypatch.setattr(investigation_service, "resume_waiting_cases", no_investigation)

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                business_date = "2026-10-01"
                settlement_date = "2026-10-02"
                db.add(
                    SourceSetting(
                        source_system="Shopify",
                        sync_frequency="daily",
                        sync_time="00:00",
                        sync_timezone="UTC",
                        store_day_cutoff_time="00:00",
                        store_day_cutoff_timezone="UTC",
                    )
                )
                order = {
                    "source_record_id": "order-1",
                    "record_type": "Order",
                    "event_time": f"{business_date}T10:00:00Z",
                    "business_date": business_date,
                    "store_id": "S1",
                    "amount": "25.00",
                    "currency": "USD",
                    "order_id": "order-1",
                    "payment_reference": "payment-1",
                }
                day_total = {
                    "source_record_id": "day-total-1",
                    "record_type": "DayTotal",
                    "business_date": business_date,
                    "store_id": "S1",
                    "currency": "USD",
                    "order_count": 2,
                    "order_total": "50.00",
                }
                await service.ingest(db, "Shopify", "shopify-delivery", [order, day_total])
                await db.commit()

                online_result = await auto_audit.reconcile_after_import(
                    db, "Shopify", [order, day_total], force=True
                )
                day = await db.scalar(
                    select(StoreDay).where(
                        StoreDay.store_id == "S1", StoreDay.business_date == business_date
                    )
                )
                assert online_result["runs"][0]["store_days"]["closed"] == 1
                assert day.status == "Closed"
                assert await db.scalar(
                    select(Case.id).where(
                        Case.store_id == "S1", Case.business_date == business_date
                    )
                )

                capture = {
                    "source_record_id": "capture-1",
                    "event_time": f"{business_date}T10:00:00Z",
                    "record_type": "Capture",
                    "amount": "25.00",
                    "currency": "USD",
                    "store_id": "S1",
                    "business_date": business_date,
                    "settled_on": f"{settlement_date}T00:00:00Z",
                    "payment_reference": "payment-1",
                    "settlement_reference": "batch-1",
                }
                await service.ingest(db, "Processor", "processor-delivery", [capture])
                await db.commit()
                await auto_audit.reconcile_after_import(db, "Processor", [capture], force=True)

                deposit = {
                    "source_record_id": "deposit-1",
                    "event_time": f"{settlement_date}T09:00:00Z",
                    "record_type": "Deposit",
                    "amount": "24.00",
                    "currency": "USD",
                    "store_id": "S1",
                    "business_date": settlement_date,
                    "settled_on": f"{settlement_date}T09:00:00Z",
                    "settlement_reference": "batch-1",
                }
                await service.ingest(db, "Bank", "bank-delivery", [deposit])
                await db.commit()
                bank_result = await auto_audit.reconcile_after_import(
                    db, "Bank", [deposit], force=True
                )

                assert bank_result["bank_settlement_runs"][0]["exceptions"] == {
                    "BANK_VARIANCE": 1
                }
                assert (await db.get(StoreDay, day.id)).status == "Closed"
                assert await db.scalar(
                    select(Case.id).where(
                        Case.store_id == "S1",
                        Case.business_date == settlement_date,
                    )
                )
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_failed_source_run_is_recorded_after_close_without_reopening_store_day(monkeypatch):
    async def store_day_already_closed(_db, business_date, store_ids=None):
        return {"business_date": business_date, "closed": 0}

    async def fail_reconciliation(*_args, **_kwargs):
        raise RuntimeError("internal failure details")

    monkeypatch.setattr(automation, "run_store_day_agent", store_day_already_closed)
    monkeypatch.setattr(reconciliation, "reconcile", fail_reconciliation)

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="closed-day",
                        store_id="S1",
                        business_date="2026-10-01",
                        status="Closed",
                    )
                )
                await db.commit()

                try:
                    await auto_audit.reconcile_store_scope(
                        db, "2026-10-01", {"S1"}
                    )
                except RuntimeError as exc:
                    assert str(exc) == "internal failure details"
                else:
                    raise AssertionError("expected reconciliation failure")

                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "RECONCILIATION_RUN_FAILED"
                        )
                    )
                ).scalar_one()
                assert event.after_state["business_date"] == "2026-10-01"
                assert event.after_state["store_ids"] == ["S1"]
                assert event.after_state["error_type"] == "RuntimeError"
                assert "internal failure details" not in event.action_description
                assert (await db.get(StoreDay, "closed-day")).status == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_periodic_bank_retry_reconciles_late_deposit_without_reopening_store_day(monkeypatch):
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                monkeypatch.setattr(automation, "BANK_SETTLEMENT_RECHECK_DAYS", 7)
                sale_day = StoreDay(
                    id="closed-sale-day",
                    store_id="S1",
                    business_date="2026-10-09",
                    status="Closed",
                )
                timestamp = datetime(2026, 10, 10, 10, tzinfo=UTC)
                processor = CanonicalTransaction(
                    id="processor-settlement",
                    source_lineage=service.LINEAGE["Processor"],
                    transaction_type="Capture",
                    reconciliation_status="Matched",
                    disposition="Closed",
                    signed_amount=Decimal("100.00"),
                    store_id="S1",
                    currency="USD",
                    business_date="2026-10-09",
                    channel_id="online",
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date="2026-10-10",
                    settlement_reference="batch-1",
                )
                db.add_all([sale_day, processor])
                await db.flush()

                first_run = await automation.reconcile_recent_bank_settlements(
                    db, datetime(2026, 10, 10).date()
                )
                assert first_run["runs"][0]["exceptions"] == {"MISSING_DEPOSIT": 1}
                assert first_run["runs"][0]["cases_created"] == 1
                case = await db.scalar(
                    select(Case).where(
                        Case.store_id == "S1",
                        Case.business_date == "2026-10-10",
                    )
                )
                assert case is not None and case.status == "Open"

                bank = CanonicalTransaction(
                    id="late-bank-deposit",
                    source_lineage=service.LINEAGE["Bank"],
                    transaction_type="Deposit",
                    reconciliation_status="Unmatched",
                    disposition="Open",
                    signed_amount=Decimal("100.00"),
                    store_id="S1",
                    currency="USD",
                    business_date="2026-10-11",
                    channel_id="bank",
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date="2026-10-10",
                    settlement_reference="batch-1",
                )
                db.add(bank)
                await db.flush()

                second_run = await automation.reconcile_recent_bank_settlements(
                    db, datetime(2026, 10, 11).date()
                )

                assert second_run["runs"][0]["exceptions"] == {}
                assert second_run["runs"][0]["cases_created"] == 0
                assert (bank.reconciliation_status, bank.disposition) == ("Matched", "Closed")
                assert (await db.get(StoreDay, sale_day.id)).status == "Closed"
                assert (await db.get(Case, case.id)).status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_periodic_bank_retry_records_failed_attempt_and_keeps_closed_day(monkeypatch):
    monkeypatch.setattr(automation, "BANK_SETTLEMENT_RECHECK_DAYS", 1)

    async def fail_bank_reconciliation(*_args, **_kwargs):
        raise RuntimeError("bank internals")

    monkeypatch.setattr(
        automation.reconciliation,
        "reconcile_bank_settlements",
        fail_bank_reconciliation,
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                timestamp = datetime(2026, 10, 10, 10, tzinfo=UTC)
                db.add_all(
                    [
                        StoreDay(
                            id="closed-day",
                            store_id="S1",
                            business_date="2026-10-09",
                            status="Closed",
                        ),
                        CanonicalTransaction(
                            id="processor-row",
                            source_lineage=service.LINEAGE["Processor"],
                            transaction_type="Capture",
                            reconciliation_status="Matched",
                            disposition="Closed",
                            signed_amount=Decimal("10.00"),
                            store_id="S1",
                            currency="USD",
                            business_date="2026-10-09",
                            channel_id="online",
                            transaction_date=timestamp,
                            event_timestamp=timestamp,
                            processing_timestamp=timestamp,
                            settlement_date="2026-10-10",
                        ),
                    ]
                )
                await db.commit()

                result = await automation.reconcile_recent_bank_settlements(
                    db, date(2026, 10, 10)
                )
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type
                            == "BANK_SETTLEMENT_RECONCILIATION_FAILED"
                        )
                    )
                ).scalar_one()

                assert result["runs"][0]["failed"] == 1
                assert event.after_state["settlement_date"] == "2026-10-10"
                assert event.after_state["error_type"] == "RuntimeError"
                assert "bank internals" not in event.action_description
                assert (await db.get(StoreDay, "closed-day")).status == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(scenario())
