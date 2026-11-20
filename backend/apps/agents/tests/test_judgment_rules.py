"""Judgment rules: learned from agreeing decisions, promoted by a person, versioned, and flagged when they keep losing."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.agents import agent_settings, judgment_rules
from apps.agents.models import (
    DecisionSignal,
    JudgmentRule,
    JudgmentRuleApplication,
    JudgmentRuleEvidence,
)
from fastapi import HTTPException
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

SETTINGS = {**agent_settings.defaults()}


def run_with_db(scenario):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(go())


def signal(
    n,
    decision="Approved",
    amount="4.00",
    exception_type="TENDER_MISMATCH",
    disposition="Adjust",
    action="Financial",
):
    return DecisionSignal(
        id=f"s{n}",
        human_decision_id=f"h{n}",
        case_id=f"c{n}",
        recommendation_id=f"r{n}",
        exception_type=exception_type,
        store_id="S1",
        currency="USD",
        amount=Decimal(amount),
        disposition_type=disposition,
        action_class=action,
        confidence="High",
        decision=decision,
        actor="auditor",
        decided_at=datetime.now(UTC),
    )


def test_defaults_keep_judgment_rules_off_and_every_threshold_configurable():
    assert SETTINGS["judgment_rules_enabled"] is False
    for key in (
        "distill_min_support",
        "distill_min_agreement",
        "distill_window_days",
        "rule_contradiction_ratio",
    ):
        assert key in SETTINGS
    assert agent_settings.validate({"distill_min_support": 3, "distill_min_agreement": 0.9}) == {
        "distill_min_support": 3,
        "distill_min_agreement": 0.9,
    }
    for bad in (
        {"distill_min_support": 1},
        {"distill_min_agreement": 0.2},
        {"judgment_rules_enabled": "yes"},
    ):
        with pytest.raises(HTTPException):
            agent_settings.validate(bad)


def test_enough_agreeing_decisions_become_one_candidate_with_provenance():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        created = await judgment_rules.distill(db, SETTINGS)
        await db.commit()
        assert len(created) == 1
        rule = created[0]
        assert (rule.state, rule.origin, rule.created_by) == ("Candidate", "learned", "distiller")
        version = await judgment_rules.current_version(db, rule)
        assert version.guidance == {
            "proposed_disposition": "Adjust",
            "proposed_action_class": "Financial",
        }
        assert version.scope == {"amount_min": 0.0, "amount_max": 10.0}
        assert "TENDER_MISMATCH" in version.text and "5 of 5" in version.text
        relations = (await db.execute(select(JudgmentRuleEvidence.relation))).scalars().all()
        assert relations == ["supports"] * 5

    run_with_db(scenario)


def test_too_few_or_too_mixed_decisions_do_not_become_a_rule():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 5)])  # four: below the support of five
        await db.commit()
        assert await judgment_rules.distill(db, SETTINGS) == []
        db.add_all([signal(n, decision="Rejected") for n in range(5, 12)])  # now 4 of 11 agree
        await db.commit()
        assert await judgment_rules.distill(db, SETTINGS) == []

    run_with_db(scenario)


def test_thresholds_come_from_settings_and_rerunning_never_duplicates():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 4)])
        await db.commit()
        low = {**SETTINGS, "distill_min_support": 3}
        first = await judgment_rules.distill(db, low)
        await db.commit()
        second = await judgment_rules.distill(db, low)
        await db.commit()
        assert len(first) == 1 and second == []
        assert len((await db.execute(select(JudgmentRule))).scalars().all()) == 1
        assert len((await db.execute(select(JudgmentRuleEvidence))).scalars().all()) == 3

    run_with_db(scenario)


def test_patterns_are_kept_apart_by_exception_type_and_amount_band():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        db.add_all([signal(n, amount="50.00") for n in range(6, 11)])
        db.add_all([signal(n, exception_type="TAX_MISMATCH") for n in range(11, 16)])
        await db.commit()
        created = await judgment_rules.distill(db, SETTINGS)
        assert len(created) == 3

    run_with_db(scenario)


def test_a_drafter_words_the_rule_but_counting_still_decides():
    async def scenario(db):
        async def drafter(group):
            return f"Drafted: approve {group['disposition_type']}"

        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        rule = (await judgment_rules.distill(db, SETTINGS, drafter=drafter))[0]
        assert (await judgment_rules.current_version(db, rule)).text == "Drafted: approve Adjust"
        db2 = [signal(n) for n in range(20, 22)]
        db.add_all(db2)
        await db.commit()
        assert (
            await judgment_rules.distill(db, SETTINGS, drafter=drafter) == []
        )  # a drafter cannot lower the bar

    run_with_db(scenario)


def test_only_a_person_promotes_edits_add_versions_and_retire_is_final():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        rule = (await judgment_rules.distill(db, SETTINGS))[0]
        assert (
            await judgment_rules.match_rules(db, _case(), "TENDER_MISMATCH") == []
        )  # a Candidate is not used
        await judgment_rules.promote_rule(db, rule.id, "auditor.one")
        assert (rule.state, rule.promoted_by) == ("Active", "auditor.one")
        with pytest.raises(HTTPException):
            await judgment_rules.promote_rule(db, rule.id, "auditor.one")  # already Active
        v1 = await judgment_rules.current_version(db, rule)
        await judgment_rules.edit_rule(
            db,
            rule.id,
            scope=None,
            guidance=None,
            text="Edited wording",
            note="clearer",
            actor="auditor.two",
        )
        assert (
            rule.current_version == 2 and rule.state == "Candidate"
        )  # an edit must be promoted again
        assert (await judgment_rules.current_version(db, rule)).text == "Edited wording"
        assert v1.text != "Edited wording" and v1.version == 1  # the old version is unchanged
        await judgment_rules.promote_rule(db, rule.id, "auditor.two")
        await judgment_rules.retire_rule(db, rule.id, "auditor.two")
        assert rule.state == "Retired"
        with pytest.raises(HTTPException):
            await judgment_rules.edit_rule(
                db, rule.id, scope=None, guidance=None, text="x", note=None, actor="a"
            )
        events = {e.event_type for e in (await db.execute(select(AuditEvent))).scalars()}
        assert {
            "JUDGMENT_RULE_CREATED",
            "JUDGMENT_RULE_PROMOTED",
            "JUDGMENT_RULE_EDITED",
            "JUDGMENT_RULE_RETIRED",
        } <= events

    run_with_db(scenario)


def _case(amount="4.00", currency="USD", store="S1"):
    class Case:
        id = "case-1"
        total_exception_amount = Decimal(amount)

    Case.currency, Case.store_id = currency, store
    return Case


def test_matching_uses_scope_and_only_active_rules():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        rule = (await judgment_rules.distill(db, SETTINGS))[0]
        assert (
            await judgment_rules.match_rules(db, _case(), "TENDER_MISMATCH") == []
        )  # a Candidate is not used
        await judgment_rules.promote_rule(db, rule.id, "auditor")
        assert [
            r.id for r, _ in await judgment_rules.match_rules(db, _case(), "TENDER_MISMATCH")
        ] == [rule.id]
        assert (
            await judgment_rules.match_rules(db, _case(amount="500.00"), "TENDER_MISMATCH") == []
        )  # outside the band
        assert await judgment_rules.match_rules(db, _case(), "TAX_MISMATCH") == []

    run_with_db(scenario)


def test_overrides_flag_an_active_rule_for_review_and_it_stops_matching():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        rule = (await judgment_rules.distill(db, SETTINGS))[0]
        await db.commit()
        await judgment_rules.promote_rule(db, rule.id, "auditor")
        version = await judgment_rules.current_version(db, rule)
        for n in range(20, 23):
            overridden = signal(n, decision="Rejected")
            db.add(overridden)
            await db.flush()
            await judgment_rules.record_application(
                db, rule, version, f"c{n}", f"r{n}", "proposed_action"
            )
            await judgment_rules.record_outcome(db, f"r{n}", "Rejected", overridden, SETTINGS)
        assert rule.state == "Review"
        outcomes = (await db.execute(select(JudgmentRuleApplication.outcome))).scalars().all()
        assert outcomes == ["rejected"] * 3
        assert await judgment_rules.match_rules(db, _case(), "TENDER_MISMATCH") == []
        flagged = (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.event_type == "JUDGMENT_RULE_FLAGGED")
                )
            )
            .scalars()
            .all()
        )
        assert len(flagged) == 1

    run_with_db(scenario)


def test_accepted_recommendations_count_for_the_rule_and_never_flag_it():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 6)])
        await db.commit()
        rule = (await judgment_rules.distill(db, SETTINGS))[0]
        await judgment_rules.promote_rule(db, rule.id, "auditor")
        version = await judgment_rules.current_version(db, rule)
        for n in range(20, 24):
            approved = signal(n)
            db.add(approved)
            await db.flush()
            await judgment_rules.record_application(
                db, rule, version, f"c{n}", f"r{n}", "proposed_action"
            )
            await judgment_rules.record_outcome(db, f"r{n}", "Approved", approved, SETTINGS)
        assert rule.state == "Active"

    run_with_db(scenario)


# ---- applying rules to a recommendation ----------------------------------------------------------------------


class Rec:
    def __init__(
        self,
        disposition="Adjust",
        action="Financial",
        workflow="Post an adjustment",
        confidence="High",
    ):
        self.id = "rec-1"
        self.disposition_type, self.action_class = disposition, action
        self.expected_workflow, self.confidence = workflow, confidence


ON = {**SETTINGS, "judgment_rules_enabled": True}


@pytest.fixture(autouse=True)
def proposing_agent(monkeypatch):
    """Most failure classes default to collect-only; these tests are about an agent that proposes."""
    monkeypatch.setattr(judgment_rules.nimbus, "agent_level", lambda _type: "propose")


async def active_rule(
    db, guidance, scope=None, text="rule", exception_type="TENDER_MISMATCH", actor="auditor"
):
    rule = await judgment_rules.create_rule(
        db,
        exception_type=exception_type,
        scope=scope or {"amount_min": 0, "amount_max": 10},
        guidance=guidance,
        text=text,
        actor=actor,
    )
    await judgment_rules.promote_rule(db, rule.id, actor)
    return rule


STEER = {
    "proposed_disposition": "Write Off",
    "proposed_action_class": "Financial",
    "proposed_workflow": "Write off the variance",
}


def test_a_rule_does_nothing_while_judgment_rules_are_off():
    async def scenario(db):
        await active_rule(db, STEER)
        rec = Rec()
        assert (
            await judgment_rules.apply_to_recommendation(
                db, _case(), "TENDER_MISMATCH", rec, SETTINGS
            )
            == []
        )
        assert rec.disposition_type == "Adjust"

    run_with_db(scenario)


def test_an_active_rule_steers_the_recommendation_and_the_use_is_recorded_and_audited():
    async def scenario(db):
        rule = await active_rule(db, STEER)
        rec = Rec()
        applications = await judgment_rules.apply_to_recommendation(
            db, _case(), "TENDER_MISMATCH", rec, ON
        )
        assert (rec.disposition_type, rec.action_class, rec.expected_workflow) == (
            "Write Off",
            "Financial",
            "Write off the variance",
        )
        assert [(a.rule_id, a.rule_version, a.effect) for a in applications] == [
            (rule.id, 1, "proposed_action")
        ]
        stored = (await db.execute(select(JudgmentRuleApplication))).scalars().all()
        assert (
            len(stored) == 1
            and stored[0].recommendation_id == "rec-1"
            and stored[0].outcome is None
        )
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.event_type == "JUDGMENT_RULES_APPLIED")
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1

    run_with_db(scenario)


def test_a_rule_that_agrees_changes_nothing_but_is_still_cited():
    async def scenario(db):
        await active_rule(
            db,
            {
                "proposed_disposition": "Adjust",
                "proposed_action_class": "Financial",
                "proposed_workflow": "Post an adjustment",
            },
        )
        rec = Rec()
        applications = await judgment_rules.apply_to_recommendation(
            db, _case(), "TENDER_MISMATCH", rec, ON
        )
        assert [a.effect for a in applications] == ["agrees"] and rec.disposition_type == "Adjust"

    run_with_db(scenario)


def test_a_handoff_rule_routes_to_a_person_and_wins_over_a_steering_rule():
    async def scenario(db):
        await active_rule(db, STEER, text="steer")
        await active_rule(
            db, {"handoff": True}, scope={"amount_min": 0, "amount_max": 5}, text="handoff"
        )
        rec = Rec()
        applications = await judgment_rules.apply_to_recommendation(
            db, _case(), "TENDER_MISMATCH", rec, ON
        )
        assert (rec.disposition_type, rec.action_class) == ("Escalation", "Manual Review")
        assert sorted(a.effect for a in applications) == ["handoff", "superseded"]

    run_with_db(scenario)


def test_a_rule_never_overrides_an_agent_that_is_not_ready_or_only_collects(monkeypatch):
    async def scenario(db):
        await active_rule(db, STEER)
        for rec in (
            Rec(disposition="Request Evidence", action="Evidence Retrieval"),
            Rec(disposition="Escalation", action="Manual Review"),
            Rec(confidence="Low"),
        ):
            before = (rec.disposition_type, rec.action_class)
            assert (
                await judgment_rules.apply_to_recommendation(
                    db, _case(), "TENDER_MISMATCH", rec, ON
                )
                == []
            )
            assert (rec.disposition_type, rec.action_class) == before
        monkeypatch.setattr(judgment_rules.nimbus, "agent_level", lambda _type: "collect")
        rec = Rec()
        assert (
            await judgment_rules.apply_to_recommendation(db, _case(), "TENDER_MISMATCH", rec, ON)
            == []
        )
        assert rec.disposition_type == "Adjust"

    run_with_db(scenario)


def test_a_rule_outside_its_scope_or_for_another_type_is_not_applied():
    async def scenario(db):
        await active_rule(db, STEER)
        rec = Rec()
        assert (
            await judgment_rules.apply_to_recommendation(
                db, _case(amount="500.00"), "TENDER_MISMATCH", rec, ON
            )
            == []
        )
        assert (
            await judgment_rules.apply_to_recommendation(db, _case(), "TAX_MISMATCH", rec, ON) == []
        )
        assert rec.disposition_type == "Adjust"

    run_with_db(scenario)
