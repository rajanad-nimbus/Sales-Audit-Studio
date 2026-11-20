"""Derived readiness, variance tolerances and explanations, and reopen and period guards."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.audit.error_routes import override_exception_record, patterns
from apps.ingest.service import ingest
from apps.store_days import variances
from apps.store_days.closures import ReopenRequest, close_store_day, reopen_store_day
from apps.store_days.periods import PeriodCloseBody, close_period
from apps.store_days.readiness import readiness
from apps.store_days.routes import (
    get_store_day,
    list_store_days,
    store_day_status_history_overview,
    store_day_summary,
    store_days_needing_attention,
)
from apps.store_days.service import comparison_blockers
from apps.store_days.variance_routes import ExplanationBody, ToleranceBody, create_tolerance
from apps.store_days.variance_routes import explain_variance as explain
from apps.transactions.models import CanonicalTransaction
from fastapi import HTTPException, Response
from integrations.ontology.nimbus import audit
from models import (
    AuditEvent,
    AuditTotal,
    Base,
    BatchRun,
    Case,
    ExportBatch,
    ExportDestination,
    ExportItem,
    FoundationReference,
    RegisterEvent,
    SalesAuditErrorDefinition,
    SourceRecord,
    StoreDay,
    StoreDayClosureRequest,
    VarianceTolerance,
)
from models import Exception as ExceptionRow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance.user"}
TODAY = datetime.now(UTC).date()
DATE = (TODAY - timedelta(days=10)).isoformat()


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


def rule(total=None, trait=None, within="0", case="0", rule_id="r"):
    return VarianceTolerance(
        id=rule_id,
        total_name=total,
        location_trait=trait,
        within_amount=Decimal(within),
        case_amount=Decimal(case),
        active=True,
    )


def test_the_most_specific_tolerance_wins_and_sets_the_outcome():
    rules = [
        rule(within="1", case="50", rule_id="all"),
        rule(total="POS Control Declared", within="5", case="20", rule_id="total"),
        rule(total="POS Control Declared", trait="Outlet", within="10", case="100", rule_id="group"),
    ]
    outlet = variances.tolerance_for(rules, "POS Control Declared", {"Outlet"})
    assert outlet.rule_id == "group"
    assert variances.tolerance_for(rules, "POS Control Declared", set()).rule_id == "total"
    assert variances.tolerance_for(rules, "Other", {"Outlet"}).rule_id == "all"
    assert variances.tolerance_for([], "Other", set()) == variances.NO_TOLERANCE

    assert variances.outcome(Decimal("0"), outlet) == variances.BALANCED
    assert variances.outcome(Decimal("-10"), outlet) == variances.WITHIN
    assert variances.outcome(Decimal("10.01"), outlet) == variances.NEEDS_REASON
    assert variances.outcome(Decimal("100.01"), outlet) == variances.NEEDS_CASE
    # With no rule every cent needs a case, as before tolerances existed.
    assert variances.outcome(Decimal("0.01"), variances.NO_TOLERANCE) == variances.NEEDS_CASE


def test_late_bank_settlement_variance_does_not_block_store_day_close():
    day = StoreDay(
        id="day",
        store_id="S1",
        business_date=DATE,
        status="Auditing",
        audit_version=1,
        totals_stale=False,
    )
    totals = [
        AuditTotal(
            id="bank",
            store_day_id="day",
            audit_version=1,
            total_name="Processor to Bank Variance",
            level="Store",
            calculated_amount=Decimal("100"),
            declared_amount=Decimal("0"),
            variance_amount=Decimal("100"),
            currency="USD",
        ),
        AuditTotal(
            id="gl",
            store_day_id="day",
            audit_version=1,
            total_name="POS Control Declared",
            level="Store",
            calculated_amount=Decimal("100"),
            declared_amount=Decimal("100"),
            variance_amount=Decimal("0"),
            currency="USD",
        ),
    ]

    assert comparison_blockers(day, totals, unresolved_ids={"bank"}) == []


async def totaled_day(db, *, variance="3", status="Auditing", version=1) -> StoreDay:
    """A totaled store day whose POS source-control comparison carries a variance."""
    db.add_all(
        [
            FoundationReference(
                id="ref-S1",
                category="Store",
                code="S1",
                name="S1",
                active=True,
                attributes={"location_traits": ["Outlet"]},
            ),
            StoreDay(
                id="day",
                store_id="S1",
                business_date=DATE,
                status=status,
                audit_version=version,
                totals_stale=False,
            ),
        ]
    )
    for name, amount in (("Processor to Bank Variance", "0"), ("POS Control Declared", variance)):
        db.add(
            AuditTotal(
                id=f"{name}-{version}",
                store_day_id="day",
                audit_version=version,
                total_name=name,
                level="Store",
                calculated_amount=Decimal("100"),
                declared_amount=Decimal("100") - Decimal(amount),
                variance_amount=Decimal(amount),
                currency="USD",
            )
        )
    await db.commit()
    return await db.get(StoreDay, "day")


async def request_closure(db):
    db.add(
        StoreDayClosureRequest(
            id="req", store_day_id="day", requested_by="auditor", evidence_basis="ok"
        )
    )
    await db.commit()


def test_a_variance_remains_open_for_follow_up_but_does_not_block_operational_close():
    async def scenario(db):
        await totaled_day(db)
        await create_tolerance(
            ToleranceBody(total_name="POS Control Declared", within_amount="1", case_amount="10"),
            db,
            FINANCE,
        )
        await ingest(db, "POS", "d1", [sale("a")])  # complete data: a processed control total
        db.add(manifest("Processed"))
        (await db.get(StoreDay, "day")).totals_stale = False
        await db.commit()
        await request_closure(db)  # after the delivery, which would have superseded it

        detail = await get_store_day("S1", DATE, db=db, user=FINANCE)
        row = next(t for t in detail["totals"] if t["name"] == "POS Control Declared")
        assert row["outcome"] == "Needs reason" and not row["resolved"]
        assert "unresolved reconciliation variance" in detail["close_blockers"]
        assert detail["readiness"]["audit"]["unexplained_variances"] == 1

        closed = await close_store_day("S1", DATE, db, FINANCE)
        assert closed["status"] == "Closed"
        assert row["outcome"] == "Needs reason" and not row["resolved"]

    run_with_db(scenario)


def test_a_variance_above_the_case_threshold_needs_a_case_or_correction():
    async def scenario(db):
        await totaled_day(db, variance="30")
        await create_tolerance(
            ToleranceBody(location_trait="Outlet", within_amount="1", case_amount="10"),
            db,
            FINANCE,
        )
        body = ExplanationBody(total_id="POS Control Declared-1", reason="POS control mismatch")
        with pytest.raises(HTTPException) as no_case:
            await explain("S1", DATE, body, db, FINANCE)
        assert no_case.value.status_code == 422

        db.add(
            Case(
                id="case-other",
                case_number="C-2",
                case_type="GL",
                business_date="2020-01-01",
                store_id="S1",
            )
        )
        await db.commit()
        with pytest.raises(HTTPException) as wrong_day:
            await explain(
                "S1", DATE, body.model_copy(update={"case_id": "case-other"}), db, FINANCE
            )
        assert wrong_day.value.status_code == 422

        db.add(
            Case(id="case", case_number="C-1", case_type="GL", business_date=DATE, store_id="S1")
        )
        await db.commit()
        made = await explain("S1", DATE, body.model_copy(update={"case_id": "case"}), db, FINANCE)
        assert made["outcome"] == "Needs case" and made["case_id"] == "case"

    run_with_db(scenario)


def test_an_explanation_survives_a_retotal_only_while_the_variance_is_unchanged():
    async def scenario(db):
        day = await totaled_day(db)
        db.add(rule(within="1", case="10"))
        await db.commit()
        await explain(
            "S1",
            DATE,
            ExplanationBody(total_id="POS Control Declared-1", reason="Rounding"),
            db,
            FINANCE,
        )
        same = AuditTotal(
            id="same",
            store_day_id="day",
            audit_version=2,
            total_name="POS Control Declared",
            level="Store",
            calculated_amount=Decimal("100"),
            variance_amount=Decimal("3"),
        )
        moved = AuditTotal(
            id="moved",
            store_day_id="day",
            audit_version=2,
            total_name="POS Control Declared",
            level="Store",
            calculated_amount=Decimal("100"),
            variance_amount=Decimal("4"),
        )
        result = await variances.evaluate(db, day, [same, moved])
        assert result["same"]["resolved"] and not result["moved"]["resolved"]

    run_with_db(scenario)


def test_reopen_is_refused_in_a_closed_period_and_recorded_when_allowed():
    async def scenario(db):
        await totaled_day(db, variance="0", status="Closed")
        day = await db.get(StoreDay, "day")
        day.closed_by = "closer"
        day.closed_at = datetime.now(UTC) - timedelta(days=1)
        db.add(manifest("Processed"))
        db.add(
            AuditEvent(
                id="period-close-source-recon",
                event_type="RECONCILIATION_RUN_COMPLETED",
                actor="reconciliation-engine",
                object_type="ReconciliationRun",
                object_id="period-close-run",
                action_description="Completed source reconciliation",
                after_state={"business_date": DATE, "store_ids": ["S1"]},
                created_at=datetime.now(UTC),
            )
        )
        await db.commit()

        period = await close_period(PeriodCloseBody(period_end=DATE), db, FINANCE)
        detail = await get_store_day("S1", DATE, db=db, user=FINANCE)
        assert detail["period_closed_through"] == DATE
        assert "closed through" in detail["reopen_blocked_by"][0]
        with pytest.raises(HTTPException) as refused:
            await reopen_store_day("S1", DATE, ReopenRequest(rationale="Late deposit"), db, FINANCE)
        assert refused.value.status_code == 409

        from apps.store_days.periods import PeriodReopenBody, reopen_period

        await reopen_period(period["id"], PeriodReopenBody(rationale="Audit fix"), db, FINANCE)
        await reopen_store_day("S1", DATE, ReopenRequest(rationale="Late deposit"), db, FINANCE)
        detail = await get_store_day("S1", DATE, db=db, user=FINANCE)
        [reopen] = detail["reopens"]
        assert reopen["reason"] == "Late deposit" and reopen["closed_by"] == "closer"
        assert reopen["reopened_by"] == "finance.user"

    run_with_db(scenario)


def test_a_period_cannot_close_while_store_days_in_it_are_open():
    async def scenario(db):
        await totaled_day(db, variance="0")
        with pytest.raises(HTTPException) as open_days:
            await close_period(PeriodCloseBody(period_end=DATE), db, FINANCE)
        assert open_days.value.status_code == 422
        assert "S1" in open_days.value.detail

    run_with_db(scenario)


async def export(db, *, acknowledged: bool):
    db.add_all(
        [
            ExportDestination(id="dest", name="ERP", kind="file", config={}),
            ExportBatch(
                id="batch",
                destination_id="dest",
                dataset="adjustments",
                status="Acknowledged" if acknowledged else "Sent",
                idempotency_key="k",
                created_by="x",
            ),
            ExportItem(
                id="item",
                batch_id="batch",
                destination_id="dest",
                dataset="adjustments",
                object_id="case",
                state="Delivered",
                store_id="S1",
                business_date=DATE,
            ),
        ]
    )
    await db.commit()


def test_a_store_day_with_final_exports_cannot_reopen():
    async def scenario(db):
        await totaled_day(db, variance="0", status="Closed")
        await export(db, acknowledged=True)
        with pytest.raises(HTTPException) as final:
            await reopen_store_day("S1", DATE, ReopenRequest(rationale="Fix"), db, FINANCE)
        assert final.value.status_code == 409 and "exports are final" in final.value.detail

    run_with_db(scenario)


def manifest(status: str) -> SourceRecord:
    stamp = datetime.fromisoformat(f"{DATE}T00:00:00+00:00")
    payload = {"store_id": "S1", "business_date": DATE, "declared_count": 1, "declared_total": 5}
    return SourceRecord(
        id="m",
        source_system="POSControl",
        source_version="v1",
        source_record_id="m",
        delivery_id="d",
        payload=json.dumps(payload).encode(),
        payload_hash="h",
        received_at=stamp,
        source_event_time=stamp,
        status=status,
    )


def sale(record_id: str, register: str = "R1", day: str = DATE) -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{day}T10:00:00Z",
        "store_id": "S1",
        "register_id": register,
        "amount": "5",
    }


def test_readiness_derives_data_audit_and_export_views():
    async def scenario(db):
        await totaled_day(db, variance="0")
        [view] = await list_store_days(None, 100, db, FINANCE)
        readiness = view["readiness"]
        assert readiness["ingest"]["state"] == "No data"
        assert readiness["audit"]["state"] == "Clean"
        assert readiness["export"]["state"] == "Not exported"
        assert not readiness["ready_to_close"]

        await ingest(db, "POS", "d1", [sale("a")])
        day = await db.get(StoreDay, "day")
        day.totals_stale = False
        await db.commit()
        [view] = await list_store_days(None, 100, db, FINANCE)
        assert view["readiness"]["ingest"]["state"] == "No control total"

        db.add(manifest("Processed"))
        await db.commit()
        await export(db, acknowledged=False)
        [view] = await list_store_days(None, 100, db, FINANCE)
        assert view["readiness"]["ingest"]["state"] == "Complete"
        assert view["readiness"]["export"]["state"] == "Exported"
        assert view["readiness"]["ready_to_close"]  # operational close does not wait for the audit
        [view] = await list_store_days(None, 100, db, FINANCE)
        assert view["readiness"]["ready_to_close"]

        detail = await get_store_day("S1", DATE, db=db, user=FINANCE)
        assert detail["data_quality"]["state"] == "Final"
        assert {t["data_quality"] for t in detail["totals"]} == {"Final"}

        db.add(
            Case(id="gap", case_number="C-9", case_type="Gap", business_date=DATE, store_id="S1")
        )
        db.add(
            ExceptionRow(
                id="e",
                case_id="gap",
                exception_type="INCOMPLETE_FEED",
                exception_family="Completeness",
                source_system="Reconciliation",
                detection_origin="Reconciliation",
                detection_rule_id="RECON-INCOMPLETE_FEED",
                exception_amount=Decimal("5"),
                estimated_exposure=Decimal("5"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
            )
        )
        await db.commit()
        detail = await get_store_day("S1", DATE, db=db, user=FINANCE)
        assert detail["readiness"]["ingest"]["state"] == "Incomplete"
        assert detail["readiness"]["audit"]["state"] == "Needs attention"
        assert detail["data_quality"]["state"] == "Partial"

    run_with_db(scenario)


@pytest.mark.parametrize(
    "exception_type",
    ["BALANCING_VARIANCE", "SHOPIFY_EOD_TOTAL_MISMATCH"],
    ids=["pos-oms-control", "online-day-total"],
)
def test_source_control_amount_variance_is_visible_without_blocking_store_day_close(
    exception_type,
):
    async def scenario(db):
        day = await totaled_day(db, variance="0")
        await ingest(db, "POS", "d1", [sale("sale-1")])
        db.add(manifest("Processed"))
        day.totals_stale = False
        db.add(
            Case(
                id="control-variance-case",
                case_number="C-CTRL-1",
                case_type="POS control variance",
                business_date=DATE,
                store_id="S1",
                status="Open",
                currency="USD",
            )
        )
        db.add(
            ExceptionRow(
                id="control-variance",
                case_id="control-variance-case",
                exception_type=exception_type,
                exception_family="Completeness",
                source_system="Reconciliation",
                detection_origin="Reconciliation",
                detection_rule_id="RECON-BALANCING_VARIANCE",
                exception_amount=Decimal("5"),
                estimated_exposure=Decimal("5"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
            )
        )
        await db.commit()

        view = await readiness(db, [day])
        day_view = view[day.id]
        assert day_view["ingest"]["state"] == "Control variance"
        assert day_view["data_status"] == "Fully Loaded"
        assert "source control total variance" in day_view["ingest"]["detail"]
        assert day_view["ready_to_close"], day_view.get("source_boundary")
        assert day_view["operational_close_blockers"] == [], day_view["operational_close_blockers"]
        assert (await store_day_summary(db=db, user=FINANCE, data_status="Fully Loaded"))[
            "total"
        ] == 1

    run_with_db(scenario)


def test_unresolved_register_gap_remains_open_after_operational_close():
    async def scenario(db):
        day = await totaled_day(db, variance="0")
        first, third = sale("first"), sale("third")
        first["transaction_number"], third["transaction_number"] = "1", "3"
        await ingest(db, "POS", "sales", [first, third])
        db.add(manifest("Processed"))
        day.totals_stale = False
        await db.commit()
        await request_closure(db)
        result = await close_store_day("S1", DATE, db, FINANCE)
        assert result["status"] == "Closed"
        assert (await readiness(db, [day]))[day.id]["audit"]["missing_transactions"] == 1

    run_with_db(scenario)


def test_oracle_data_status_is_separate_from_source_reconciliation_and_audit():
    async def scenario(db):
        day = StoreDay(id="day", store_id="S1", business_date=DATE, status="Open")
        db.add(day)
        db.add(BatchRun(id="run", business_date=DATE, status="Running"))
        await db.commit()

        [loading] = await list_store_days(
            None, 100, db, FINANCE, data_status="Loading"
        )
        assert loading["readiness"]["data_status"] == "Loading"

        run_row = await db.get(BatchRun, "run")
        run_row.status = "Succeeded"
        await db.commit()
        [ready] = await list_store_days(
            None, 100, db, FINANCE, data_status="Ready for Import"
        )
        assert ready["readiness"]["data_status"] == "Ready for Import"
        assert ready["readiness"]["ingest"]["state"] == "No data"

    run_with_db(scenario)


def test_data_status_is_partially_loaded_before_the_source_boundary():
    async def scenario(db):
        future_date = (TODAY + timedelta(days=1)).isoformat()
        day = StoreDay(id="future-day", store_id="S1", business_date=future_date, status="Open")
        db.add(day)
        transaction = sale("future-sale", day=future_date)
        await ingest(db, "POS", "future-delivery", [transaction])
        await db.commit()

        [listed] = await list_store_days(None, 100, db, FINANCE, data_status="Partially Loaded")
        assert listed["readiness"]["data_status"] == "Partially Loaded"
        assert listed["readiness"]["ingest"]["state"] == "No control total"
        assert not listed["readiness"]["operational_close_ready"]

    run_with_db(scenario)


def test_open_store_day_status_history_is_seven_days_and_store_scoped():
    async def scenario(db):
        db.add_all(
            [
                StoreDay(id="open", store_id="S1", business_date=DATE, status="Open"),
                StoreDay(id="closed", store_id="S2", business_date=DATE, status="Closed"),
                StoreDay(
                    id="outside", store_id="S1", business_date="2026-01-01", status="Open"
                ),
            ]
        )
        await db.commit()
        result = await store_day_status_history_overview(DATE, db, FINANCE)
        assert result["start_date"] == (TODAY - timedelta(days=16)).isoformat()
        assert result["end_date"] == DATE
        assert result["open_days"] == 1
        assert result["not_loaded_days"] == 1
        assert result["not_audited_days"] == 1
        assert len(result["items"]) == 7
        assert result["items"][0]["business_date"] == result["start_date"]
        assert result["items"][-1] == {
            "business_date": DATE,
            "open_days": 1,
            "not_audited_days": 1,
            "not_loaded_days": 1,
            "partially_loaded_days": 0,
        }
        assert all(item["open_days"] == 0 for item in result["items"][:-1])

    run_with_db(scenario)


def test_attention_lists_late_stores_and_stuck_store_days(monkeypatch):
    from apps.store_days import routes as store_day_routes

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(TODAY.year, TODAY.month, TODAY.day, tzinfo=tz or UTC)

    monkeypatch.setattr(store_day_routes, "datetime", FrozenDateTime)

    async def scenario(db):
        await totaled_day(db, variance="0")
        db.add(
            FoundationReference(id="ref-S2", category="Store", code="S2", name="S2", active=True)
        )
        await db.commit()
        result = await store_days_needing_attention(DATE, 3, 200, db, FINANCE)
        assert {row["store_id"] for row in result["late_stores"]} == {"S1", "S2"}
        assert next(r for r in result["late_stores"] if r["store_id"] == "S1")["store_day_open"]
        [stuck] = result["stuck_store_days"]
        assert stuck["store_id"] == "S1" and stuck["days_open"] == 10
        assert stuck["holding_back"] == ["Source boundary: Waiting for the source day boundary"]

    run_with_db(scenario)


def test_patterns_flag_an_error_repeating_at_one_register():
    async def scenario(db):
        days = [(TODAY - timedelta(days=offset)).isoformat() for offset in (1, 2, 3)]
        for index, day in enumerate(days):
            await ingest(db, "POS", f"d{index}", [sale(f"t{index}", "R7", day)])
            transaction = (
                await db.execute(
                    select(CanonicalTransaction).where(CanonicalTransaction.business_date == day)
                )
            ).scalar_one()
            case_id = f"case-{index}"
            db.add(
                Case(
                    id=case_id,
                    case_number=f"C-{index}",
                    case_type="Unmatched",
                    business_date=day,
                    store_id="S1",
                )
            )
            db.add(
                ExceptionRow(
                    id=f"e-{index}",
                    case_id=case_id,
                    exception_type="UNMATCHED_SALE",
                    exception_family="Settlement",
                    source_system="Reconciliation",
                    detection_origin="Reconciliation",
                    detection_rule_id="RECON-UNMATCHED_SALE",
                    exception_amount=Decimal("5"),
                    estimated_exposure=Decimal("5"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
            )
            audit(
                db,
                "CASE_CREATED",
                case_id,
                "Case",
                case_id,
                "raised",
                after={"transaction_ids": [transaction.id]},
            )
        db.add(
            RegisterEvent(
                id="ev",
                source_record_id="ev",
                source_format="x",
                store_id="S1",
                business_date=days[0],
                register_id="R2",
                event_time=datetime.now(UTC),
                event_type="NoSale",
                transaction_number="1",
                audit_code="NOSALE_EXCESS",
                audited=True,
            )
        )
        await db.commit()

        result = await patterns(30, 3, None, db, FINANCE)
        top = result["registers"][0]
        assert (top["store_id"], top["register_id"], top["code"]) == ("S1", "R7", "UNMATCHED_SALE")
        assert top["days"] == 3 and top["repeating"]
        nosale = next(r for r in result["registers"] if r["register_id"] == "R2")
        assert nosale["days"] == 1 and not nosale["repeating"]
        assert result["store_summary"][0]["store_id"] == "S1"
        assert result["store_summary"][0]["repeating_codes"] == 1

    run_with_db(scenario)


def test_warning_only_case_does_not_block_readiness_or_close():
    from apps.store_days.closures import close_blocker
    from apps.store_days.readiness import open_case_counts

    async def scenario(db):
        day = await totaled_day(db, variance="0")
        db.add(
            Case(
                id="warning",
                case_number="WARN-1",
                case_type="Warning",
                business_date=DATE,
                store_id="S1",
            )
        )
        db.add(
            ExceptionRow(
                id="warning-error",
                case_id="warning",
                exception_type="WARNING",
                exception_family="Test",
                source_system="Test",
                detection_origin="Test",
                detection_rule_id="warning-rule",
                exception_amount=Decimal("0"),
                estimated_exposure=Decimal("0"),
                severity="Low",
                confidence="High",
                close_impact="No",
            )
        )
        await db.commit()
        assert (await open_case_counts(db, [("S1", DATE)])).get(("S1", DATE), 0) == 0
        assert await close_blocker(db, day) is None

    run_with_db(scenario)


def test_unaudited_and_retotal_required_are_distinct_search_statuses():
    async def scenario(db):
        unaudited = StoreDay(
            id="unaudited-day",
            store_id="S2",
            business_date=DATE,
            status="Open",
            audit_version=0,
        )
        db.add(unaudited)
        await db.commit()

        assert (await readiness(db, [unaudited]))[unaudited.id]["audit"]["audit_status"] == (
            "Unaudited"
        )
        [listed] = await list_store_days(
            db=db, user=FINANCE, audit_status="Unaudited", response=Response()
        )
        assert listed["readiness"]["audit"]["audit_status"] == "Unaudited"
        assert (
            await store_day_summary(db=db, user=FINANCE, audit_status="Unaudited")
        )["total"] == 1

        totaled = await totaled_day(db, variance="0")
        totaled.totals_stale = True
        await db.commit()
        assert (await readiness(db, [totaled]))[totaled.id]["audit"]["audit_status"] == (
            "Re-Totalling/Auditing Required"
        )

    run_with_db(scenario)


@pytest.mark.parametrize(
    ("authority", "expected_status"),
    [
        ("Store", "Store Errors Pending"),
        ("HQ", "HQ Errors Pending"),
        ("Both", "HQ Errors Pending"),
    ],
)
def test_store_day_pending_error_status_uses_override_authority(authority, expected_status):
    async def scenario(db):
        day = await totaled_day(db, variance="0")
        db.add(
            Case(
                id="pending-authority",
                case_number="PENDING-AUTHORITY",
                case_type="Sales Audit",
                business_date=DATE,
                store_id="S1",
            )
        )
        db.add(
            ExceptionRow(
                id="pending-error",
                case_id="pending-authority",
                exception_type="AUTHORITY_TEST",
                exception_family="Test",
                source_system="POS",
                detection_origin="rule",
                detection_rule_id="authority-test",
                exception_amount=Decimal("1"),
                estimated_exposure=Decimal("1"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
                status="Open",
            )
        )
        db.add(
            SalesAuditErrorDefinition(
                code="AUTHORITY_TEST",
                description="Test error",
                short_description="Test error",
                recommended_solution="Resolve the test condition.",
                override_authority=authority,
            )
        )
        await db.commit()
        view = (await readiness(db, [day]))[day.id]
        assert view["audit"]["audit_status"] == expected_status
        assert not view["ready_to_close"]  # no source boundary was seeded in this readiness fixture
        [listed] = await list_store_days(
            db=db, user=FINANCE, audit_status=expected_status, response=Response()
        )
        assert listed["readiness"]["audit"]["audit_status"] == expected_status
        assert (await store_day_summary(db=db, user=FINANCE, audit_status=expected_status))[
            "total"
        ] == 1
        other_status = (
            "HQ Errors Pending"
            if expected_status == "Store Errors Pending"
            else "Store Errors Pending"
        )
        assert (
            await list_store_days(
                db=db, user=FINANCE, audit_status=other_status, response=Response()
            )
            == []
        )
        assert (await store_day_summary(db=db, user=FINANCE, audit_status=other_status))[
            "total"
        ] == 0

    run_with_db(scenario)


def test_requested_override_remains_hq_pending_until_finance_approval():
    async def scenario(db):
        day = await totaled_day(db, variance="0")
        db.add(
            Case(
                id="requested-override",
                case_number="REQUESTED-OVERRIDE",
                case_type="Sales Audit",
                business_date=DATE,
                store_id="S1",
            )
        )
        db.add(
            ExceptionRow(
                id="requested-error",
                case_id="requested-override",
                exception_type="STORE_OVERRIDE_TEST",
                exception_family="Test",
                source_system="POS",
                detection_origin="rule",
                detection_rule_id="authority-test",
                exception_amount=Decimal("1"),
                estimated_exposure=Decimal("1"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
                status="Open",
                override_reason="Store requested a policy exception.",
                override_requested_by="store.auditor",
            )
        )
        db.add(
            SalesAuditErrorDefinition(
                code="STORE_OVERRIDE_TEST",
                description="Test error",
                short_description="Test error",
                recommended_solution="Resolve the test condition.",
                override_authority="Store",
            )
        )
        await db.commit()
        view = (await readiness(db, [day]))[day.id]
        assert view["audit"]["audit_status"] == "HQ Errors Pending"
        assert not view["ready_to_close"]  # no source boundary was seeded in this readiness fixture

    run_with_db(scenario)


def test_store_override_request_and_finance_approval_update_day_readiness_lifecycle():
    async def scenario(db):
        day = await totaled_day(db, variance="0")
        db.add(
            Case(
                id="override-lifecycle-case",
                case_number="OVERRIDE-LIFECYCLE",
                case_type="Sales Audit",
                business_date=DATE,
                store_id="S1",
                status="Open",
            )
        )
        db.add(
            ExceptionRow(
                id="override-lifecycle-error",
                case_id="override-lifecycle-case",
                exception_type="OVERRIDE_LIFECYCLE_TEST",
                exception_family="Test",
                source_system="POS",
                detection_origin="rule",
                detection_rule_id="authority-test",
                exception_amount=Decimal("1"),
                estimated_exposure=Decimal("1"),
                severity="Medium",
                confidence="High",
                close_impact="Yes",
                status="Open",
            )
        )
        db.add(
            SalesAuditErrorDefinition(
                code="OVERRIDE_LIFECYCLE_TEST",
                description="Override lifecycle test",
                short_description="Override lifecycle test",
                recommended_solution="Resolve the test condition.",
                override_authority="Store",
            )
        )
        await db.commit()

        auditor = {
            "user": "store.auditor",
            "role": "analyst",
            "store_scoped": True,
            "stores": ["S1"],
        }
        finance = {"user": "finance.approver", "role": "finance"}
        assert (await readiness(db, [day]))[day.id]["audit"][
            "audit_status"
        ] == "Store Errors Pending"

        requested = await override_exception_record(
            db,
            "OVERRIDE_LIFECYCLE_TEST",
            "override-lifecycle-error",
            auditor,
            approve=False,
            reason="Store evidence reviewed; source correction is not available.",
        )
        assert requested["status"] == "Open"
        assert requested["override_requested_by"] == auditor["user"]
        assert (await readiness(db, [day]))[day.id]["audit"]["audit_status"] == "HQ Errors Pending"

        approved = await override_exception_record(
            db,
            "OVERRIDE_LIFECYCLE_TEST",
            "override-lifecycle-error",
            finance,
            approve=True,
        )
        assert approved["status"] == "Overridden"
        assert approved["override_approved_by"] == finance["user"]
        assert (await db.get(Case, "override-lifecycle-case")).status == "Closed"
        assert (await readiness(db, [day]))[day.id]["audit"]["audit_status"] == "Totaled"

        await ingest(db, "Shopify", "override-lifecycle-day", [])
        assert (await readiness(db, [day]))[day.id]["audit"]["audit_status"] == "Totaled"

        db.add(manifest("Processed"))
        await db.commit()
        audited = (await readiness(db, [day]))[day.id]["audit"]
        assert audited["audit_status"] == "Audited"
        assert audited["audited"]

    run_with_db(scenario)


def test_open_case_without_exception_evidence_does_not_block_operational_close():
    from apps.store_days.closures import close_blocker

    async def scenario(db):
        day = await totaled_day(db, variance="0")
        db.add(
            Case(
                id="empty-case",
                case_number="EMPTY-1",
                case_type="Unclassified",
                business_date=DATE,
                store_id="S1",
            )
        )
        await db.commit()
        assert await close_blocker(db, day) is None

    run_with_db(scenario)
