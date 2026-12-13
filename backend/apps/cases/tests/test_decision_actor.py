"""A decision is recorded under the signed-in user, whatever the client says."""

import asyncio

import pytest
from apps.cases.models import EvidenceConflict
from apps.cases.records import _current_specialist_disagreements, create_decision
from apps.cases.schemas import HumanDecisionCreate
from fastapi import HTTPException
from models import AuditEvent, Base, Case, HumanDecision, Recommendation
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

USER = {"user": "real.finance", "role": "finance"}


def run_with_db(scenario):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for index in (1, 2):
                    db.add(
                        Case(
                            id=f"c{index}",
                            case_number=f"C{index}",
                            case_type="X",
                            business_date="2026-10-01",
                            store_id="S1",
                            status="In Review",
                        )
                    )
                await db.flush()
                for index in (1, 2):
                    db.add(
                        Recommendation(
                            id=f"r{index}",
                            case_id=f"c{index}",
                            investigation_id="i",
                            disposition_type="Adjust",
                            action_class="Financial",
                            expected_workflow="Post an adjustment",
                            confidence="High",
                        )
                    )
                await db.commit()
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(go())


def body(case: str, rec: str, **over):
    return HumanDecisionCreate(
        case_id=case,
        recommendation_id=rec,
        decision_type="Finance",
        decision="Rejected",
        rationale="Not a real loss",
        **over,
    )


def test_a_client_need_not_name_the_actor():
    async def scenario(db):
        saved = await create_decision(body("c1", "r1"), db, USER)
        assert saved.actor == "real.finance"

    run_with_db(scenario)


def test_an_actor_the_client_sends_is_ignored_and_the_audit_trail_names_the_real_user():
    async def scenario(db):
        saved = await create_decision(
            body("c2", "r2", actor="someone.else", authority_check="Passed"), db, USER
        )
        assert saved.actor == "real.finance"
        assert saved.authority_check == "Pending"  # a client cannot mark its own check as passed
        stored = (await db.execute(select(HumanDecision))).scalar_one()
        assert stored.actor == "real.finance"
        event = (
            await db.execute(select(AuditEvent).where(AuditEvent.event_type == "HUMAN_DECISION"))
        ).scalar_one()
        assert event.actor == "real.finance" and "someone.else" not in event.action_description

    run_with_db(scenario)


def test_a_decision_still_needs_a_rationale():
    async def scenario(db):
        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id="c1",
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Rejected",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 422

    run_with_db(scenario)


def test_a_stale_recommendation_cannot_be_decided():
    async def scenario(db):
        rec = await db.get(Recommendation, "r1")
        rec.status = "Needs Review"
        await db.flush()
        with pytest.raises(HTTPException) as refused:
            await create_decision(body("c1", "r1"), db, USER)
        assert refused.value.status_code == 409
        assert "Needs Review" in refused.value.detail

    run_with_db(scenario)


def test_specialist_disagreement_blocks_approval_at_the_decision_api():
    async def scenario(db):
        case_id = "c1"
        case = await db.get(Case, case_id)
        case.investigation_status = "Ready for Decision"
        case.evidence_completeness = 100
        db.add_all(
            [
                AuditEvent(
                    id="specialist-plan",
                    event_type="SPECIALIST_ROUTING_PLAN",
                    actor="specialist-orchestrator",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Specialists selected",
                    after_state={"selected": [
                        {"specialist": "duplicate_identity", "exception_types": ["DUPLICATE_SALES"]},
                        {"specialist": "source_completeness", "exception_types": ["DUPLICATE_SALES"]},
                    ]},
                    seq=1,
                ),
                AuditEvent(
                    id="specialist-identity",
                    event_type="SPECIALIST_AGENT_RUN",
                    actor="specialist:duplicate_identity",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Duplicate identity review completed",
                    after_state={
                        "specialist": "duplicate_identity",
                        "exception_types": ["DUPLICATE_SALES"],
                        "result": {
                            "hypotheses": [
                                {"cause": "POS retransmission", "verdict": "supported"}
                            ]
                        },
                    },
                    seq=2,
                ),
                AuditEvent(
                    id="specialist-source",
                    event_type="SPECIALIST_AGENT_RUN",
                    actor="specialist:source_completeness",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Source completeness review completed",
                    after_state={
                        "specialist": "source_completeness",
                        "exception_types": ["DUPLICATE_SALES"],
                        "result": {
                            "hypotheses": [
                            {"cause": "POS retransmission", "verdict": "contradicted"}
                            ]
                        },
                    },
                    seq=3,
                ),
            ]
        )
        await db.commit()

        # Inconclusive disagreement is a warning and does not block the decision.
        source_event = await db.get(AuditEvent, "specialist-source")
        source_event.after_state["result"]["hypotheses"][0]["verdict"] = "inconclusive"
        await db.commit()
        assert await _current_specialist_disagreements(db, case_id) == []
        source_event.after_state["result"]["hypotheses"][0]["verdict"] = "contradicted"
        await db.commit()
        assert await _current_specialist_disagreements(db, case_id) == ["POS retransmission"]

        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id=case_id,
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Approved",
                    rationale="Attempt approval despite specialist disagreement.",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 409
        assert "specialist" in refused.value.detail.lower()

        db.add_all(
            [
                AuditEvent(
                    id="specialist-plan-latest",
                    event_type="SPECIALIST_ROUTING_PLAN",
                    actor="specialist-orchestrator",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Specialists selected for a rerun",
                    after_state={"selected": []},
                    seq=4,
                ),
                AuditEvent(
                    id="specialist-identity-latest",
                    event_type="SPECIALIST_AGENT_RUN",
                    actor="specialist:duplicate_identity",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Duplicate identity review completed",
                    after_state={
                        "specialist": "duplicate_identity",
                        "result": {"hypotheses": [{"cause": "POS retransmission", "verdict": "supported"}]},
                    },
                    seq=5,
                ),
                AuditEvent(
                    id="specialist-source-latest",
                    event_type="SPECIALIST_AGENT_RUN",
                    actor="specialist:source_completeness",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Source completeness review completed",
                    after_state={
                        "specialist": "source_completeness",
                        "result": {"hypotheses": [{"cause": "POS retransmission", "verdict": "supported"}]},
                    },
                    seq=6,
                ),
            ]
        )
        await db.commit()
        approved = await create_decision(
            HumanDecisionCreate(
                case_id=case_id,
                recommendation_id="r1",
                decision_type="Finance",
                decision="Approved",
                rationale="The consistent specialist rerun resolves the disagreement.",
            ),
            db,
            USER,
        )
        assert approved.decision == "Approved"

    run_with_db(scenario)


@pytest.mark.parametrize(
    "investigation_status",
    ["Pending", "In Progress", "Awaiting Evidence", "Escalation Required", "Needs Review"],
)
def test_approval_requires_a_decision_ready_investigation(investigation_status):
    async def scenario(db):
        case = await db.get(Case, "c1")
        case.investigation_status = investigation_status
        case.evidence_completeness = 100  # status is an independent decision gate
        await db.commit()

        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id="c1",
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Approved",
                    rationale="The recommendation must wait for a ready investigation.",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 409
        assert "Ready for Decision" in refused.value.detail

    run_with_db(scenario)


def test_approval_does_not_bypass_the_evidence_gate_when_evidence_is_incomplete():
    async def scenario(db):
        case = await db.get(Case, "c1")
        case.investigation_status = "Awaiting Evidence"
        case.evidence_completeness = 80
        await db.commit()

        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id="c1",
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Approved",
                    rationale="Evidence is still missing, so this must remain pending.",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 422
        assert refused.value.detail == "Policy: matching source data is incomplete"
        decisions = (
            await db.execute(select(HumanDecision).where(HumanDecision.case_id == "c1"))
        ).scalars().all()
        assert decisions == []

    run_with_db(scenario)


def test_approval_cannot_override_a_source_sync_recommendation_when_case_status_is_stale():
    async def scenario(db):
        case = await db.get(Case, "c1")
        case.investigation_status = "Ready for Decision"
        case.evidence_completeness = 100
        recommendation = await db.get(Recommendation, "r1")
        recommendation.disposition_type = "Awaiting Source Data"
        recommendation.action_class = "Source Sync Recheck"
        await db.commit()

        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id="c1",
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Approved",
                    rationale="Source data must be synchronized before this recommendation can proceed.",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 409
        assert "source data" in refused.value.detail.lower()
        assert recommendation.status == "Proposed"
        assert case.status == "In Review"
        assert not (await db.execute(select(HumanDecision))).scalars().all()

    run_with_db(scenario)


def test_open_evidence_conflict_blocks_approval_even_if_case_status_is_stale():
    async def scenario(db):
        case = await db.get(Case, "c1")
        case.investigation_status = "Ready for Decision"
        case.evidence_completeness = 100
        db.add(
            EvidenceConflict(
                id="open-conflict",
                case_id=case.id,
                investigation_id="investigation-1",
                requirement="POS journal",
                conflict_type="human_agent",
                cause="POS transaction identity",
                left_evidence={"verdict": "supported"},
                right_evidence={"verdict": "inconclusive"},
                status="Open",
            )
        )
        await db.commit()

        with pytest.raises(HTTPException) as refused:
            await create_decision(
                HumanDecisionCreate(
                    case_id="c1",
                    recommendation_id="r1",
                    decision_type="Finance",
                    decision="Approved",
                    rationale="The unresolved conflict must be reviewed first.",
                ),
                db,
                USER,
            )
        assert refused.value.status_code == 409
        assert "open evidence conflicts" in refused.value.detail.lower()
        decisions = (
            await db.execute(select(HumanDecision).where(HumanDecision.case_id == "c1"))
        ).scalars().all()
        assert decisions == []

    run_with_db(scenario)
