"""Every human decision leaves a flat signal for the judgment-rule learning loop, without affecting the decision."""

from decimal import Decimal

from apps.agents import decision_signals
from apps.agents.models import (
    DecisionSignal,
    JudgmentRule,
    JudgmentRuleApplication,
    JudgmentRuleEvidence,
    JudgmentRuleVersion,
)
from apps.cases.records import create_decision
from apps.cases.tests.test_decision_actor import USER, body, run_with_db
from models import Case, HumanDecision, Recommendation
from models import Exception as CaseException
from sqlalchemy import select


async def add_exception(db, case_id, exception_type):
    db.add(
        CaseException(
            id=f"e-{case_id}",
            case_id=case_id,
            exception_type=exception_type,
            exception_family="Tender",
            source_system="POS",
            detection_origin="rule",
            detection_rule_id="r",
            exception_amount=Decimal("4.00"),
            estimated_exposure=Decimal("4.00"),
            severity="Low",
            confidence="High",
            close_impact="None",
        )
    )
    await db.commit()


def test_a_decision_writes_one_signal_with_the_case_and_recommendation_facts():
    async def scenario(db):
        await add_exception(db, "c1", "TENDER_MISMATCH")
        saved = await create_decision(body("c1", "r1"), db, USER)
        signal = (await db.execute(select(DecisionSignal))).scalar_one()
        assert signal.human_decision_id == saved.id
        assert signal.exception_type == "TENDER_MISMATCH"
        assert (signal.case_id, signal.recommendation_id) == ("c1", "r1")
        assert (signal.store_id, signal.decision, signal.actor) == (
            "S1",
            "Rejected",
            "real.finance",
        )
        assert (signal.disposition_type, signal.action_class, signal.confidence) == (
            "Adjust",
            "Financial",
            "High",
        )
        assert signal.reason == "Not a real loss"

    run_with_db(scenario)


def test_the_case_type_stands_in_when_the_case_has_no_exception_rows():
    async def scenario(db):
        await create_decision(body("c2", "r2"), db, USER)
        assert (await db.execute(select(DecisionSignal.exception_type))).scalar_one() == "X"

    run_with_db(scenario)


def test_a_failure_while_recording_the_signal_never_blocks_the_decision(monkeypatch):
    async def broken(*_args, **_kwargs):
        raise RuntimeError("signal store unavailable")

    monkeypatch.setattr(decision_signals, "exception_type_of", broken)

    async def scenario(db):
        saved = await create_decision(body("c1", "r1"), db, USER)
        assert saved.decision == "Rejected"
        assert (await db.execute(select(HumanDecision))).scalar_one().id == saved.id
        assert (await db.execute(select(DecisionSignal))).first() is None
        recommendation = (
            await db.execute(select(Recommendation).where(Recommendation.id == "r1"))
        ).scalar_one()
        assert recommendation.status == "Rejected"
        case = (await db.execute(select(Case).where(Case.id == "c1"))).scalar_one()
        assert case.status == "Open"

    run_with_db(scenario)


def test_each_decision_is_signalled_once():
    async def scenario(db):
        await create_decision(body("c1", "r1"), db, USER)
        await create_decision(body("c2", "r2"), db, USER)
        assert len((await db.execute(select(DecisionSignal))).scalars().all()) == 2

    run_with_db(scenario)


def test_judgment_rule_tables_exist_with_versioning_provenance_and_application_history():
    async def scenario(db):
        rule = JudgmentRule(
            id="j1", rule_key="J-1", exception_type="TENDER_MISMATCH", created_by="auditor"
        )
        db.add(rule)
        await db.flush()
        db.add_all(
            [
                JudgmentRuleVersion(
                    id="v1",
                    rule_id="j1",
                    version=1,
                    text="Prefer timing difference",
                    edited_by="auditor",
                ),
                JudgmentRuleEvidence(
                    id="ev1",
                    rule_id="j1",
                    decision_signal_id="s1",
                    case_id="c1",
                    relation="supports",
                ),
                JudgmentRuleApplication(
                    id="a1",
                    rule_id="j1",
                    rule_version=1,
                    case_id="c1",
                    recommendation_id="r1",
                    effect="preferred_cause",
                ),
            ]
        )
        await db.commit()
        stored = (await db.execute(select(JudgmentRule))).scalar_one()
        assert (
            stored.state == "Candidate"
            and stored.current_version == 1
            and stored.origin == "learned"
        )
        assert (
            await db.execute(select(JudgmentRuleVersion.text))
        ).scalar_one() == "Prefer timing difference"

    run_with_db(scenario)


def test_deciding_a_recommendation_a_rule_shaped_records_the_outcome_and_a_contradiction():
    from apps.agents import judgment_rules
    from apps.agents.models import JudgmentRuleApplication, JudgmentRuleEvidence

    async def scenario(db):
        rule = await judgment_rules.create_rule(
            db,
            exception_type="X",
            scope={},
            guidance={
                "proposed_disposition": "Adjust",
                "proposed_action_class": "Financial",
                "proposed_workflow": "w",
            },
            text="steer",
            actor="auditor",
        )
        await judgment_rules.promote_rule(db, rule.id, "auditor")
        version = await judgment_rules.current_version(db, rule)
        await judgment_rules.record_application(db, rule, version, "c1", "r1", "proposed_action")
        await db.commit()
        await create_decision(body("c1", "r1"), db, USER)  # Rejected
        application = (await db.execute(select(JudgmentRuleApplication))).scalar_one()
        assert application.outcome == "rejected" and application.decided_at is not None
        evidence = (await db.execute(select(JudgmentRuleEvidence))).scalar_one()
        assert (evidence.rule_id, evidence.relation, evidence.case_id) == (
            rule.id,
            "contradicts",
            "c1",
        )

    run_with_db(scenario)


def test_a_bulk_approval_is_captured_as_a_decision_signal(monkeypatch):
    """Bulk approve and escalate are auditor decisions too, so the learning loop must see them."""
    from apps.agents.bulk_actions import execute_bulk_action
    from apps.cases.models import Case, Recommendation
    from apps.cases.models import Exception as CaseException
    from integrations.ontology.ontology_integration import integration

    async def no_rules():
        return frozenset()

    monkeypatch.setattr(integration, "refresh", no_rules)

    async def scenario(db):
        db.add(
            Case(
                id="b1",
                case_number="C-b1",
                case_type="TENDER_MISMATCH",
                status="In Review",
                business_date="2026-12-01",
                store_id="S1",
                currency="USD",
                total_exception_amount=Decimal("4.00"),
                investigation_status="Ready for Decision",
                evidence_completeness=100,
            )
        )
        db.add(
            CaseException(
                id="be1",
                case_id="b1",
                exception_type="TENDER_MISMATCH",
                exception_family="Tender",
                source_system="pos",
                detection_origin="rule",
                detection_rule_id="R",
                exception_amount=Decimal("4.00"),
                estimated_exposure=Decimal("4.00"),
                severity="Low",
                confidence="High",
                close_impact="None",
            )
        )
        db.add(
            Recommendation(
                id="br1",
                case_id="b1",
                investigation_id="i",
                disposition_type="Adjust",
                action_class="Financial",
                expected_workflow="adjust",
                confidence="High",
                financial_impact=Decimal("4.00"),
            )
        )
        await db.commit()
        case = await db.get(Case, "b1")
        result = await execute_bulk_action(
            db, "approve", {}, [case], {"user": "fin", "role": "finance"}, "fin", False
        )
        assert result["ok"] == 1, result
        signals = (await db.execute(select(DecisionSignal))).scalars().all()
        assert [(s.exception_type, s.decision, s.actor) for s in signals] == [
            ("TENDER_MISMATCH", "Approved", "fin")
        ]

    run_with_db(scenario)
