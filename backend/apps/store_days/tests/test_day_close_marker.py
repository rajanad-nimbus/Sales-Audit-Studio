"""Scenario 5 (store day not ready): sales arrived but the POS Day Close marker did not."""

import pytest
from apps.store_days.readiness import INCOMPLETE, with_day_close

COMPLETE = {"state": "Complete", "detail": ""}


def test_a_required_marker_that_has_not_arrived_makes_the_day_incomplete():
    view = with_day_close(COMPLETE, {"events": 12, "markers": 0}, required=True)
    assert view["state"] == INCOMPLETE
    assert view["day_close"]["state"] == "Not received"
    assert "Day Close marker has not been received" in view["detail"]


def test_the_missing_marker_is_appended_to_an_existing_detail():
    view = with_day_close(
        {"state": "Complete", "detail": "Control total late"},
        {"events": 3, "markers": 0},
        required=True,
    )
    assert view["detail"].startswith("Control total late; ")


def test_a_received_marker_leaves_the_day_complete():
    view = with_day_close(COMPLETE, {"events": 12, "markers": 1}, required=True)
    assert view["state"] == "Complete"
    assert view["day_close"]["state"] == "Received"


def test_when_the_marker_is_not_required_the_day_is_not_held_back():
    view = with_day_close(COMPLETE, {"events": 12, "markers": 0}, required=False)
    assert view["state"] == "Complete"
    assert view["day_close"]["state"] == "Not received"


def test_a_day_with_no_register_events_reports_not_provided():
    assert with_day_close(COMPLETE, None)["day_close"]["state"] == "Not provided"


def test_expected_pos_delivery_count_keeps_early_day_close_waiting():
    import asyncio
    from datetime import UTC, datetime

    from apps.ingest.models import RegisterEvent, SourceSetting
    from apps.ingest.routes import record_pos_deliveries
    from apps.store_days.readiness import ingest_states, source_day_boundary_ready
    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        SourceSetting(
                            source_system="POS",
                            require_day_close=True,
                            expected_delivery_count=2,
                        ),
                        RegisterEvent(
                            id="early-close",
                            source_record_id="early-close",
                            source_format="rtlog",
                            store_id="S1",
                            business_date="2026-10-01",
                            register_id="R1",
                            event_time=datetime(2026, 10, 1, 23, tzinfo=UTC),
                            event_type="day_close",
                            transaction_number="999",
                        ),
                    ]
                )
                await record_pos_deliveries(
                    db,
                    "file-1",
                    [{"store_id": "S1", "business_date": "2026-10-01"}],
                )
                await record_pos_deliveries(
                    db,
                    "file-1",
                    [{"store_id": "S1", "business_date": "2026-10-01"}],
                )
                await db.commit()
                state = (await ingest_states(db, [("S1", "2026-10-01")]))[("S1", "2026-10-01")]
                assert state["day_close"]["markers_complete"] is True
                assert state["day_close"]["received_deliveries"] == 1
                assert "1/2" in state["detail"]
                ready, reason = source_day_boundary_ready(
                    state,
                    source_settings_by_name={
                        "POS": {
                            "require_day_close": True,
                            "expected_delivery_count": 2,
                        }
                    },
                    business_date="2026-10-01",
                    now=datetime(2026, 10, 2, tzinfo=UTC),
                )
                assert not ready and reason == "Waiting for POS deliveries (1/2)"

                await record_pos_deliveries(
                    db,
                    "file-2",
                    [{"store_id": "S1", "business_date": "2026-10-01"}],
                )
                await db.commit()
                state = (await ingest_states(db, [("S1", "2026-10-01")]))[("S1", "2026-10-01")]
                ready, reason = source_day_boundary_ready(
                    state,
                    source_settings_by_name={
                        "POS": {
                            "require_day_close": True,
                            "expected_delivery_count": 2,
                        }
                    },
                    business_date="2026-10-01",
                    now=datetime(2026, 10, 2, tzinfo=UTC),
                )
                assert ready and "POS Day Close received" in reason
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_online_source_boundary_waits_for_the_local_configured_cutoff():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    source_config = {
        "POS": {"require_day_close": False},
        "Shopify": {
            "sync_frequency": "daily",
            "sync_time": "02:00",
            "sync_timezone": "Asia/Kathmandu",
        },
    }
    ingest = {"shopify_transactions": 1, "shopify_day_total": True, "transactions": 1}
    ready, _ = source_day_boundary_ready(
        ingest,
        source_settings_by_name=source_config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 14, tzinfo=UTC),
    )
    assert not ready
    ready, detail = source_day_boundary_ready(
        ingest,
        source_settings_by_name=source_config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 15, tzinfo=UTC),
    )
    assert ready and "cutoff reached" in detail


def test_online_store_day_cutoff_is_independent_of_the_shopify_sync_schedule():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    source_config = {
        "POS": {"require_day_close": False},
        "Shopify": {
            "sync_frequency": "weekly",
            "sync_time": "09:00",
            "sync_timezone": "UTC",
            "store_day_cutoff_time": "02:00",
            "store_day_cutoff_timezone": "Asia/Kathmandu",
        },
    }
    ingest = {"shopify_transactions": 1, "shopify_day_total": True, "transactions": 1}
    ready, _ = source_day_boundary_ready(
        ingest,
        source_settings_by_name=source_config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 14, tzinfo=UTC),
    )
    assert not ready
    ready, detail = source_day_boundary_ready(
        ingest,
        source_settings_by_name=source_config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 15, tzinfo=UTC),
    )
    assert ready and "02:00 Asia/Kathmandu" in detail


def test_online_cutoff_closes_an_empty_shopify_day_without_a_day_total():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    config = {
        "POS": {"require_day_close": False},
        "Shopify": {
            "enabled": True,
            "store_day_cutoff_time": "02:00",
            "store_day_cutoff_timezone": "Asia/Kathmandu",
        },
    }
    empty_day = {"transactions": 0, "shopify_transactions": 0, "shopify_day_total": False}
    before, _ = source_day_boundary_ready(
        empty_day,
        source_settings_by_name=config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 14, tzinfo=UTC),
    )
    at_cutoff, detail = source_day_boundary_ready(
        empty_day,
        source_settings_by_name=config,
        business_date="2026-11-30",
        now=datetime(2026, 11, 29, 20, 15, tzinfo=UTC),
    )

    assert before is False
    assert at_cutoff is True
    assert detail == "Shopify Store Day cutoff reached at 02:00 Asia/Kathmandu"


def test_disabled_empty_online_source_does_not_add_a_day_boundary():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {"transactions": 0, "oms_transactions": 0, "oms_control": False},
        source_settings_by_name={
            "POS": {"require_day_close": False},
            "OMS": {
                "enabled": False,
                "store_day_cutoff_time": "23:30",
                "store_day_cutoff_timezone": "UTC",
            },
        },
        business_date="2026-11-30",
        now=datetime(2026, 12, 1, 1, tzinfo=UTC),
    )

    assert ready is False
    assert detail == "Waiting for the source day boundary"


def test_online_oms_store_day_waits_for_its_configured_cutoff():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    config = {
        "POS": {"require_day_close": False},
        "OMS": {
            "store_day_cutoff_time": "23:30",
            "store_day_cutoff_timezone": "America/New_York",
        },
    }
    ingest = {"oms_transactions": 7, "oms_control": True, "transactions": 7}
    ready, _ = source_day_boundary_ready(
        ingest,
        source_settings_by_name=config,
        business_date="2026-11-30",
        now=datetime(2026, 12, 1, 4, 29, tzinfo=UTC),
    )
    assert not ready
    ready, detail = source_day_boundary_ready(
        ingest,
        source_settings_by_name=config,
        business_date="2026-11-30",
        now=datetime(2026, 12, 1, 4, 30, tzinfo=UTC),
    )
    assert ready and "23:30 America/New_York" in detail


def test_pos_day_close_event_is_a_boundary_even_when_control_reconciliation_is_pending():
    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {
            "state": "Not reconciled",
            "transactions": 20,
            "day_close": {"events": 15, "markers": 1, "pos_transactions": 20},
        },
        source_settings_by_name={"POS": {"require_day_close": True}},
        business_date="2026-11-30",
    )
    assert ready and detail == "POS Day Close received for all active registers"


def test_one_open_register_keeps_a_multi_register_pos_day_open():
    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {
            "transactions": 20,
            "day_close": {
                "events": 18,
                "markers": 1,
                "registers": 2,
                "closed_registers": 1,
                "markers_complete": False,
                "pos_transactions": 20,
            },
        },
        source_settings_by_name={"POS": {"require_day_close": True}},
        business_date="2026-11-30",
    )
    assert not ready and "Required POS Day Close marker" in detail


def test_configured_missing_register_is_named_in_the_close_boundary():
    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {
            "transactions": 4,
            "pos_transactions": 4,
            "day_close": {
                "events": 3,
                "markers": 1,
                "registers": 2,
                "closed_registers": 1,
                "markers_complete": False,
                "expected_register_ids": ["R1", "R2"],
                "missing_register_ids": ["R2"],
            },
        },
        source_settings_by_name={"POS": {"require_day_close": False}},
        business_date="2026-11-30",
    )

    assert not ready
    assert detail == "Waiting for POS Day Close from registers: R2"


def test_no_pos_events_still_reports_configured_registers_missing_close():
    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {
            "transactions": 0,
            "day_close": {
                "events": 0,
                "markers": 0,
                "registers": 1,
                "closed_registers": 0,
                "markers_complete": False,
                "expected_register_ids": ["R1"],
                "missing_register_ids": ["R1"],
            },
        },
        source_settings_by_name={"POS": {"require_day_close": False}},
        business_date="2026-11-30",
    )

    assert not ready
    assert detail == "Waiting for POS Day Close from registers: R1"


def test_online_cutoff_cannot_close_store_while_configured_pos_register_is_missing():
    from datetime import UTC, datetime

    from apps.store_days.readiness import source_day_boundary_ready

    ready, detail = source_day_boundary_ready(
        {
            "transactions": 5,
            "pos_transactions": 4,
            "shopify_transactions": 1,
            "day_close": {
                "events": 3,
                "markers": 1,
                "registers": 2,
                "closed_registers": 1,
                "markers_complete": False,
                "expected_register_ids": ["R1", "R2"],
                "missing_register_ids": ["R2"],
            },
        },
        source_settings_by_name={
            "POS": {"require_day_close": False},
            "Shopify": {
                "enabled": True,
                "store_day_cutoff_time": "00:00",
                "store_day_cutoff_timezone": "UTC",
            },
        },
        business_date="2026-11-30",
        now=datetime(2026, 12, 1, 1, tzinfo=UTC),
    )

    assert not ready
    assert detail == "Waiting for POS Day Close from registers: R2"


def test_register_events_require_a_day_close_marker_for_each_active_register():
    import uuid
    from datetime import UTC, datetime

    from apps.ingest.models import RegisterEvent
    from apps.ingest.pos_formats.standard import DAY_CLOSE
    from apps.store_days.readiness import day_close_markers
    from apps.store_days.tests.test_store_day_agent import run_with_db

    async def scenario(db):
        def row(register: str, event_type: str, number: str):
            return RegisterEvent(
                id=str(uuid.uuid4()),
                source_record_id=f"{register}-{number}",
                source_format="RTLOG",
                store_id="S1",
                business_date="2026-11-30",
                register_id=register,
                event_time=datetime(2026, 11, 30, 12, tzinfo=UTC),
                event_type=event_type,
                transaction_number=number,
            )

        db.add_all(
            [
                row("R1", "sale", "1"),
                row("R1", DAY_CLOSE, "2"),
                row("R2", "sale", "3"),
            ]
        )
        await db.flush()
        markers = await day_close_markers(db, [("S1", "2026-11-30")])
        assert markers[("S1", "2026-11-30")] == {
            "events": 3,
            "markers": 1,
            "registers": 2,
            "closed_registers": 1,
            "markers_complete": 0,
        }

    run_with_db(scenario)


def test_configured_pos_register_without_any_event_keeps_day_close_incomplete():
    import uuid
    from datetime import UTC, datetime

    from apps.controls.foundation.models import FoundationReference
    from apps.ingest.models import RegisterEvent
    from apps.ingest.pos_formats.standard import DAY_CLOSE
    from apps.store_days.readiness import day_close_markers
    from apps.store_days.tests.test_store_day_agent import run_with_db

    async def scenario(db):
        db.add(
            FoundationReference(
                id="store-s1",
                category="Store",
                code="S1",
                name="Store S1",
                active=True,
                attributes={"expected_pos_registers": ["R1", "R2"]},
            )
        )
        db.add(
            RegisterEvent(
                id=str(uuid.uuid4()),
                source_record_id="R1-DCLOSE",
                source_format="RTLOG",
                store_id="S1",
                business_date="2026-11-30",
                register_id="R1",
                event_time=datetime(2026, 11, 30, 22, tzinfo=UTC),
                event_type=DAY_CLOSE,
                transaction_number="999",
            )
        )
        await db.flush()

        markers = await day_close_markers(db, [("S1", "2026-11-30")])
        assert markers[("S1", "2026-11-30")] == {
            "events": 1,
            "markers": 1,
            "registers": 2,
            "closed_registers": 1,
            "expected_register_ids": ["R1", "R2"],
            "missing_register_ids": ["R2"],
            "markers_complete": 0,
        }

    run_with_db(scenario)


def test_disabling_the_marker_requirement_resolves_a_waiting_dependency():
    import uuid
    from datetime import timedelta

    from apps.audit.models import AuditEvent
    from apps.cases.models import Case
    from apps.cases.models import Exception as CaseException
    from apps.store_days.automation import sync_day_close_dependency_cases
    from apps.store_days.models import StoreDay
    from apps.store_days.tests.test_store_day_agent import run_with_db
    from model_base import utcnow
    from sqlalchemy import select

    async def scenario(db):
        day = StoreDay(
            id=str(uuid.uuid4()), store_id="S1", business_date="2026-10-06", status="Open"
        )
        case_id = str(uuid.uuid4())
        case = Case(
            id=case_id,
            case_number="ZA-20261006-DEPENDENCY",
            case_type="Store Day Not Ready",
            status="Open",
            business_date=day.business_date,
            store_id=day.store_id,
            investigation_status="Awaiting Dependency",
            priority="High",
            sla_due_at=utcnow() + timedelta(hours=1),
        )
        exception = CaseException(
            id=str(uuid.uuid4()),
            case_id=case_id,
            exception_type="STORE_DAY_NOT_READY",
            exception_family="Store Day Readiness",
            source_system="POS",
            detection_origin="Store Day Readiness",
            detection_rule_id="POS_DAY_CLOSE_REQUIRED",
            exception_amount=0,
            estimated_exposure=0,
            severity="High",
            confidence="High",
            close_impact="Yes",
            status="Awaiting Dependency",
        )
        db.add_all([day, case, exception])
        await db.flush()

        changed = await sync_day_close_dependency_cases(
            db,
            [day],
            {
                ("S1", "2026-10-06"): {
                    "state": "Complete",
                    "day_close": {
                        "required": False,
                        "markers": 0,
                        "events": 0,
                        "pos_transactions": 1,
                    },
                }
            },
        )
        assert changed == 1
        assert case.status == "Closed"
        assert exception.status == "Resolved"
        event = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "STORE_DAY_DEPENDENCY_SATISFIED",
                    AuditEvent.case_id == case_id,
                )
            )
        ).scalar_one()
        assert event.after_state["resolution"] == "requirement_disabled"

    run_with_db(scenario)


def test_required_marker_holds_the_day_until_it_arrives():
    from datetime import UTC, datetime

    from apps.ingest.models import RegisterEvent, SourceSetting
    from apps.store_days import automation
    from apps.store_days.readiness import ingest_states
    from apps.store_days.tests.test_store_day_agent import (
        DATE,
        day_of,
        load,
        pos_sale,
        run_with_db,
        shopify_feed,
    )
    from models import CanonicalTransaction
    from sqlalchemy import select

    async def scenario(db):
        db.add(SourceSetting(source_system="POS", require_day_close=True))
        await load(
            db,
            {
                "POS": [pos_sale("sale")],
                "POSControl": [
                    {
                        "source_record_id": "control",
                        "store_id": "S1",
                        "business_date": DATE,
                        "declared_count": 1,
                        "declared_total": "113.00",
                        "currency": "USD",
                    }
                ],
                "ERP": [
                    {
                        "source_record_id": "gl",
                        "record_type": "Posting",
                        "store_id": "S1",
                        "business_date": DATE,
                        "event_time": f"{DATE}T23:00:00Z",
                        "amount": "113.00",
                        "currency": "USD",
                    }
                ],
            },
            shopify_feed("S1"),
        )
        rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
        assert any(row.source_lineage == "pos-map-v1" for row in rows)
        first = await automation.run_store_day_agent(db, DATE)
        day = await day_of(db, "S1")
        state = (await ingest_states(db, [("S1", DATE)]))[("S1", DATE)]
        assert first["closed"] == 0 and day.status != "Closed"
        assert first["totaled"] == 1 and day.audit_version == 1
        assert state["state"] == INCOMPLETE and state["day_close"]["markers"] == 0
        from models import Case

        not_ready_cases = (
            (await db.execute(select(Case).where(Case.case_type == "Store Day Not Ready")))
            .scalars()
            .all()
        )
        assert len(not_ready_cases) == 1
        dependency_case = not_ready_cases[0]
        from models import Exception as DBException

        dependency_exception = (
            await db.execute(select(DBException).where(DBException.case_id == dependency_case.id))
        ).scalar_one()
        assert dependency_case.investigation_status == "Awaiting Dependency"
        assert dependency_exception.exception_type == "STORE_DAY_NOT_READY"
        assert dependency_exception.close_impact == "Yes"
        # Re-running the scheduled sweep updates the same dependency instead of duplicating it.
        await automation.run_store_day_agent(db, DATE)
        assert (
            len(
                (await db.execute(select(Case).where(Case.case_type == "Store Day Not Ready")))
                .scalars()
                .all()
            )
            == 1
        )
        assert len((await db.execute(select(CanonicalTransaction))).scalars().all()) == len(rows)

        db.add(
            RegisterEvent(
                id="marker",
                source_record_id="marker",
                source_format="rtlog",
                store_id="S1",
                business_date=DATE,
                event_time=datetime.now(UTC),
                event_type="day_close",
                transaction_number="999",
            )
        )
        await db.commit()
        state = (await ingest_states(db, [("S1", DATE)]))[("S1", DATE)]
        assert state["day_close"]["state"] == "Received"
        resumed = await automation.run_store_day_agent(db, DATE)
        day = await day_of(db, "S1")
        assert day.audit_version == 1
        dependency_case = await db.get(Case, dependency_case.id)
        assert dependency_case.status == "Closed"
        assert dependency_case.investigation_status == "Dependency Satisfied"
        dependency_exception = (
            await db.execute(select(DBException).where(DBException.case_id == dependency_case.id))
        ).scalar_one()
        assert dependency_exception.status == "Resolved"
        assert resumed["failed"] == 0
        from apps.store_days.readiness import readiness

        day = await day_of(db, "S1")
        assert resumed["closed"] == 1, (resumed, (await readiness(db, [day]))[day.id])
        assert (await day_of(db, "S1")).status == "Closed"
        assert len((await db.execute(select(CanonicalTransaction))).scalars().all()) == len(rows)

    run_with_db(scenario)


@pytest.mark.parametrize("automatic_after_import", [True, False], ids=["after-import", "scheduler"])
def test_late_rtlog_day_close_marker_resumes_the_store_day(
    automatic_after_import: bool, monkeypatch
):
    import json
    from datetime import UTC, date, datetime, timedelta
    from pathlib import Path

    from apps.ingest.contracts import PosLogRequest
    from apps.ingest.routes import ingest_pos_log
    from apps.ingest.service import ingest
    from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
    from apps.system.models import SystemOption
    from apps.system.options import AUTO_AUDIT_AFTER_IMPORT_KEY
    from models import AuditEvent, CanonicalTransaction
    from sqlalchemy import select

    fixtures = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
    source = (fixtures / "RTLOG_9753_20261119.DAT").read_text()
    records = source.splitlines()
    marker_start = next(
        index for index, line in enumerate(records) if line.startswith("THEAD") and "DCLOSE" in line
    )
    marker_end = next(
        index
        for index in range(marker_start + 1, len(records))
        if records[index].startswith("TTAIL")
    )
    marker_log = "\n".join(
        [records[0], *records[marker_start : marker_end + 1], "FTAIL00000000100000000002"]
    )
    sale_log_records = [
        line for index, line in enumerate(records) if index not in {marker_start, marker_end}
    ]
    sale_log_records[-1] = "FTAIL00000000100000000006"
    sale_log = "\n".join(sale_log_records)
    clean_feed = json.loads((fixtures / "clean-supporting-feeds.json").read_text())

    async def scenario(db):
        from apps.ingest.models import SourceSetting

        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SystemOption(
                    key=AUTO_AUDIT_AFTER_IMPORT_KEY,
                    value="true",
                    updated_at=datetime.now(UTC),
                ),
            ]
        )
        first = await ingest_pos_log(
            PosLogRequest(
                format="rtlog",
                delivery_id="marker-lifecycle-sale",
                content=sale_log,
            ),
            db,
            {"user": "it", "role": "it"},
        )
        assert first["automatic_audit"]["runs"]
        for system, feed_records in clean_feed.items():
            if system != "POSControl" and system != "ERP":
                continue
            await ingest(db, system, f"marker-support-{system}", feed_records)
        await db.commit()
        from apps.store_days.readiness import readiness

        day = await day_of(db, "9753", "2026-11-19")
        view = (await readiness(db, [day]))[day.id]
        assert day.status != "Closed"
        assert view["ingest"]["day_close"]["state"] == "Not received"
        if not automatic_after_import:
            option = await db.get(SystemOption, AUTO_AUDIT_AFTER_IMPORT_KEY)
            option.value = "false"
            await db.commit()

        late = await ingest_pos_log(
            PosLogRequest(format="rtlog", delivery_id="marker-lifecycle-close", content=marker_log),
            db,
            {"user": "it", "role": "it"},
        )
        assert late["register_events"]["created"] == 1
        if automatic_after_import:
            assert late["automatic_audit"]["runs"]
        else:
            assert late.get("automatic_audit") is None
            waiting_day = await day_of(db, "9753", "2026-11-19")
            assert waiting_day.status != "Closed"
            # The independent scheduled store-day agent resumes yesterday's day even when
            # the optional after-import hook is disabled.
            from apps.store_days import automation
            from sqlalchemy.ext.asyncio import async_sessionmaker

            monkeypatch.setattr(
                automation,
                "datetime_today_utc",
                lambda: date.fromisoformat("2026-11-19") + timedelta(days=1),
            )
            scheduled_sessions = async_sessionmaker(db.bind, expire_on_commit=False)
            await automation.sweep_once(scheduled_sessions)
            await automation.sweep_once(scheduled_sessions)
            resumed_day = await day_of(db, "9753", "2026-11-19")
            assert resumed_day.status == "Closed"
        day = await day_of(db, "9753", "2026-11-19")
        view = (await readiness(db, [day]))[day.id]
        assert day.status == "Closed"
        assert view["ingest"]["day_close"]["state"] == "Received"
        pos_rows = (
            (
                await db.execute(
                    select(CanonicalTransaction)
                    .where(CanonicalTransaction.store_id == "9753")
                    .where(CanonicalTransaction.source_lineage == "pos-map-v1")
                )
            )
            .scalars()
            .all()
        )
        assert len(pos_rows) == 1

        replay = await ingest_pos_log(
            PosLogRequest(
                format="rtlog", delivery_id="marker-lifecycle-close-replay", content=marker_log
            ),
            db,
            {"user": "it", "role": "it"},
        )
        assert replay["register_events"]["created"] == 0
        assert (
            len(
                (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.source_lineage == "pos-map-v1"
                        )
                    )
                )
                .scalars()
                .all()
            )
            == 1
        )
        assert (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.event_type == "STORE_DAY_CLOSED")
                )
            )
            .scalars()
            .all()
        )

    run_with_db(scenario)


def test_the_expected_delivery_count_is_not_checked_for_a_trickle_pos_source():
    import asyncio
    from datetime import UTC, datetime

    from apps.ingest.models import RegisterEvent, SourceSetting
    from apps.ingest.routes import record_pos_deliveries
    from apps.store_days.readiness import ingest_states, source_day_boundary_ready
    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        SourceSetting(
                            source_system="POS",
                            require_day_close=True,
                            expected_delivery_count=5,
                            delivery_mode="trickle",
                        ),
                        RegisterEvent(
                            id="close",
                            source_record_id="close",
                            source_format="rtlog",
                            store_id="S1",
                            business_date="2026-10-01",
                            register_id="R1",
                            event_time=datetime(2026, 10, 1, 23, tzinfo=UTC),
                            event_type="day_close",
                            transaction_number="999",
                        ),
                    ]
                )
                await record_pos_deliveries(
                    db, "file-1", [{"store_id": "S1", "business_date": "2026-10-01"}]
                )
                await db.commit()
                state = (await ingest_states(db, [("S1", "2026-10-01")]))[("S1", "2026-10-01")]
                assert state["day_close"]["expected_deliveries"] is None
                assert state["day_close"]["deliveries_complete"] is True
                assert "Waiting for POS deliveries" not in state["detail"]
                ready, _reason = source_day_boundary_ready(
                    state,
                    source_settings_by_name={
                        "POS": {
                            "require_day_close": True,
                            "expected_delivery_count": 5,
                            "delivery_mode": "trickle",
                        }
                    },
                    business_date="2026-10-01",
                    now=datetime(2026, 10, 2, tzinfo=UTC),
                )
                assert ready
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_a_store_with_no_pos_activity_is_not_held_for_a_pos_day_close():
    """An online-only day (no POS events, sales or control total) has no POS day to close."""
    view = with_day_close(COMPLETE, None, required=True, pos_transactions=0)
    assert view["state"] == "Complete"
    assert view["day_close"]["required"] is False
    assert "Day Close" not in view["detail"]


def test_a_pos_control_total_alone_still_requires_the_marker():
    view = with_day_close(COMPLETE, None, required=True, pos_control=True)
    assert view["state"] == INCOMPLETE


def test_an_expected_register_roster_requires_the_marker_without_activity():
    counts = {
        "events": 0,
        "markers": 0,
        "expected_register_ids": ["001"],
        "missing_register_ids": ["001"],
    }
    view = with_day_close(COMPLETE, counts, required=True)
    assert view["state"] == INCOMPLETE
    assert "001" in view["detail"]


def _missing_marker_state(store_id: str, business_date: str) -> dict:
    return {
        (store_id, business_date): {
            "state": INCOMPLETE,
            "day_close": {
                "required": True,
                "markers": 0,
                "markers_complete": False,
                "events": 3,
                "pos_transactions": 3,
            },
        }
    }


def test_a_missing_day_close_is_not_raised_while_the_store_is_still_trading():
    """Day Close arrives after trading ends; during the day its absence is not a finding."""
    import uuid
    from datetime import UTC, datetime

    from apps.controls.foundation.models import FoundationReference
    from apps.store_days.automation import sync_day_close_dependency_cases
    from apps.store_days.models import StoreDay
    from apps.store_days.tests.test_store_day_agent import run_with_db
    from models import Case
    from sqlalchemy import select

    async def scenario(db):
        db.add(
            FoundationReference(
                id=str(uuid.uuid4()),
                category="Store",
                code="S1",
                name="Store 1",
                active=True,
                attributes={"iana_timezone": "America/New_York"},
            )
        )
        day = StoreDay(
            id=str(uuid.uuid4()), store_id="S1", business_date="2026-12-14", status="Open"
        )
        db.add(day)
        await db.flush()
        state = _missing_marker_state("S1", "2026-12-14")

        # 23:30 in New York on the business date: still trading.
        trading = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)
        assert await sync_day_close_dependency_cases(db, [day], state, now=trading) == 0
        assert (await db.execute(select(Case))).scalars().all() == []

        # 00:30 the next day in New York: the business day has ended.
        ended = datetime(2026, 12, 15, 5, 30, tzinfo=UTC)
        assert await sync_day_close_dependency_cases(db, [day], state, now=ended) == 1
        case = (await db.execute(select(Case))).scalar_one()
        assert case.case_type == "Store Day Not Ready"

    run_with_db(scenario)


def test_without_a_store_timezone_the_day_is_treated_as_ending_last_on_earth():
    import uuid
    from datetime import UTC, datetime

    from apps.store_days.automation import sync_day_close_dependency_cases
    from apps.store_days.models import StoreDay
    from apps.store_days.tests.test_store_day_agent import run_with_db

    async def scenario(db):
        day = StoreDay(
            id=str(uuid.uuid4()), store_id="S9", business_date="2026-12-14", status="Open"
        )
        db.add(day)
        await db.flush()
        state = _missing_marker_state("S9", "2026-12-14")
        # The business date ends at 12:00 UTC the next day in UTC-12, the last zone to finish it.
        before = datetime(2026, 12, 15, 11, 59, tzinfo=UTC)
        after = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        assert await sync_day_close_dependency_cases(db, [day], state, now=before) == 0
        assert await sync_day_close_dependency_cases(db, [day], state, now=after) == 1

    run_with_db(scenario)


def test_a_case_raised_during_trading_is_withdrawn_as_premature():
    import uuid
    from datetime import UTC, datetime, timedelta

    from apps.audit.models import AuditEvent
    from apps.cases.models import Case
    from apps.cases.models import Exception as CaseException
    from apps.store_days.automation import sync_day_close_dependency_cases
    from apps.store_days.models import StoreDay
    from apps.store_days.tests.test_store_day_agent import run_with_db
    from sqlalchemy import select

    async def scenario(db):
        day = StoreDay(
            id=str(uuid.uuid4()), store_id="S1", business_date="2026-12-14", status="Open"
        )
        case_id = str(uuid.uuid4())
        db.add_all(
            [
                day,
                Case(
                    id=case_id,
                    case_number="ZA-20261214-EARLY",
                    case_type="Store Day Not Ready",
                    status="Open",
                    business_date=day.business_date,
                    store_id="S1",
                    investigation_status="Awaiting Dependency",
                    priority="High",
                    sla_due_at=datetime(2026, 12, 14, 7, tzinfo=UTC) + timedelta(hours=1),
                ),
                CaseException(
                    id=str(uuid.uuid4()),
                    case_id=case_id,
                    exception_type="STORE_DAY_NOT_READY",
                    exception_family="Store Day Readiness",
                    source_system="POS",
                    detection_origin="Store Day Readiness",
                    detection_rule_id="POS_DAY_CLOSE_REQUIRED",
                    exception_amount=0,
                    estimated_exposure=0,
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                    status="Awaiting Dependency",
                ),
            ]
        )
        await db.flush()
        mid_day = datetime(2026, 12, 14, 15, tzinfo=UTC)
        state = _missing_marker_state("S1", "2026-12-14")
        assert await sync_day_close_dependency_cases(db, [day], state, now=mid_day) == 1
        assert (await db.get(Case, case_id)).status == "Closed"
        event = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "STORE_DAY_DEPENDENCY_SATISFIED")
            )
        ).scalar_one()
        assert event.after_state["resolution"] == "business_day_in_progress"

    run_with_db(scenario)
