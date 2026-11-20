import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.cases.routes_lifecycle import review_case_amounts, review_cleared_rule
from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem, ClearedRuleReview
from apps.cases.workflows import require_linked_validation_evidence
from fastapi import HTTPException
from integrations.ontology.audit_controls import TotalRule
from models import (
    AuditEvent,
    Base,
    Case,
    EvidenceSnapshot,
    Recommendation,
    RegisterEvent,
    SourceRecord,
    StoreDay,
    StoreDayClosureRequest,
    ValidationObligation,
    Workflow,
)
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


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


def seed(db, *, amount_needs_review=False, observed=Decimal("0"), case_status="Open"):
    from apps.store_days.models import AuditTotal

    case = Case(
        id="case",
        case_number="CASE-1",
        case_type="Rule breach: Donation total",
        business_date="2026-10-01",
        store_id="S1",
        currency="USD",
        status=case_status,
        amount_needs_review=amount_needs_review,
        total_exception_amount=Decimal("0"),
        total_exposure=Decimal("0"),
    )
    day = StoreDay(
        id="day",
        store_id="S1",
        business_date="2026-10-01",
        status="Auditing",
        audit_version=2,
        totals_stale=False,
    )
    exception = DBException(
        id="exception",
        case_id=case.id,
        exception_type="CONFIGURED_RULE_VARIANCE",
        exception_family="Configured Control",
        source_system="Configured Rule",
        detection_origin="Configured Rule",
        detection_rule_id="donation-difference",
        detection_rule_name="Donation difference",
        balance_level="Store",
        exception_amount=Decimal("0"),
        estimated_exposure=Decimal("0"),
        severity="High",
        confidence="High",
        close_impact="No",
        status="Superseded",
    )
    total = AuditTotal(
        id="total",
        store_day_id=day.id,
        audit_version=day.audit_version,
        total_name="Configured: Donation difference",
        level="Store",
        calculated_amount=observed,
        currency="USD",
    )
    reconciliation_total = AuditTotal(
        id="gl-variance",
        store_day_id=day.id,
        audit_version=day.audit_version,
        total_name="POS Control Declared",
        level="Store",
        calculated_amount=Decimal("0"),
        declared_amount=Decimal("0"),
        variance_amount=Decimal("0"),
        currency="USD",
    )
    processed_control = SourceRecord(
        id="control-record",
        source_system="POSControl",
        source_version="test-v1",
        source_record_id="control-S1-2026-10-01",
        delivery_id="control-delivery",
        payload=json.dumps(
            {"store_id": "S1", "business_date": "2026-10-01", "record_type": "DayTotal"}
        ).encode(),
        payload_hash="0" * 64,
        received_at=datetime(2026, 10, 2, tzinfo=UTC),
        source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
        status="Processed",
    )
    db.add_all([case, day, exception, total, reconciliation_total, processed_control])


def install_rule(monkeypatch):
    from apps.cases import routes_lifecycle

    class Controls:
        total_rules = (
            TotalRule(
                id="donation-difference",
                name="Donation difference",
                total_name="Configured: Donation difference",
                balance_level="Store",
                comparison="ABS_GT",
                threshold=Decimal("0"),
                threshold_currency="USD",
                severity="High",
            ),
        )

    monkeypatch.setattr(routes_lifecycle, "current_controls", lambda: Controls())


def test_finance_can_close_rule_case_after_current_totals_clear_and_amounts_are_reviewed(
    monkeypatch,
):
    install_rule(monkeypatch)

    async def scenario(db):
        seed(db)
        await db.commit()
        result = await review_cleared_rule(
            "case",
            ClearedRuleReview(rationale="Current retotal clears the approved control."),
            db,
            {"user": "finance@example.test", "role": "finance"},
        )
        assert (result.status, result.investigation_status) == ("Closed", "Resolved")
        event = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "CONFIGURED_RULE_CLEARED_REVIEWED")
            )
        ).scalar_one()
        assert event.actor == "finance@example.test"
        assert event.before_state["audit_version"] == 2
        assert event.after_state["rationale"] == "Current retotal clears the approved control."

        from apps.store_days.closures import (
            ClosureRequestBody,
            close_blocker,
            close_store_day,
            request_store_day_closure,
        )

        day = await db.get(StoreDay, "day")
        assert await close_blocker(db, day) is None
        db.add(
            RegisterEvent(
                id="close-marker",
                source_record_id="close-marker",
                source_format="RTLOG",
                store_id="S1",
                business_date="2026-10-01",
                register_id="R1",
                event_time=datetime(2026, 10, 1, 23, tzinfo=UTC),
                event_type="day_close",
                transaction_number="close-marker",
            )
        )
        await db.flush()
        request = await request_store_day_closure(
            "S1",
            "2026-10-01",
            ClosureRequestBody(evidence_basis="Rule exception cleared in current audit version 2"),
            db,
            {"user": "requester@example.test", "role": "finance"},
        )
        assert request["status"] == "Pending"
        stored_request = await db.get(StoreDayClosureRequest, request["id"])
        assert stored_request.requested_by == "requester@example.test"
        with pytest.raises(HTTPException, match="different user"):
            await close_store_day(
                "S1",
                "2026-10-01",
                db,
                {"user": "requester@example.test", "role": "finance"},
            )
        closed_day = await close_store_day(
            "S1", "2026-10-01", db, {"user": "approver@example.test", "role": "finance"}
        )
        assert (closed_day["status"], closed_day["closed_by"]) == (
            "Closed",
            "approver@example.test",
        )
        assert stored_request.status == "Approved"

    run_with_db(scenario)



def test_cleared_rule_close_refuses_a_current_total_that_still_breaches(monkeypatch):
    install_rule(monkeypatch)

    async def scenario(db):
        seed(db, observed=Decimal("1"))
        await db.commit()
        with pytest.raises(HTTPException, match="still breach"):
            await review_cleared_rule(
                "case",
                ClearedRuleReview(rationale="Current totals need another review."),
                db,
                {"user": "finance@example.test", "role": "finance"},
            )
        case = await db.get(Case, "case")
        assert case.status == "Open"

    run_with_db(scenario)


def test_cleared_rule_close_refuses_when_another_exception_in_the_case_remains_open(monkeypatch):
    install_rule(monkeypatch)

    async def scenario(db):
        seed(db)
        db.add(
            DBException(
                id="other-open-exception",
                case_id="case",
                exception_type="BALANCING_VARIANCE",
                exception_family="Source Control",
                source_system="POSControl",
                detection_origin="Reconciliation",
                detection_rule_id="different-control",
                exception_amount=Decimal("25.00"),
                estimated_exposure=Decimal("25.00"),
                severity="High",
                confidence="High",
                close_impact="Yes",
                status="Open",
            )
        )
        await db.commit()
        with pytest.raises(HTTPException, match="Every configured-rule exception must be cleared"):
            await review_cleared_rule(
                "case",
                ClearedRuleReview(rationale="One rule cleared, but another exception remains."),
                db,
                {"user": "finance@example.test", "role": "finance"},
            )
        case = await db.get(Case, "case")
        assert case.status == "Open"

    run_with_db(scenario)


def test_cleared_rule_close_requires_finance_amount_review(monkeypatch):
    install_rule(monkeypatch)

    async def scenario(db):
        seed(db, amount_needs_review=True)
        await db.commit()
        with pytest.raises(HTTPException, match="review the current case amounts"):
            await review_cleared_rule(
                "case",
                ClearedRuleReview(rationale="Current totals need another review."),
                db,
                {"user": "finance@example.test", "role": "finance"},
            )
        assert (await db.get(Case, "case")).status == "Open"

    run_with_db(scenario)


def test_executed_rule_workflow_is_validated_from_cleared_totals_after_finance_review(monkeypatch):
    install_rule(monkeypatch)

    async def scenario(db):
        seed(db, amount_needs_review=True, case_status="Pending Validation")
        recommendation = Recommendation(
            id="recommendation",
            case_id="case",
            investigation_id="investigation",
            disposition_type="Correction",
            action_class="review",
            expected_workflow="Review the changed total",
            financial_impact=Decimal("0"),
            confidence="High",
            status="Needs Review",
        )
        workflow = Workflow(
            id="workflow",
            case_id="case",
            recommendation_id=recommendation.id,
            workflow_type="Correction",
            state="Executed",
            definition_version="v1",
            current_step="Awaiting validation",
        )
        validation = ValidationObligation(
            id="validation",
            case_id="case",
            workflow_id=workflow.id,
            expected_observation="Current cleared configured total",
            due_window_hours=24,
            verification_rule="Current total version is within the approved rule",
            status="Pending",
        )
        db.add_all([recommendation, workflow, validation])
        await db.commit()

        with pytest.raises(HTTPException, match="review the current case amounts"):
            await review_cleared_rule(
                "case",
                ClearedRuleReview(rationale="Current retotal clears the approved control."),
                db,
                {"user": "finance@example.test", "role": "finance"},
            )
        await review_case_amounts(
            "case",
            CaseAmountReview(
                rationale="Reviewed zero balance from the current approved total",
                exceptions=[
                    CaseAmountReviewItem(
                        exception_id="exception",
                        amount=Decimal("0"),
                        exposure=Decimal("0"),
                    )
                ],
            ),
            db,
            {"user": "finance@example.test", "role": "finance"},
        )
        closed = await review_cleared_rule(
            "case",
            ClearedRuleReview(rationale="Current retotal clears the approved control."),
            db,
            {"user": "finance@example.test", "role": "finance"},
        )
        assert closed.status == "Closed"
        await db.refresh(workflow)
        await db.refresh(validation)
        assert workflow.state == "Completed"
        assert validation.status == "Complete"
        assert validation.verification_result == "Verified"
        snapshot = (
            await db.execute(
                select(EvidenceSnapshot).where(
                    EvidenceSnapshot.case_id == "case",
                    EvidenceSnapshot.evidence_type == "Configured total validation",
                )
            )
        ).scalar_one()
        assert snapshot.evidence_status == "Complete"
        assert snapshot.source_system == "Store Day Totals"
        assert snapshot.evidence_data["audit_version"] == 2
        assert snapshot.evidence_data["observations"][0]["amount"] == "0.00"

    run_with_db(scenario)


def test_configured_rule_validation_rejects_generic_transaction_evidence():
    async def scenario(db):
        seed(db)
        await db.commit()
        with pytest.raises(HTTPException, match="transaction records cannot verify this control"):
            await require_linked_validation_evidence(db, await db.get(Case, "case"), None, [])

    run_with_db(scenario)
