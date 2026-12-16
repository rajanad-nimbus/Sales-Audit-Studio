"""The store-day agent opens, totals and closes clean store days and leaves the exceptions."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from apps.agents.models import AgentSetting
from apps.ingest import auto_audit, reconciliation
from apps.ingest import service as ingest
from apps.ingest.common import LINEAGE
from apps.ingest.models import SourceSetting
from apps.ingest.routes import refresh_audit_errors
from apps.store_days import automation
from apps.store_days import routes as sd
from apps.store_days.closures import (
    ClosureRequestBody,
    ReopenRequest,
    close_store_day,
    reopen_store_day,
    request_store_day_closure,
)
from apps.system.models import SystemOption
from apps.system.options import AUTO_AUDIT_AFTER_IMPORT_KEY, AUTO_STORE_DAY_CLOSE_KEY
from apps.transactions.models import CanonicalTransaction
from fastapi import HTTPException
from models import AuditEvent, Base, Case, StoreDay, StoreDayClosureRequest
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DATE = (datetime.now(UTC).date() - timedelta(days=3)).isoformat()
FINANCE = {"user": "finance.user", "role": "finance"}


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def shopify_feed(store: str, *, reported_orders: int = 1, date: str = DATE) -> dict:
    """One Shopify order, and the day total Shopify reports for the store."""
    order = {
        "source_record_id": f"order-{store}-{date}",
        "record_type": "Order",
        "event_time": f"{date}T10:00:00+00:00",
        "store_id": store,
        "amount": "25.00",
        "currency": "USD",
        "order_id": f"1001-{store}-{date}",
        "payment_reference": f"pay-{store}-{date}",
    }
    total = {
        "source_record_id": f"SHOPEOD-{store}-{date}",
        "record_type": "DayTotal",
        "store_id": store,
        "business_date": date,
        "currency": "USD",
        "order_count": reported_orders,
        "order_total": str(25 * reported_orders),
    }
    return {"Shopify": [order, total]}


async def load(db, *feeds: dict, date: str = DATE) -> None:
    db.add(
        SourceSetting(
            source_system="Shopify",
            sync_frequency="daily",
            sync_time="00:00",
            sync_timezone="UTC",
        )
    )
    for number, feed in enumerate(feeds):
        for source, records in feed.items():
            await ingest.ingest(db, source, f"delivery-{number}-{source}", records)
    await reconciliation.reconcile(db, date)
    await db.commit()


async def day_of(db, store: str, date: str = DATE) -> StoreDay | None:
    return (
        await db.execute(
            select(StoreDay)
            .where(StoreDay.store_id == store, StoreDay.business_date == date)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def test_clean_store_days_open_total_and_close_without_a_person():
    async def scenario(db):
        await load(db, shopify_feed("S1"), shopify_feed("S2"))

        result = await automation.run_store_day_agent(db, DATE)

        assert result == {
            "opened": 2,
            "totaled": 2,
            "closed": 2,
            "needs_review": 0,
            "failed": 0,
            "automatic_close": True,
        }
        day = await day_of(db, "S1")
        assert (day.status, day.closed_by, day.audit_version) == ("Closed", automation.AGENT, 1)
        request = (
            await db.execute(
                select(StoreDayClosureRequest).where(StoreDayClosureRequest.store_day_id == day.id)
            )
        ).scalar_one()
        assert (request.status, request.reviewed_by) == ("Approved", automation.AGENT)
        events = (
            await db.execute(select(AuditEvent.event_type).where(AuditEvent.object_id == day.id))
        ).scalars()
        assert set(events) == {
            "STORE_DAY_OPENED",
            "STORE_DAY_RETOTALED",
            "STORE_DAY_RULE_EVALUATION",
            "STORE_DAY_CLOSED",
        }
        detail = await sd.get_store_day(
            "S1", DATE, db=db, user={"user": "finance", "role": "finance"}
        )
        assert [step["step"] for step in detail["agent_activity"]] == [
            "Store Day opened",
            "Audit rules evaluated",
            "Totals recalculated",
            "Operational close",
        ]
        close_step = detail["agent_activity"][-1]
        assert close_step["source_boundary"] == "Shopify Store Day cutoff reached at 00:00 UTC"
        assert close_step["audit_version"] == 1
        # Running again finds nothing left to do.
        again = await automation.run_store_day_agent(db, DATE)
        assert (again["opened"], again["totaled"], again["closed"]) == (0, 0, 0)

    run_with_db(scenario)


def test_store_day_detail_exposes_recorded_agent_rule_outcomes():
    async def scenario(db):
        day = StoreDay(id="day", store_id="S1", business_date=DATE, status="Auditing")
        db.add(day)
        db.add_all(
            [
                AuditEvent(
                    id="rule-evaluation",
                    event_type="STORE_DAY_RULE_EVALUATION",
                    actor="store-day-rules",
                    object_type="StoreDay",
                    object_id=day.id,
                    case_id=None,
                    action_description="Configured total rules evaluated for audit version 1",
                    after_state={
                        "audit_version": 1,
                        "rule_results": [
                            {
                                "rule_id": "cash-variance",
                                "name": "Cash declared total",
                                "total_name": "POS Cash",
                                "comparison": "ABS_GT",
                                "threshold": "1.00",
                                "threshold_currency": "USD",
                                "status": "Breach",
                                "dimensions": [
                                    {"dimension": "Store", "observed": "3.00", "breached": True}
                                ],
                            }
                        ],
                    },
                    created_at=datetime(2026, 10, 1, tzinfo=UTC),
                ),
                AuditEvent(
                    id="manual-retotal",
                    event_type="STORE_DAY_RETOTALED",
                    actor="finance.user",
                    object_type="StoreDay",
                    object_id=day.id,
                    case_id=None,
                    action_description="Finance manually recalculated totals",
                    after_state={"audit_version": 2, "reason": "Manual review"},
                ),
            ]
        )
        await db.flush()

        detail = await sd.get_store_day("S1", DATE, db=db, user=FINANCE)

        assert len(detail["agent_activity"]) == 1
        step = detail["agent_activity"][0]
        assert step["step"] == "Audit rule: Cash declared total"
        assert step["outcome"] == "Breach"
        assert step["audit_version"] == 1
        assert step["total_name"] == "POS Cash"
        assert step["comparison"] == "ABS_GT"
        assert step["threshold"] == "1.00"
        assert step["dimensions"] == [{"dimension": "Store", "observed": "3.00", "breached": True}]

    run_with_db(scenario)


def test_store_day_agent_closes_with_open_reconciliation_case_for_follow_up():
    async def scenario(db):
        await load(db, shopify_feed("S1"))
        db.add(
            Case(
                id="open-reconciliation-case",
                case_number="CASE-OPEN-RECON",
                case_type="Bank Deposit Variance",
                business_date=DATE,
                store_id="S1",
                status="Open",
            )
        )
        db.add(
            DBException(
                id="open-reconciliation-error",
                case_id="open-reconciliation-case",
                exception_type="BANK_VARIANCE",
                exception_family="Bank Reconciliation",
                source_system="Bank",
                detection_origin="Reconciliation",
                detection_rule_id="BANK_VARIANCE",
                exception_amount=Decimal("25.00"),
                estimated_exposure=Decimal("25.00"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
            )
        )
        await db.commit()

        result = await automation.run_store_day_agent(db, DATE)

        assert result["closed"] == 1
        day = await day_of(db, "S1")
        assert day.status == "Closed"
        assert (await db.get(Case, "open-reconciliation-case")).status == "Open"
        assert (await db.get(DBException, "open-reconciliation-error")).status == "Open"

    run_with_db(scenario)


def test_online_zero_sale_day_is_totaled_and_closed_after_its_cutoff():
    async def scenario(db):
        from apps.controls.foundation.models import FoundationReference

        day = StoreDay(
            id="empty-online-day",
            store_id="S1",
            business_date=DATE,
            status="Open",
        )
        db.add_all(
            [
                day,
                SourceSetting(
                    source_system="Shopify",
                    enabled=True,
                    store_day_cutoff_time="00:00",
                    store_day_cutoff_timezone="UTC",
                ),
                FoundationReference(
                    id="online-store-reference",
                    category="Store",
                    code="S1",
                    name="Online store",
                    attributes={"online_store": True, "sales_audit_imports": ["OMS"]},
                ),
            ]
        )
        await db.commit()

        result = await automation.run_store_day_agent(db, DATE, store_ids={"S1"})

        current = await day_of(db, "S1")
        assert result["totaled"] == 1
        assert result["closed"] == 1
        assert (current.status, current.audit_version) == ("Closed", 1)
        close_event = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "STORE_DAY_CLOSED",
                    AuditEvent.object_id == current.id,
                )
            )
        ).scalar_one()
        assert "Shopify Store Day cutoff reached" in close_event.after_state["source_boundary"]

    run_with_db(scenario)


def test_pos_zero_sale_day_is_totaled_and_closed_after_required_dclose():
    async def scenario(db):
        from apps.ingest.models import RegisterEvent
        from apps.ingest.pos_formats.standard import DAY_CLOSE

        day = StoreDay(
            id="empty-pos-day",
            store_id="S1",
            business_date=DATE,
            status="Open",
        )
        db.add_all(
            [
                day,
                SourceSetting(source_system="POS", require_day_close=True),
                RegisterEvent(
                    id="empty-pos-dclose",
                    source_record_id="empty-pos-dclose",
                    source_format="RTLOG",
                    store_id="S1",
                    business_date=DATE,
                    register_id="R1",
                    event_time=datetime.combine(date.fromisoformat(DATE), datetime.min.time(), UTC),
                    event_type=DAY_CLOSE,
                    transaction_number="999",
                ),
            ]
        )
        await db.commit()

        result = await automation.run_store_day_agent(db, DATE, store_ids={"S1"})

        current = await day_of(db, "S1")
        assert result["totaled"] == 1
        assert result["closed"] == 1
        assert (current.status, current.audit_version) == ("Closed", 1)

    run_with_db(scenario)


def test_configured_register_without_dclose_keeps_store_day_open():
    async def scenario(db):
        from apps.controls.foundation.models import FoundationReference
        from apps.ingest.models import RegisterEvent
        from apps.ingest.pos_formats.standard import DAY_CLOSE

        day = StoreDay(
            id="missing-register-close",
            store_id="S1",
            business_date=DATE,
            status="Open",
        )
        db.add_all(
            [
                day,
                SourceSetting(source_system="POS", require_day_close=False),
                FoundationReference(
                    id="store-s1",
                    category="Store",
                    code="S1",
                    name="Store S1",
                    active=True,
                    attributes={"expected_pos_registers": ["R1", "R2"]},
                ),
                RegisterEvent(
                    id="r1-close",
                    source_record_id="r1-close",
                    source_format="RTLOG",
                    store_id="S1",
                    business_date=DATE,
                    register_id="R1",
                    event_time=datetime.combine(date.fromisoformat(DATE), datetime.min.time(), UTC),
                    event_type=DAY_CLOSE,
                    transaction_number="999",
                ),
            ]
        )
        await db.commit()

        result = await automation.run_store_day_agent(db, DATE, store_ids={"S1"})

        current = await day_of(db, "S1")
        assert current.status != "Closed"
        assert result["closed"] == 0
        assert result["needs_review"] == 1
        detail = await sd.get_store_day("S1", DATE, db=db, user=FINANCE)
        review_step = detail["agent_activity"][-1]
        assert review_step["step"] == "Agent review"
        assert review_step["outcome"] == "Awaiting source boundary"
        assert "R2" in review_step["source_boundary"]
        await automation.run_store_day_agent(db, DATE, store_ids={"S1"})
        review_events = (
            await db.execute(
                select(AuditEvent.id).where(
                    AuditEvent.event_type == "STORE_DAY_AGENT_REVIEW_REQUIRED",
                    AuditEvent.object_id == current.id,
                )
            )
        ).scalars()
        assert len(list(review_events)) == 1

    run_with_db(scenario)


def test_close_blocker_lists_the_unreported_expected_register():
    async def scenario(db):
        from apps.controls.foundation.models import FoundationReference
        from apps.ingest.models import RegisterEvent
        from apps.ingest.pos_formats.standard import DAY_CLOSE

        db.add_all(
            [
                StoreDay(
                    id="missing-register-close",
                    store_id="S1",
                    business_date=DATE,
                    status="Open",
                ),
                SourceSetting(source_system="POS", require_day_close=False),
                FoundationReference(
                    id="store-s1",
                    category="Store",
                    code="S1",
                    name="Store S1",
                    active=True,
                    attributes={"expected_pos_registers": ["R1", "R2"]},
                ),
                RegisterEvent(
                    id="r1-close",
                    source_record_id="r1-close",
                    source_format="RTLOG",
                    store_id="S1",
                    business_date=DATE,
                    register_id="R1",
                    event_time=datetime.combine(date.fromisoformat(DATE), datetime.min.time(), UTC),
                    event_type=DAY_CLOSE,
                    transaction_number="999",
                ),
            ]
        )
        await db.commit()

        result = await automation.run_store_day_agent(db, DATE, store_ids={"S1"})
        current = await day_of(db, "S1")
        current_readiness = (await sd.get_store_day("S1", DATE, db=db, user=FINANCE))["readiness"]

        assert current.status != "Closed"
        assert result["closed"] == 0
        assert current_readiness["source_boundary"]["detail"] == (
            "Waiting for POS Day Close from registers: R2"
        )

    run_with_db(scenario)


def test_source_mismatch_does_not_block_operational_close():
    async def scenario(db):
        # Shopify reports two orders for S2 but only one arrived.
        await load(db, shopify_feed("S1"), shopify_feed("S2", reported_orders=2))

        result = await automation.run_store_day_agent(db, DATE)

        assert (result["closed"], result["needs_review"]) == (2, 0)
        assert (await day_of(db, "S1")).status == "Closed"
        disputed = await day_of(db, "S2")
        assert disputed.status == "Closed" and disputed.audit_version == 1
        assert await db.scalar(select(Case.id).where(Case.store_id == "S2"))

    run_with_db(scenario)


def test_auditor_can_rerun_sales_reconciliation_on_a_closed_day_without_reopening_it():
    async def scenario(db):
        # Sales audit's post-close exception flow must remain available to the auditor.
        await load(db, shopify_feed("S2", reported_orders=2))
        await automation.run_store_day_agent(db, DATE)
        day = await day_of(db, "S2")
        assert day.status == "Closed"
        original_case = await db.scalar(select(Case.id).where(Case.store_id == "S2"))
        assert original_case is not None

        result = await refresh_audit_errors(
            DATE,
            "S2",
            db=db,
            user={"user": "sales.auditor", "role": "analyst"},
        )

        assert "transactions_examined" in result
        assert (await db.get(Case, original_case)).status == "Open"
        assert (await day_of(db, "S2")).status == "Closed"

    run_with_db(scenario)


def test_automatic_close_can_be_turned_off_and_totals_are_still_prepared():
    async def scenario(db):
        db.add(
            SystemOption(key=AUTO_STORE_DAY_CLOSE_KEY, value="false", updated_at=datetime.now(UTC))
        )
        await load(db, shopify_feed("S1"))

        result = await automation.run_store_day_agent(db, DATE)

        assert (result["opened"], result["totaled"], result["closed"]) == (1, 1, 0)
        assert result["automatic_close"] is False
        day = await day_of(db, "S1")
        assert day.status == "Auditing"

    run_with_db(scenario)


def test_manual_auditor_review_and_independent_finance_close_when_auto_close_is_off():
    async def scenario(db):
        db.add(
            SystemOption(key=AUTO_STORE_DAY_CLOSE_KEY, value="false", updated_at=datetime.now(UTC))
        )
        await load(db, shopify_feed("S1"))

        result = await automation.run_store_day_agent(db, DATE)
        day = await day_of(db, "S1")
        assert result["closed"] == 0 and result["automatic_close"] is False
        assert day.status == "Auditing"

        finance_requester = {"user": "finance.requester", "role": "finance"}
        finance_approver = {"user": "finance.approver", "role": "finance"}
        request = await request_store_day_closure(
            "S1",
            DATE,
            ClosureRequestBody(evidence_basis="Matched control totals and reviewed audit"),
            db,
            finance_requester,
        )
        assert request["status"] == "Pending"
        with pytest.raises(HTTPException) as same_actor:
            await close_store_day("S1", DATE, db, finance_requester)
        assert same_actor.value.status_code == 403
        closed = await close_store_day("S1", DATE, db, finance_approver)
        assert closed["status"] == "Closed"
        assert closed["closed_by"] == finance_approver["user"]

        day = await day_of(db, "S1")
        assert (day.closed_by, day.status) == (
            finance_approver["user"],
            "Closed",
        )
        request_row = (
            await db.execute(
                select(StoreDayClosureRequest).where(StoreDayClosureRequest.store_day_id == day.id)
            )
        ).scalar_one()
        assert (request_row.requested_by, request_row.reviewed_by, request_row.status) == (
            finance_requester["user"],
            finance_approver["user"],
            "Approved",
        )

    run_with_db(scenario)


def test_a_day_a_person_reopened_is_not_closed_again_by_the_agent():
    async def scenario(db):
        await load(db, shopify_feed("S1"))
        await automation.run_store_day_agent(db, DATE)
        await reopen_store_day("S1", DATE, ReopenRequest(rationale="Late refund"), db, FINANCE)

        result = await automation.run_store_day_agent(db, DATE)

        assert result["closed"] == 0
        assert (await day_of(db, "S1")).status == "Reopened"

    run_with_db(scenario)


def test_configured_online_cutoff_can_close_today_and_empty_day_is_not_totaled():
    async def scenario(db):
        today = datetime.now(UTC).date().isoformat()
        await load(db, shopify_feed("S1", date=today), date=today)
        db.add(StoreDay(id="empty", store_id="S9", business_date=DATE, status="Open"))
        await db.commit()

        result = await automation.run_store_day_agent(db, today)

        assert (result["opened"], result["totaled"], result["closed"]) == (1, 1, 1)
        assert (await day_of(db, "S1", today)).status == "Closed"
        assert (await day_of(db, "S9")).audit_version == 0

    run_with_db(scenario)


def test_a_manual_retotal_still_works_and_stale_days_are_retotaled_by_the_agent():
    async def scenario(db):
        db.add(
            SystemOption(key=AUTO_STORE_DAY_CLOSE_KEY, value="false", updated_at=datetime.now(UTC))
        )
        await load(db, shopify_feed("S1"))
        await automation.run_store_day_agent(db, DATE)
        manual = await sd.retotal_store_day(
            "S1",
            DATE,
            db,
            FINANCE,
            reason="Late source feed arrived",
        )
        assert manual["store_day"]["audit_version"] == 2
        manual_event = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "STORE_DAY_RETOTALED",
                    AuditEvent.actor == FINANCE["user"],
                )
            )
        ).scalar_one()
        assert manual_event.after_state["reason"] == "Late source feed arrived"

        day = await day_of(db, "S1")
        day.totals_stale = True
        await db.commit()
        result = await automation.run_store_day_agent(db, DATE)

        assert result["totaled"] == 1
        day = await day_of(db, "S1")
        assert (day.audit_version, day.totals_stale) == (3, False)
        retotal_events = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "STORE_DAY_RETOTALED",
                    AuditEvent.actor == automation.AGENT,
                )
            )
        ).scalars()
        agent_event = next(
            event for event in retotal_events if event.after_state.get("audit_version") == 3
        )
        assert agent_event.after_state["reason"] == (
            "Automated Store Day processing found totals missing or stale."
        )

    run_with_db(scenario)


def test_an_import_audit_settles_before_downstream_reconciliation(monkeypatch):
    phases = []
    statuses_at_reconciliation = []
    reconcile = reconciliation.reconcile
    run_agent = automation.run_store_day_agent

    async def track_reconcile(db, *args, **kwargs):
        phases.append("reconciliation")
        statuses_at_reconciliation.extend(
            (await db.execute(select(StoreDay.status))).scalars().all()
        )
        return await reconcile(db, *args, **kwargs)

    async def track_store_day_agent(*args, **kwargs):
        phases.append("store-day-close")
        return await run_agent(*args, **kwargs)

    monkeypatch.setattr(reconciliation, "reconcile", track_reconcile)
    monkeypatch.setattr(automation, "run_store_day_agent", track_store_day_agent)

    async def scenario(db):
        # This test verifies import/close/reconciliation ordering. Keep the optional
        # model-backed case investigation out of this deterministic lifecycle test.
        db.add(AgentSetting(key="auto_investigate", value={"v": False}, updated_by="test"))
        db.add(
            SystemOption(
                key=AUTO_AUDIT_AFTER_IMPORT_KEY, value="true", updated_at=datetime.now(UTC)
            )
        )
        db.add(
            SourceSetting(
                source_system="Shopify",
                sync_frequency="daily",
                sync_time="00:00",
                sync_timezone="UTC",
            )
        )
        feed = shopify_feed("S1", reported_orders=2)
        await ingest.ingest(db, "Shopify", "shopify", feed["Shopify"])
        await db.commit()

        outcome = await auto_audit.reconcile_after_import(db, "Shopify", feed["Shopify"])

        assert outcome["runs"][0]["case_investigation"]["enabled"] is False
        assert outcome["runs"][0]["store_days"]["closed"] == 1
        day = await day_of(db, "S1")
        assert day.status == "Closed"
        assert await db.scalar(select(Case.id).where(Case.store_id == "S1"))
        assert phases == ["store-day-close", "reconciliation"]
        assert statuses_at_reconciliation == ["Closed"]

    run_with_db(scenario)


def test_closing_a_day_opens_the_next_one():
    async def scenario(db):
        await load(db, shopify_feed("S1"))
        await automation.run_store_day_agent(db, DATE)
        assert (await day_of(db, "S1")).status == "Closed"
        following = (date.fromisoformat(DATE) + timedelta(days=1)).isoformat()
        # A past day with no data stays unopened; today's day always opens.
        assert await day_of(db, "S1", following) is None
        yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
        assert await automation.open_following_day(db, "S1", yesterday) is True
        assert (await day_of(db, "S1", datetime.now(UTC).date().isoformat())).status == "Open"
        assert await automation.open_following_day(db, "S1", yesterday) is False

    run_with_db(scenario)


def test_worked_in_order_option_prevents_automatic_following_day_open():
    async def scenario(db):
        db.add_all(
            [
                StoreDay(id="older", store_id="S1", business_date="2026-11-27", status="Open"),
                SystemOption(
                    key="store_days_worked_in_order", value="true", updated_at=datetime.now(UTC)
                ),
            ]
        )
        await db.commit()
        today = datetime.now(UTC).date().isoformat()
        yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()

        assert await automation.open_following_day(db, "S1", yesterday) is False
        assert await day_of(db, "S1", today) is None

        older = await day_of(db, "S1", "2026-11-27")
        older.status = "Closed"
        await db.commit()
        assert await automation.open_following_day(db, "S1", yesterday) is True
        assert (await day_of(db, "S1", today)).status == "Open"

    run_with_db(scenario)


def test_the_attention_view_summarises_how_a_business_date_closed():
    async def scenario(db):
        await load(db, shopify_feed("S1"), shopify_feed("S2", reported_orders=2))
        await automation.run_store_day_agent(db, DATE)

        view = await sd.store_days_needing_attention(
            business_date=DATE,
            stuck_after_days=1,
            limit=200,
            db=db,
            user=FINANCE,
            late_page=1,
            late_page_size=100,
            format="json",
            queue="late",
        )

        assert view["close_summary"] == {
            "closed_automatically": 2,
            "closed_by_person": 0,
            "open": 0,
            "not_opened": 0,
        }
        assert view["stuck_store_days"] == []

    run_with_db(scenario)


def test_the_agent_configuration_lists_the_store_day_agent_and_its_close_setting():
    from apps.agents.agent_settings import defaults
    from apps.agents.routes import AGENT_ACTORS, agent_registry

    on = next(a for a in agent_registry(defaults()) if a["actor"] == automation.AGENT)
    off = next(a for a in agent_registry(defaults(), False) if a["actor"] == automation.AGENT)

    assert automation.AGENT in AGENT_ACTORS
    assert any("close" in line.lower() for line in on["can"])
    assert not any("close" in line for line in off["can"])
    assert off["limits"]["automatic close"] == "Off"


def pos_sale(rid: str, amount: str = "113.00", number: str = "1001") -> dict:
    return {
        "source_record_id": rid,
        "event_time": f"{DATE}T10:00:00+00:00",
        "record_type": "Sale",
        "amount": amount,
        "store_id": "S1",
        "register_id": "R1",
        "transaction_number": number,
        "tender_type": "Cash",
        "payment_reference": "PAY-1",
        "lines": [
            {"item_code": "SKU-1", "quantity": "1", "unit_price": amount, "tax_amount": "0.00"}
        ],
        "tenders": [{"tender_type": "Cash", "amount": amount}],
    }


def test_exact_duplicate_copy_is_safely_resolved_before_operational_close():
    async def scenario(db):
        original = pos_sale("A", amount="103.00")
        copy = pos_sale("B", amount="103.00")
        for transaction in (original, copy):
            transaction["lines"][0]["unit_price"] = "113.00"
            transaction["discounts"] = [{"kind": "Promotion", "code": "PROMO-A", "amount": "10.00"}]
            transaction["tenders"][0]["amount"] = "103.00"
        await load(db, {"POS": [original, copy]})
        assert (await db.execute(select(Case))).scalars().all()

        await automation.run_store_day_agent(db, DATE)

        cases = (await db.execute(select(Case))).scalars().all()
        assert [c.status for c in cases] == ["Closed"]
        from models import CanonicalTransaction

        dispositions = sorted(
            (await db.execute(select(CanonicalTransaction.disposition))).scalars().all()
        )
        assert dispositions.count("Duplicate") == 1

    run_with_db(scenario)


def test_duplicate_agent_preserves_sales_with_different_payment_facts():
    async def scenario(db):
        other = pos_sale("B")
        other["payment_reference"] = "PAY-2"
        await load(db, {"POS": [pos_sale("A"), other]})

        await automation.run_store_day_agent(db, DATE)

        statuses = [c.status for c in (await db.execute(select(Case))).scalars().all()]
        assert statuses == ["Closed"]

    run_with_db(scenario)


def test_duplicate_agent_keeps_different_coupon_codes_for_human_review():
    async def scenario(db):
        original = pos_sale("A", amount="103.00")
        copy = pos_sale("B", amount="103.00")
        for transaction, code in ((original, "PROMO-A"), (copy, "PROMO-B")):
            transaction["lines"][0]["unit_price"] = "113.00"
            transaction["discounts"] = [{"kind": "Promotion", "code": code, "amount": "10.00"}]
            transaction["tenders"][0]["amount"] = "103.00"
        await load(db, {"POS": [original, copy]})

        await automation.run_store_day_agent(db, DATE)

        cases = (await db.execute(select(Case))).scalars().all()
        assert cases and all(case.status != "Closed" for case in cases)
        dispositions = sorted(
            (await db.execute(select(CanonicalTransaction.disposition))).scalars().all()
        )
        assert len(dispositions) == 2
        assert "Duplicate" not in dispositions
        assert (
            not (
                await db.execute(
                    select(AuditEvent.id).where(AuditEvent.event_type == "DUPLICATE_SALE_EXCLUDED")
                )
            )
            .scalars()
            .first()
        )

    run_with_db(scenario)


def test_duplicate_agent_keeps_sales_with_missing_detail_for_human_review():
    async def scenario(db):
        original = pos_sale("A")
        copy = pos_sale("B")
        for transaction in (original, copy):
            transaction.pop("lines")
            transaction.pop("tenders")
        await load(db, {"POS": [original, copy]})

        await automation.run_store_day_agent(db, DATE)

        cases = (await db.execute(select(Case))).scalars().all()
        assert cases and all(case.status != "Closed" for case in cases)
        assert (
            not (
                await db.execute(
                    select(AuditEvent.id).where(AuditEvent.event_type == "DUPLICATE_SALE_EXCLUDED")
                )
            )
            .scalars()
            .first()
        )

    run_with_db(scenario)


def test_a_duplicate_that_differs_from_the_original_is_left_for_a_person():
    async def scenario(db):
        await load(db, {"POS": [pos_sale("A"), pos_sale("B", amount="99.00")]})

        await automation.run_store_day_agent(db, DATE)

        statuses = [c.status for c in (await db.execute(select(Case))).scalars().all()]
        assert statuses and "Closed" not in statuses

    run_with_db(scenario)


def test_scheduler_runs_case_deadline_escalations_even_when_auto_investigation_is_off(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        reconciliation_calls = []
        escalation_calls = []

        async def reconcile(*_args, **_kwargs):
            reconciliation_calls.append(True)
            return {}

        async def store_day_agent(*_args, **_kwargs):
            return {"opened": 0, "totaled": 0, "closed": 0, "needs_review": 0, "failed": 0}

        async def closed_scope(*_args, **_kwargs):
            return {"S1"}

        async def settings(_db):
            return {"auto_investigate": False}

        async def escalate(_db):
            escalation_calls.append(True)
            return 2

        monkeypatch.setattr(automation.reconciliation, "reconcile", reconcile)
        monkeypatch.setattr(automation, "run_store_day_agent", store_day_agent)
        monkeypatch.setattr(automation, "closed_store_ids_for_date", closed_scope)
        monkeypatch.setattr("apps.agents.agent_settings.load", settings)
        monkeypatch.setattr(
            "apps.agents.investigation_service.escalate_overdue_refund_evidence", escalate
        )
        try:
            result = await automation.sweep_once(sessions)
        finally:
            await engine.dispose()
        assert len(reconciliation_calls) == 2
        assert len(escalation_calls) == 1
        assert result["case_escalations"] == 2

    asyncio.run(run())


def test_scheduler_defers_sales_reconciliation_but_keeps_bank_retry_independent(monkeypatch):
    reconciliation_calls = []
    bank_calls = []

    async def no_close(*_args, **_kwargs):
        return {"opened": 0, "totaled": 0, "closed": 0, "needs_review": 0, "failed": 0}

    async def no_closed_stores(*_args, **_kwargs):
        return set()

    async def reconcile(*_args, **_kwargs):
        reconciliation_calls.append(True)
        return {}

    async def bank_retry(*_args, **_kwargs):
        bank_calls.append(True)
        return {"settlement_dates_checked": 0, "runs": []}

    async def settings(_db):
        return {"auto_investigate": False}

    async def escalate(_db):
        return 0

    monkeypatch.setattr(automation, "run_store_day_agent", no_close)
    monkeypatch.setattr(automation, "closed_store_ids_for_date", no_closed_stores)
    monkeypatch.setattr(automation.reconciliation, "reconcile", reconcile)
    monkeypatch.setattr(automation, "reconcile_recent_bank_settlements", bank_retry)
    monkeypatch.setattr("apps.agents.agent_settings.load", settings)
    monkeypatch.setattr(
        "apps.agents.investigation_service.escalate_overdue_refund_evidence", escalate
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            result = await automation.sweep_once(sessions)
            assert result["reconciliation"]["deferred"] is True
            assert result["bank_settlement_reconciliation"]["settlement_dates_checked"] == 0
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert reconciliation_calls == []
    assert bank_calls == [True]


def test_scheduled_reconciliation_retries_recent_bank_settlements_without_store_day_close(
    monkeypatch,
):
    async def scenario(db):
        today = date(2026, 10, 10)
        timestamp = datetime(2026, 10, 10, 12, tzinfo=UTC)
        db.add_all(
            [
                CanonicalTransaction(
                    id="processor-recent",
                    business_date="2026-10-01",
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date="2026-10-04",
                    transaction_type="Capture",
                    source_lineage=LINEAGE["Processor"],
                    signed_amount=100,
                    store_id="S1",
                    channel_id="online",
                ),
                CanonicalTransaction(
                    id="bank-recent",
                    business_date="2026-10-11",
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date="2026-10-10",
                    transaction_type="Deposit",
                    source_lineage=LINEAGE["Bank"],
                    signed_amount=100,
                    store_id="S2",
                    channel_id="bank",
                ),
                CanonicalTransaction(
                    id="processor-old",
                    business_date="2026-09-20",
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date="2026-10-03",
                    transaction_type="Capture",
                    source_lineage=LINEAGE["Processor"],
                    signed_amount=100,
                    store_id="S3",
                    channel_id="online",
                ),
            ]
        )
        await db.flush()
        calls = []

        async def reconcile(_db, settlement_date, *, store_ids=None):
            calls.append((settlement_date, set(store_ids or ())))
            if settlement_date == "2026-10-04":
                raise RuntimeError("temporary settlement service failure")
            return {
                "settlement_date": settlement_date,
                "exceptions": {},
                "cases_created": 0,
            }

        monkeypatch.setattr(automation.reconciliation, "reconcile_bank_settlements", reconcile)
        monkeypatch.setattr(automation, "BANK_SETTLEMENT_RECHECK_DAYS", 7)

        result = await automation.reconcile_recent_bank_settlements(db, today)

        assert calls == [("2026-10-04", {"S1"}), ("2026-10-10", {"S2"})]
        assert result["settlement_dates_checked"] == 2
        assert result["runs"] == [
            {"settlement_date": "2026-10-04", "failed": 1},
            {
                "settlement_date": "2026-10-10",
                "exceptions": {},
                "cases_created": 0,
                "case_investigation": {
                    "enabled": True,
                    "new_cases_investigated": 0,
                    "new_cases_failed": 0,
                },
                "store_ids": ["S2"],
            },
        ]
        assert not (await db.execute(select(StoreDay))).scalars().all()

    run_with_db(scenario)
