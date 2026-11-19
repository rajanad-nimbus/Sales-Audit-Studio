"""Scenario 4 (return missing tender evidence) through the case lifecycle.

A return of $94.22 exists but the processor refund and the bank posting have not been seen."""

from datetime import timedelta
from decimal import Decimal

import pytest
from apps.agents.investigation_service import escalate_overdue_refund_evidence, resume_waiting_cases
from apps.audit.models import AuditEvent
from apps.cases.evidence import (
    approve_evidence_override,
    override_evidence_request,
)
from apps.cases.evidence import (
    router as case_evidence_router,
)
from apps.cases.records import create_decision
from apps.cases.schemas import (
    EvidenceOverride,
    HumanDecisionCreate,
)
from apps.cases.tests.test_timing_narrative_lifecycle import (  # noqa: F401
    FINANCE,
    no_live_model,
    run,
)
from apps.cases.workflows import execute_workflow, investigate_case, run_validation
from fastapi import HTTPException
from fastapi.routing import APIRoute
from integrations.ontology import nimbus
from models import (
    CanonicalTransaction,
    Case,
    EvidenceRequest,
    ExceptionTransaction,
    Finding,
    PolicyEvaluation,
    Recommendation,
    SourceRecord,
    Workflow,
    utcnow,
)
from models import Exception as DBException
from schemas import ValidationRunRequest
from sqlalchemy import select

AMOUNT = Decimal("94.22")


def test_user_triggered_evidence_request_routes_are_not_registered():
    registered = {
        (method, route.path)
        for route in case_evidence_router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    removed = {
        ("POST", "/api/cases/{case_id}/evidence-requests"),
        ("POST", "/api/cases/{case_id}/evidence/provide"),
        ("POST", "/api/cases/{case_id}/evidence-requests/{request_id}/reject"),
    }

    assert registered.isdisjoint(removed)


def test_high_impact_evidence_override_requires_independent_finance_approval(install_controls):
    install_controls(autonomy="100")

    async def scenario(db):
        await seed(db)
        request = EvidenceRequest(
            id="legacy-evidence-gap",
            case_id="c",
            requirement="POS source-owner confirmation",
            requested_from="Store operations",
            requested_by=FINANCE["user"],
            status="Rejected",
            rejection_reason="Historical evidence request retained for override audit.",
        )
        db.add(request)
        await db.flush()
        request_id = request.id
        override = await override_evidence_request(
            "c",
            request_id,
            EvidenceOverride(
                rationale="Reviewed the source gap and receipt evidence.",
                financial_impact=Decimal("125.00"),
            ),
            db,
            FINANCE,
        )
        assert override == {
            "id": request_id,
            "status": "Override Pending",
            "requires_second_approver": True,
        }
        assert (await db.get(Case, "c")).status == "Open"
        with pytest.raises(HTTPException) as self_approval:
            await approve_evidence_override("c", request_id, db, FINANCE)
        assert self_approval.value.status_code == 403
        assert (await db.get(EvidenceRequest, request_id)).status == "Override Pending"

        second_finance = {**FINANCE, "user": "finance.second@example.test"}
        approved = await approve_evidence_override("c", request_id, db, second_finance)
        assert approved == {"id": request_id, "status": "Overridden"}
        case = await db.get(Case, "c")
        request = await db.get(EvidenceRequest, request_id)
        assert (case.status, case.investigation_status) == ("Closed", "Evidence Overridden")
        assert request.status == "Overridden"
        assert request.override_requested_by == FINANCE["user"]
        assert request.override_approved_by == second_finance["user"]
        assert request.override_financial_impact == Decimal("125.00")
        events = (
            await db.execute(select(AuditEvent).where(AuditEvent.case_id == "c"))
        ).scalars().all()
        assert {event.event_type for event in events} >= {
            "EVIDENCE_OVERRIDE_REQUESTED",
            "EVIDENCE_OVERRIDE_APPROVED",
        }
        assert next(
            event
            for event in events
            if event.event_type == "EVIDENCE_OVERRIDE_APPROVED"
        ).actor == second_finance["user"]

    run(scenario)


def source(db, sid, system, kind, at, payment_reference=None):
    db.add(
        SourceRecord(
            id=sid,
            source_system=system,
            source_version="v1",
            source_record_id=f"raw-{sid}",
            delivery_id=f"d-{sid}",
            payload=b"{}",
            payload_hash="0" * 64,
            received_at=at,
            source_event_time=at,
        )
    )
    db.add(
        CanonicalTransaction(
            id=f"tx-{sid}",
            business_date="2026-10-01",
            transaction_date=at,
            event_timestamp=at,
            processing_timestamp=at,
            settlement_date="2026-10-01",
            transaction_type=kind,
            source_lineage="pos-map-v1",
            currency="USD",
            signed_amount=-AMOUNT,
            store_id="S1",
            channel_id="Store",
            payment_reference=payment_reference,
            source_record_id=sid,
        )
    )


async def seed(db):
    source(db, "pos1", "POS", "Return", utcnow() - timedelta(hours=2))  # only the return is on file
    db.add(
        Case(
            id="c",
            case_number="C-1",
            case_type="Missing Refund",
            business_date="2026-10-01",
            store_id="S1",
            status="Open",
            currency="USD",
            total_exception_amount=AMOUNT,
        )
    )
    await db.flush()
    db.add(
        DBException(
            id="e",
            case_id="c",
            exception_type="MISSING_REFUND",
            exception_family="Settlement",
            source_system="POS",
            detection_origin="rule",
            detection_rule_id="r",
            exception_amount=AMOUNT,
            estimated_exposure=AMOUNT,
            severity="Medium",
            confidence="High",
            close_impact="None",
        )
    )
    db.add(ExceptionTransaction(exception_id="e", transaction_id="tx-pos1"))
    await db.commit()


def approval(recommendation_id):
    return HumanDecisionCreate(
        case_id="c",
        recommendation_id=recommendation_id,
        decision_type="Finance",
        decision="Approved",
        rationale="Approving to test what the policy gate does.",
    )


async def synchronize_missing_source_records(db):
    at = utcnow() - timedelta(hours=1)
    source(db, "proc1", "Processor", "Refund", at, "RETURN-94")
    source(db, "bank1", "Bank", "Deposit", at, "RETURN-94")
    (await db.get(CanonicalTransaction, "tx-pos1")).payment_reference = "RETURN-94"
    await db.commit()


def test_with_only_the_return_on_file_the_case_waits_for_evidence():
    async def scenario(db):
        await seed(db)
        recommendation = await investigate_case("c", db, FINANCE)
        case = await db.get(Case, "c")
        assert recommendation.disposition_type == "Request Evidence"
        assert case.status == "Open" and case.investigation_status == "Awaiting Evidence"
        assert 0 < case.evidence_completeness < 100  # the POS return is one of the three sources

    run(scenario)


def test_the_policy_gate_refuses_an_approval_while_the_required_evidence_is_incomplete():
    async def scenario(db):
        await seed(db)
        recommendation = await investigate_case("c", db, FINANCE)
        with pytest.raises(HTTPException) as refused:
            await create_decision(approval(recommendation.id), db, FINANCE)
        assert refused.value.status_code == 422 and "evidence incomplete" in refused.value.detail
        assert (await db.execute(select(Workflow))).scalars().all() == []  # nothing was dispatched

    run(scenario)


def test_complete_evidence_hands_a_collect_class_to_a_person_with_no_resolution_proposed():
    async def scenario(db):
        await seed(db)
        initial = await investigate_case("c", db, FINANCE)
        waiting = await db.get(Case, "c")
        assert waiting.status == "Open" and waiting.investigation_status == "Awaiting Evidence"
        assert initial.disposition_type == "Request Evidence"

        await synchronize_missing_source_records(db)
        assert await resume_waiting_cases(db, "2026-10-01", {"S1"}) == 1
        waiting = await db.get(Case, "c")
        assert (
            waiting.status == "In Review" and waiting.investigation_status == "Ready for Decision"
        )
        assert waiting.evidence_completeness == 100
        assert (await db.execute(select(Workflow))).scalars().all() == []

        # A repeated scheduler pass sees no newly added source IDs and is a no-op.
        assert await resume_waiting_cases(db, "2026-10-01", {"S1"}) == 0
        case = await db.get(Case, "c")
        recommendation = (
            await db.execute(
                select(Recommendation).where(
                    Recommendation.case_id == "c", Recommendation.status == "Proposed"
                )
            )
        ).scalar_one()
        assert (recommendation.disposition_type, recommendation.action_class) == (
            "Escalation",
            "Manual Review",
        )
        assert recommendation.financial_impact == AMOUNT
        assert case.status == "In Review" and case.evidence_completeness == 100
        assert case.investigation_status == "Ready for Decision"

    run(scenario)


def test_unmatched_source_arrivals_do_not_resume_a_waiting_refund_case():
    async def scenario(db):
        await seed(db)
        await investigate_case("c", db, FINANCE)
        at = utcnow() - timedelta(minutes=30)
        source(db, "proc-wrong", "Processor", "Refund", at, "OTHER-REF")
        source(db, "bank-wrong", "Bank", "Deposit", at, "OTHER-REF")
        await db.commit()

        assert await resume_waiting_cases(db, "2026-10-01", {"S1"}) == 0
        case = await db.get(Case, "c")
        assert case.status == "Open" and case.investigation_status == "Awaiting Evidence"
        assert case.evidence_completeness < 100

    run(scenario)


def test_expired_refund_evidence_sla_flags_analyst_follow_up_and_late_evidence_resumes():
    async def scenario(db):
        await seed(db)
        initial = await investigate_case("c", db, FINANCE)
        assert initial.disposition_type == "Request Evidence"
        case = await db.get(Case, "c")
        case.sla_due_at = utcnow() - timedelta(minutes=1)
        await db.commit()

        assert await escalate_overdue_refund_evidence(db) == 1
        case = await db.get(Case, "c")
        assert case.status == "Open"
        assert case.investigation_status == "Escalation Required"
        assert case.priority == "Critical"
        assert await escalate_overdue_refund_evidence(db) == 0
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.event_type == "CASE_EVIDENCE_DEADLINE_ESCALATED",
                        AuditEvent.case_id == "c",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1

        await synchronize_missing_source_records(db)
        assert await resume_waiting_cases(db, "2026-10-01", {"S1"}) == 1
        case = await db.get(Case, "c")
        assert case.status == "In Review"
        assert case.investigation_status == "Ready for Decision"
        assert case.evidence_completeness == 100
        assert (
            await db.execute(select(Workflow).where(Workflow.case_id == "c"))
        ).scalars().all() == []

    run(scenario)


def test_synchronized_refund_records_reinvestigate_then_keep_human_approval():
    async def scenario(db):
        await seed(db)
        initial = await investigate_case("c", db, FINANCE)
        assert initial.disposition_type == "Request Evidence"

        await synchronize_missing_source_records(db)
        assert await resume_waiting_cases(db, "2026-10-01", {"S1"}) == 1
        case = await db.get(Case, "c")
        assert case.evidence_completeness == 100
        assert case.status == "In Review"
        assert case.investigation_status == "Ready for Decision"
        recommendation = (
            (
                await db.execute(
                    select(Recommendation)
                    .where(Recommendation.case_id == "c", Recommendation.status == "Proposed")
                    .order_by(Recommendation.created_at.desc())
                )
            )
            .scalars()
            .first()
        )
        assert recommendation is not None
        assert recommendation.disposition_type == "Escalation"
        assert recommendation.action_class == "Manual Review"

        decision = await create_decision(approval(recommendation.id), db, FINANCE)
        assert decision.authority_check == "RequireHuman"
        assert (await db.execute(select(Workflow).where(Workflow.case_id == "c"))).scalars().all()

    run(scenario)


@pytest.mark.parametrize("agent_level", ["collect", "propose"])
def test_unrelated_refund_and_bank_records_do_not_satisfy_evidence_requirements(
    monkeypatch, agent_level
):
    """A payment case waits until both settlement records match its POS return."""
    monkeypatch.setattr(nimbus, "agent_level", lambda code: agent_level)

    async def scenario(db):
        await seed(db)
        await synchronize_missing_source_records(db)
        pos = await db.get(CanonicalTransaction, "tx-pos1")
        refund = await db.get(CanonicalTransaction, "tx-proc1")
        bank = await db.get(CanonicalTransaction, "tx-bank1")
        pos.payment_reference = "RETURN-94"
        refund.payment_reference = "UNRELATED-1"
        refund.signed_amount = Decimal("-1.00")
        bank.payment_reference = "UNRELATED-2"
        bank.signed_amount = Decimal("-2.00")
        await db.commit()
        recommendation = await investigate_case("c", db, FINANCE)
        case = await db.get(Case, "c")
        assert case.evidence_completeness == 33
        assert case.status == "Open" and case.investigation_status == "Awaiting Evidence"
        assert (recommendation.disposition_type, recommendation.action_class) == (
            "Request Evidence",
            "Evidence Retrieval",
        )
        finding = (await db.execute(select(Finding))).scalar_one()
        assert (finding.finding_type, finding.confidence) == ("Evidence Gap", "Low")
        with pytest.raises(HTTPException) as refused:
            await create_decision(approval(recommendation.id), db, FINANCE)
        assert refused.value.status_code == 422
        assert (await db.execute(select(Workflow))).scalars().all() == []

    run(scenario)


def test_matching_fresh_processor_and_bank_records_close_the_refund_case(monkeypatch):
    monkeypatch.setattr(nimbus, "agent_level", lambda code: "propose")

    async def scenario(db):
        await seed(db)
        await synchronize_missing_source_records(db)
        recommendation = await investigate_case("c", db, FINANCE)
        decision = await create_decision(approval(recommendation.id), db, FINANCE)
        assert decision.authority_check == "RequireHuman"
        [workflow] = (
            (await db.execute(select(Workflow).where(Workflow.case_id == "c"))).scalars().all()
        )
        outcome = await execute_workflow(workflow.id, db, FINANCE)
        source(
            db, "pos-unrelated-return", "POS", "Return", utcnow() - timedelta(hours=3), "OTHER-94"
        )
        (await db.get(CanonicalTransaction, "tx-pos-unrelated-return")).signed_amount = AMOUNT * -1
        await db.commit()

        invalid_pairs = [
            (
                "proc-unrelated-return",
                "OTHER-94",
                AMOUNT * -1,
                "bank-unrelated-return",
                "OTHER-94",
            ),
            ("proc-wrong-ref", "OTHER-94", Decimal("-94.22"), "bank-wrong-ref", "RETURN-94"),
            ("proc-wrong-amount", "RETURN-94", Decimal("-1.00"), "bank-wrong-amount", "RETURN-94"),
            ("proc-valid", "RETURN-94", Decimal("-94.22"), "bank-wrong-reference", "OTHER-94"),
        ]
        for index, (processor_id, processor_ref, processor_amount, bank_id, bank_ref) in enumerate(
            invalid_pairs
        ):
            at = utcnow() + timedelta(seconds=5 + index)
            source(db, processor_id, "Processor", "Refund", at, processor_ref)
            source(db, bank_id, "Bank", "Deposit", at, bank_ref)
            (
                await db.get(CanonicalTransaction, f"tx-{processor_id}")
            ).signed_amount = processor_amount
            await db.commit()
            with pytest.raises(HTTPException) as refused:
                await run_validation(
                    outcome["validation_id"],
                    db,
                    ValidationRunRequest(
                        source_record_ids=[processor_id, bank_id],
                        rationale="Check that unrelated or incomplete settlement evidence is refused.",
                    ),
                    FINANCE,
                )
            assert refused.value.status_code == 422
            assert (await db.get(Case, "c")).status == "Pending Validation"

        at = utcnow() + timedelta(seconds=5)
        source(db, "proc2", "Processor", "Refund", at, "RETURN-94")
        source(db, "bank2", "Bank", "Deposit", at, "RETURN-94")
        await db.commit()
        result = await run_validation(
            outcome["validation_id"],
            db,
            ValidationRunRequest(
                source_record_ids=["proc2", "bank2"],
                rationale="The linked refund and bank posting arrived after reprocessing.",
            ),
            FINANCE,
        )
        assert (result["verification_result"], result["case_status"]) == ("Verified", "Closed")

    run(scenario)


def test_if_the_ontology_lets_the_agent_propose_it_recommends_the_recovery(monkeypatch):
    monkeypatch.setattr(nimbus, "agent_level", lambda code: "propose")

    async def scenario(db):
        await seed(db)
        await synchronize_missing_source_records(db)
        recommendation = await investigate_case("c", db, FINANCE)
        assert recommendation.disposition_type == "Recovery"
        assert recommendation.action_class == "Source Reprocess"
        # Above the $1,000 autonomy limit or not, recovering money is never permitted without a person.
        decision = await create_decision(approval(recommendation.id), db, FINANCE)
        [evaluation] = (await db.execute(select(PolicyEvaluation))).scalars().all()
        assert evaluation.outcome == "RequireHuman" and decision.authority_check == "RequireHuman"

    run(scenario)
