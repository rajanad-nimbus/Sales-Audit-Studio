import asyncio
from datetime import UTC, datetime

import pytest
from apps.cases.models import (
    Case,
    EvidenceSnapshot,
    Recommendation,
    ValidationObligation,
    Workflow,
)
from apps.cases.models import Exception as DBException
from apps.ingest.models import RegisterEvent, RegisterEventAdjustment
from apps.transactions.register_event_routes import (
    PaidOutCorrectionInput,
    approve_paid_out_correction,
    propose_paid_out_correction,
    validate_register_event_values,
)
from fastapi import HTTPException
from models import AuditEvent, Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def run(scenario):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                event = RegisterEvent(
                    id="event",
                    source_record_id="source-event",
                    source_format="rtlog",
                    store_id="4241",
                    business_date="2026-10-01",
                    register_id="001",
                    cashier_id="cashier",
                    event_time=datetime(2026, 10, 1, 10, tzinfo=UTC),
                    event_type="paid_in",
                    transaction_number="17",
                    reason_code=None,
                    details={},
                    amount=None,
                    currency="USD",
                    audited=True,
                    audit_code="PAIDOUT_REASON_REQ",
                )
                db.add(event)
                await db.commit()
                return await scenario(db, event)
        finally:
            await engine.dispose()

    return asyncio.run(go())


@pytest.mark.parametrize("event_type", ["paid_in", "paid_out"])
def test_reason_correction_requires_different_finance_approval_and_clears_event_flag(event_type):
    async def scenario(db, event):
        event.event_type = event_type
        case = Case(
            id="case",
            case_number="SA-20261001-01",
            case_type="Missing Paid-In/Out Reason",
            business_date=event.business_date,
            store_id=event.store_id,
            currency=event.currency,
        )
        db.add(case)
        db.add(
            DBException(
                id="exception",
                case_id=case.id,
                exception_type="PAIDOUT_REASON_REQ",
                exception_family="Register Audit",
                source_system="Reconciliation",
                detection_origin="Reconciliation",
                detection_rule_id="RECON-PAIDOUT_REASON_REQ",
                exception_amount=0,
                estimated_exposure=0,
                severity="Medium",
                confidence="High",
                close_impact="Yes",
            )
        )
        await db.commit()
        proposed = await propose_paid_out_correction(
            "event",
            PaidOutCorrectionInput(
                proposed_values={"reason_code": "SAFE_DROP"},
                rationale="Verified against the store register journal",
            ),
            db,
            {"user": "it-user", "role": "it"},
        )
        with pytest.raises(HTTPException) as self_approval:
            await approve_paid_out_correction(
                proposed["id"], db, {"user": "it-user", "role": "finance"}
            )
        assert self_approval.value.status_code == 403
        approved = await approve_paid_out_correction(
            proposed["id"], db, {"user": "finance-reviewer", "role": "finance"}
        )
        await db.refresh(event)
        await db.refresh(case)
        exception = await db.get(DBException, "exception")
        audit_types = set((await db.execute(select(AuditEvent.event_type))).scalars().all())
        return (
            approved,
            event.reason_code,
            event.audit_code,
            event.audited,
            case.status,
            case.investigation_status,
            exception.status,
            audit_types,
        )

    from sqlalchemy import select

    (
        approved,
        reason_code,
        audit_code,
        audited,
        case_status,
        investigation_status,
        exception_status,
        audit_types,
    ) = run(scenario)
    assert approved["status"] == "Approved"
    assert (reason_code, audit_code, audited) == ("SAFE_DROP", None, True)
    assert (case_status, investigation_status, exception_status) == (
        "Closed",
        "Resolved",
        "Resolved",
    )
    assert audit_types >= {
        "REGISTER_EVENT_DETAIL_CORRECTION_PROPOSED",
        "REGISTER_EVENT_DETAIL_CORRECTION_APPROVED",
        "CASE_CLOSED",
    }


def test_reason_correction_verifies_a_pending_case_validation():
    from sqlalchemy import select

    async def scenario(db, event):
        case = Case(
            id="case",
            case_number="SA-20261001-VALIDATION",
            case_type="Missing Paid-In/Out Reason",
            business_date=event.business_date,
            store_id=event.store_id,
            currency=event.currency,
            status="Pending Validation",
            investigation_status="Validating",
        )
        exception = DBException(
            id="exception",
            case_id=case.id,
            exception_type="PAIDOUT_REASON_REQ",
            exception_family="Register Audit",
            source_system="Reconciliation",
            detection_origin="Reconciliation",
            detection_rule_id="RECON-PAIDOUT_REASON_REQ",
            exception_amount=0,
            estimated_exposure=0,
            severity="Medium",
            confidence="High",
            close_impact="Yes",
        )
        recommendation = Recommendation(
            id="recommendation",
            case_id=case.id,
            investigation_id="investigation",
            disposition_type="Correct paid-in/out reason",
            action_class="Correction",
            expected_workflow="Correct the register reason with approval",
            financial_impact=0,
            confidence="High",
            status="Approved",
        )
        workflow = Workflow(
            id="workflow",
            case_id=case.id,
            recommendation_id=recommendation.id,
            workflow_type=recommendation.disposition_type,
            state="Executed",
            definition_version="v1",
            current_step="Awaiting validation",
        )
        obligation = ValidationObligation(
            id="validation",
            case_id=case.id,
            workflow_id=workflow.id,
            expected_observation="The approved register reason is present",
            due_window_hours=24,
            verification_rule="The paid-in/out event has a reviewed reason code",
        )
        db.add_all([case, exception, recommendation, workflow, obligation])
        await db.commit()

        proposal = await propose_paid_out_correction(
            event.id,
            PaidOutCorrectionInput(
                proposed_values={"reason_code": "SAFE_DROP"},
                rationale="Verified against the store register journal",
            ),
            db,
            {"user": "it-user", "role": "it"},
        )
        result = await approve_paid_out_correction(
            proposal["id"], db, {"user": "finance-reviewer", "role": "finance"}
        )
        await db.refresh(case)
        await db.refresh(exception)
        await db.refresh(workflow)
        await db.refresh(obligation)
        evidence = (
            await db.execute(
                select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case.id)
            )
        ).scalars().all()
        audit_events = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == case.id,
                    AuditEvent.event_type == "VALIDATION_VERIFIED",
                )
            )
        ).scalars().all()
        return result, case, exception, workflow, obligation, evidence, audit_events

    result, case, exception, workflow, obligation, evidence, audit_events = run(scenario)
    assert result["status"] == "Approved"
    assert (case.status, case.investigation_status, exception.status) == (
        "Closed",
        "Resolved",
        "Resolved",
    )
    assert (workflow.state, workflow.current_step) == ("Completed", "Closed")
    assert (obligation.status, obligation.verification_result) == ("Complete", "Verified")
    assert len(evidence) == 1
    assert evidence[0].evidence_type == "Approved register-event correction"
    assert evidence[0].evidence_data["reason_codes"] == ["SAFE_DROP"]
    assert evidence[0].evidence_data["source_record_ids"] == ["source-event"]
    assert len(audit_events) == 1


def test_reason_code_must_be_nonempty_trimmed_and_bounded():
    for code in ("", " SAFE", "SAFE ", "R" * 31):
        with pytest.raises(HTTPException) as caught:
            validate_register_event_values({"reason_code": code})
        assert caught.value.status_code == 422


def test_paid_in_cannot_receive_paid_out_metadata_corrections():
    async def scenario(db, _event):
        with pytest.raises(HTTPException) as caught:
            await propose_paid_out_correction(
                "event",
                PaidOutCorrectionInput(
                    proposed_values={"vendor_number": "V001"}, rationale="Correct from source"
                ),
                db,
                {"user": "it-user", "role": "it"},
            )
        return caught.value.status_code

    assert run(scenario) == 422


def test_concurrent_pending_correction_prevents_a_second_reason_proposal():
    async def scenario(db, _event):
        await propose_paid_out_correction(
            "event",
            PaidOutCorrectionInput(
                proposed_values={"reason_code": "SAFE_DROP"}, rationale="Verified source reason"
            ),
            db,
            {"user": "it-user", "role": "it"},
        )
        with pytest.raises(HTTPException) as caught:
            await propose_paid_out_correction(
                "event",
                PaidOutCorrectionInput(
                    proposed_values={"reason_code": "SUPPLY"}, rationale="Second source review"
                ),
                db,
                {"user": "other", "role": "finance"},
            )
        return caught.value.status_code, await db.scalar(
            select(func.count()).select_from(RegisterEventAdjustment)
        )

    from sqlalchemy import func, select

    assert run(scenario) == (409, 1)


def test_stale_reason_code_refuses_finance_approval():
    async def scenario(db, event):
        proposed = await propose_paid_out_correction(
            "event",
            PaidOutCorrectionInput(
                proposed_values={"reason_code": "SAFE_DROP"}, rationale="Verified source reason"
            ),
            db,
            {"user": "it-user", "role": "it"},
        )
        event.reason_code = "SUPPLY"
        await db.commit()
        with pytest.raises(HTTPException) as caught:
            await approve_paid_out_correction(
                proposed["id"], db, {"user": "finance-reviewer", "role": "finance"}
            )
        await db.refresh(event)
        return caught.value.status_code, event.reason_code

    assert run(scenario) == (409, "SUPPLY")


def test_reason_case_stays_open_until_every_paid_event_has_a_reason():
    async def scenario(db, event):
        event.event_type = "paid_out"
        case = Case(
            id="case",
            case_number="SA-20261001-02",
            case_type="Missing Paid-In/Out Reason",
            business_date=event.business_date,
            store_id=event.store_id,
            currency=event.currency,
        )
        second = RegisterEvent(
            id="event-2",
            source_record_id="source-event-2",
            source_format="rtlog",
            store_id=event.store_id,
            business_date=event.business_date,
            register_id="001",
            cashier_id="cashier-2",
            event_time=event.event_time,
            event_type="paid_in",
            transaction_number="18",
            currency=event.currency,
            audited=True,
            audit_code="PAIDOUT_REASON_REQ",
        )
        db.add_all(
            [
                case,
                second,
                DBException(
                    id="exception",
                    case_id=case.id,
                    exception_type="PAIDOUT_REASON_REQ",
                    exception_family="Register Audit",
                    source_system="Reconciliation",
                    detection_origin="Reconciliation",
                    detection_rule_id="RECON-PAIDOUT_REASON_REQ",
                    exception_amount=0,
                    estimated_exposure=0,
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                ),
            ]
        )
        await db.commit()

        async def correct(event_id, proposer, reviewer, code):
            proposal = await propose_paid_out_correction(
                event_id,
                PaidOutCorrectionInput(
                    proposed_values={"reason_code": code},
                    rationale="Verified against the register journal",
                ),
                db,
                {"user": proposer, "role": "it"},
            )
            await approve_paid_out_correction(
                proposal["id"], db, {"user": reviewer, "role": "finance"}
            )
            await db.refresh(case)
            return case.status

        first = await correct("event", "it-user", "finance-1", "SAFE_DROP")
        second_status = await correct("event-2", "it-user-2", "finance-2", "SUPPLY")
        return first, second_status

    assert run(scenario) == ("Open", "Closed")


def test_reason_correction_does_not_close_a_case_with_an_unrelated_exception():
    async def scenario(db, event):
        case = Case(
            id="case",
            case_number="SA-20261001-03",
            case_type="Mixed Register Audit",
            business_date=event.business_date,
            store_id=event.store_id,
            currency=event.currency,
        )
        reason = DBException(
            id="reason-exception",
            case_id=case.id,
            exception_type="PAIDOUT_REASON_REQ",
            exception_family="Register Audit",
            source_system="Reconciliation",
            detection_origin="Reconciliation",
            detection_rule_id="RECON-PAIDOUT_REASON_REQ",
            exception_amount=0,
            estimated_exposure=0,
            severity="Medium",
            confidence="High",
            close_impact="Yes",
        )
        unrelated = DBException(
            id="void-exception",
            case_id=case.id,
            exception_type="VOID_NO_ORIG",
            exception_family="Register Audit",
            source_system="Reconciliation",
            detection_origin="Reconciliation",
            detection_rule_id="RECON-VOID_NO_ORIG",
            exception_amount=0,
            estimated_exposure=0,
            severity="Medium",
            confidence="High",
            close_impact="Yes",
        )
        db.add_all([case, reason, unrelated])
        await db.commit()
        proposal = await propose_paid_out_correction(
            "event",
            PaidOutCorrectionInput(
                proposed_values={"reason_code": "SAFE_DROP"}, rationale="Verified source reason"
            ),
            db,
            {"user": "it-user", "role": "it"},
        )
        await approve_paid_out_correction(
            proposal["id"], db, {"user": "finance-reviewer", "role": "finance"}
        )
        await db.refresh(case)
        await db.refresh(reason)
        await db.refresh(unrelated)
        return case.status, reason.status, unrelated.status

    assert run(scenario) == ("Open", "Open", "Open")
