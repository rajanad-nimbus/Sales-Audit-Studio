"""Approval policy: a person approves by default; automatic handling needs a second person, limits and clean evidence."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from apps.agents import agent_settings, approval_policies
from apps.agents.approval_routes import router
from apps.agents.models import ApprovalPolicy, DecisionSignal
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI, HTTPException
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

ON = {**agent_settings.defaults(), "approval_bypass_enabled": True}
OFF = agent_settings.defaults()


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


def case(amount="4.00", status="Ready for Decision", completeness=100):
    return SimpleNamespace(
        id="c1",
        total_exception_amount=Decimal(amount),
        currency="USD",
        store_id="S1",
        investigation_status=status,
        evidence_completeness=completeness,
        amount_needs_review=False,
    )


def rec(confidence="High", disposition="Adjust"):
    return SimpleNamespace(id="r1", confidence=confidence, disposition_type=disposition)


async def auto_policy(db, settings=ON, scope=None, max_amount=10, daily_cap=2):
    policy = await approval_policies.set_policy(
        db,
        exception_type="TENDER_MISMATCH",
        scope=scope or {},
        mode="auto",
        max_amount=max_amount,
        daily_cap=daily_cap,
        actor="auditor.one",
        settings=settings,
    )
    await approval_policies.approve_request(db, policy.id, "manager.two", settings)
    return policy


def test_by_default_a_scenario_needs_a_person_and_the_new_settings_default_off():
    assert (
        OFF["approval_bypass_enabled"] is False and OFF["bypass_requires_second_approver"] is True
    )

    async def scenario(db):
        result = await approval_policies.evaluate(db, case(), "TENDER_MISMATCH", rec(), ON)
        assert result["mode"] == "needs_approval" and result["policy_id"] is None

    run_with_db(scenario)


def test_automatic_handling_needs_a_different_person_to_approve():
    async def scenario(db):
        policy = await approval_policies.set_policy(
            db,
            exception_type="TENDER_MISMATCH",
            scope={},
            mode="auto",
            max_amount=10,
            daily_cap=5,
            actor="auditor.one",
            settings=ON,
        )
        assert policy.mode == "needs_approval" and policy.requested_mode == "auto"
        with pytest.raises(HTTPException) as same:
            await approval_policies.approve_request(db, policy.id, "auditor.one", ON)
        assert same.value.status_code == 403
        await approval_policies.approve_request(db, policy.id, "manager.two", ON)
        assert (policy.mode, policy.approved_by) == ("auto", "manager.two")
        events = {e.event_type for e in (await db.execute(select(AuditEvent))).scalars()}
        assert {"APPROVAL_POLICY_AUTO_REQUESTED", "APPROVAL_POLICY_AUTO_APPROVED"} <= events

    run_with_db(scenario)


def test_the_second_approver_can_be_switched_off_by_setting():
    async def scenario(db):
        settings = {**ON, "bypass_requires_second_approver": False}
        policy = await approval_policies.set_policy(
            db,
            exception_type="TENDER_MISMATCH",
            scope={},
            mode="auto",
            max_amount=10,
            daily_cap=5,
            actor="auditor.one",
            settings=settings,
        )
        assert policy.mode == "auto"

    run_with_db(scenario)


def test_an_automatic_policy_needs_limits():
    async def scenario(db):
        with pytest.raises(HTTPException):
            await approval_policies.set_policy(
                db,
                exception_type="X",
                scope={},
                mode="auto",
                max_amount=None,
                daily_cap=None,
                actor="a",
                settings=ON,
            )

    run_with_db(scenario)


def test_a_clean_case_inside_the_limits_is_handled_automatically():
    async def scenario(db):
        policy = await auto_policy(db)
        result = await approval_policies.evaluate(db, case(), "TENDER_MISMATCH", rec(), ON)
        assert result == {"mode": "auto", "reasons": [], "policy_id": policy.id}

    run_with_db(scenario)


@pytest.mark.parametrize(
    "case_args,rec_args,settings,expected",
    [
        ({"amount": "50.00"}, {}, ON, "above the"),
        ({}, {"confidence": "Low"}, ON, "not high confidence"),
        ({}, {"disposition": "Request Evidence"}, ON, "asking for evidence"),
        ({"status": "Awaiting Evidence"}, {}, ON, "not ready"),
        ({"completeness": 80}, {}, ON, "incomplete"),
        ({}, {}, OFF, "switched off"),
    ],
)
def test_bypass_never_applies_when_the_evidence_or_limits_say_no(
    case_args, rec_args, settings, expected
):
    async def scenario(db):
        await auto_policy(db)
        result = await approval_policies.evaluate(
            db, case(**case_args), "TENDER_MISMATCH", rec(**rec_args), settings
        )
        assert result["mode"] == "needs_approval" and any(
            expected in r for r in result["reasons"]
        ), result

    run_with_db(scenario)


def test_the_daily_cap_sends_the_case_to_a_person():
    async def scenario(db):
        policy = await auto_policy(db, daily_cap=1)
        await approval_policies.record_use(db, policy.id, case(), rec())
        result = await approval_policies.evaluate(db, case(), "TENDER_MISMATCH", rec(), ON)
        assert "daily cap" in " ".join(result["reasons"])
        uses = await approval_policies._auto_uses_today(db, policy, datetime.now(UTC))
        assert uses == 1

    run_with_db(scenario)


def test_narrowing_is_immediate_widening_asks_again_and_disable_needs_no_second_person():
    async def scenario(db):
        policy = await auto_policy(db, max_amount=10, daily_cap=5)
        await approval_policies.set_policy(
            db,
            exception_type="TENDER_MISMATCH",
            scope={},
            mode="auto",
            max_amount=5,
            daily_cap=3,
            actor="a",
            settings=ON,
        )
        assert (policy.mode, policy.max_amount, policy.daily_cap) == (
            "auto",
            Decimal("5"),
            3,
        )  # lowered, still auto
        await approval_policies.set_policy(
            db,
            exception_type="TENDER_MISMATCH",
            scope={},
            mode="auto",
            max_amount=50,
            daily_cap=3,
            actor="a",
            settings=ON,
        )
        assert (
            policy.mode == "needs_approval" and policy.requested_mode == "auto"
        )  # raised: asks again
        await approval_policies.approve_request(db, policy.id, "manager.two", ON)
        assert policy.mode == "auto" and policy.max_amount == Decimal("50")
        await approval_policies.disable_policy(db, policy.id, "auditor.one", "too many overrides")
        assert policy.mode == "needs_approval" and policy.disabled_reason == "too many overrides"
        result = await approval_policies.evaluate(db, case(), "TENDER_MISMATCH", rec(), ON)
        assert result["mode"] == "needs_approval"

    run_with_db(scenario)


def signal(n, decision="Approved", amount="4.00", disposition="Adjust"):
    return DecisionSignal(
        id=f"s{n}",
        human_decision_id=f"h{n}",
        case_id=f"c{n}",
        recommendation_id=f"r{n}",
        exception_type="TENDER_MISMATCH",
        store_id="S1",
        currency="USD",
        amount=Decimal(amount),
        disposition_type=disposition,
        action_class="Financial",
        confidence="High",
        decision=decision,
        actor="a",
        decided_at=datetime.now(UTC) - timedelta(days=1),
    )


def test_a_bypass_is_offered_only_after_enough_unchanged_approvals_with_no_override():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 10)])
        await db.commit()
        assert await approval_policies.offers(db, OFF) == []  # nine: below the ten asked for
        db.add(signal(10))
        await db.commit()
        offered = await approval_policies.offers(db, OFF)
        assert (
            len(offered) == 1
            and offered[0]["approvals"] == 10
            and offered[0]["exception_type"] == "TENDER_MISMATCH"
        )
        db.add(signal(11, decision="Rejected"))
        await db.commit()
        assert await approval_policies.offers(db, OFF) == []  # one override withdraws the offer

    run_with_db(scenario)


def test_the_offer_goes_away_once_the_scenario_is_automatic():
    async def scenario(db):
        db.add_all([signal(n) for n in range(1, 11)])
        await db.commit()
        offered = (await approval_policies.offers(db, OFF))[0]
        policy = await approval_policies.set_policy(
            db,
            exception_type=offered["exception_type"],
            scope=offered["scope"],
            mode="auto",
            max_amount=10,
            daily_cap=5,
            actor="a",
            settings=ON,
        )
        await approval_policies.approve_request(db, policy.id, "b", ON)
        assert await approval_policies.offers(db, OFF) == []

    run_with_db(scenario)


def test_the_approval_policy_api_enforces_roles_and_the_second_approver():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            who = {"user": "auditor.one", "role": "analyst"}

            async def identity():
                return dict(who)

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t"
            ) as client:
                body = {
                    "exception_type": "TENDER_MISMATCH",
                    "mode": "auto",
                    "max_amount": 10,
                    "daily_cap": 5,
                }
                made = (await client.post("/api/agent/approval-policies", json=body)).json()
                assert made["mode"] == "needs_approval" and made["pending_request"] is True
                assert (
                    await client.post(f"/api/agent/approval-policies/{made['id']}/approve")
                ).status_code == 403
                who.update(user="manager.two", role="analyst")
                approved = (
                    await client.post(f"/api/agent/approval-policies/{made['id']}/approve")
                ).json()
                assert approved["mode"] == "auto"
                who.update(user="cfo", role="finance")
                assert (await client.get("/api/agent/approval-policies")).status_code == 200
                assert (
                    await client.post("/api/agent/approval-policies", json=body)
                ).status_code == 403
                who.update(user="auditor.one", role="analyst")
                assert (
                    await client.post(
                        f"/api/agent/approval-policies/{made['id']}/disable", json={"reason": ""}
                    )
                ).status_code == 422
                off = (
                    await client.post(
                        f"/api/agent/approval-policies/{made['id']}/disable",
                        json={"reason": "overrides"},
                    )
                ).json()
                assert off["mode"] == "needs_approval"
                assert (await client.get("/api/agent/approval-policies/auto-handled")).json() == {
                    "uses": []
                }
                async with sessions() as db:
                    assert (
                        await db.execute(select(ApprovalPolicy))
                    ).scalar_one().disabled_reason == "overrides"
        finally:
            await engine.dispose()

    asyncio.run(run())


async def seed_case(db, case_id="c9", amount="4.00", status="Proposed"):
    from apps.cases.models import Case, Recommendation

    db.add(
        Case(
            id=case_id,
            case_number=f"C-{case_id}",
            case_type="TENDER_MISMATCH",
            business_date="2026-12-01",
            store_id="S1",
            currency="USD",
            total_exception_amount=Decimal(amount),
            investigation_status="Ready for Decision",
            evidence_completeness=100,
        )
    )
    db.add(
        Recommendation(
            id=f"r-{case_id}",
            case_id=case_id,
            investigation_id="i1",
            disposition_type="Adjust",
            action_class="Financial",
            expected_workflow="adjust",
            confidence="High",
            financial_impact=Decimal(amount),
            status=status,
        )
    )
    await db.flush()
    return await db.get(Case, case_id), await db.get(Recommendation, f"r-{case_id}")


def test_an_automatic_approval_opens_a_workflow_and_can_be_undone_until_it_is_reported(monkeypatch):
    from apps.cases.models import Workflow
    from integrations.ontology.ontology_integration import integration

    async def no_rules():
        return frozenset()

    monkeypatch.setattr(integration, "refresh", no_rules)
    settings = {**ON, "auto_review_sample_rate": 0.0}

    async def scenario(db):
        await auto_policy(db, settings)
        c, r = await seed_case(db)
        use = await approval_policies.auto_handle(db, c, "TENDER_MISMATCH", r, settings)
        assert use is not None and r.status == "Approved" and c.status == "Resolving"
        # An automatic approval is not an auditor's evidence, so it must not feed the learning loop.
        assert (await db.execute(select(DecisionSignal))).scalars().first() is None
        wf = (await db.execute(select(Workflow))).scalar_one()
        assert wf.state == "Pending"
        undone = await approval_policies.undo_auto(db, c.id, "auditor.one", "Wrong store")
        assert undone.undone_by == "auditor.one"
        assert (r.status, c.status, wf.state) == ("Proposed", "Open", "Cancelled")
        with pytest.raises(HTTPException) as again:
            await approval_policies.undo_auto(db, c.id, "auditor.one", "twice")
        assert again.value.status_code == 404

    run_with_db(scenario)


def test_undo_is_refused_once_the_action_was_reported(monkeypatch):
    from apps.cases.models import Workflow
    from integrations.ontology.ontology_integration import integration

    async def no_rules():
        return frozenset()

    monkeypatch.setattr(integration, "refresh", no_rules)
    settings = {**ON, "auto_review_sample_rate": 0.0}

    async def scenario(db):
        await auto_policy(db, settings)
        c, r = await seed_case(db)
        await approval_policies.auto_handle(db, c, "TENDER_MISMATCH", r, settings)
        (await db.execute(select(Workflow))).scalar_one().state = "Reported"
        with pytest.raises(HTTPException) as late:
            await approval_policies.undo_auto(db, c.id, "a", "late")
        assert late.value.status_code == 409

    run_with_db(scenario)


def test_the_bypass_switch_the_limit_and_the_spot_check_each_keep_a_person_in_the_loop(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    async def no_rules():
        return frozenset()

    monkeypatch.setattr(integration, "refresh", no_rules)

    async def scenario(db):
        await auto_policy(db, ON)
        big, big_rec = await seed_case(db, "big", amount="500.00")
        assert await approval_policies.auto_handle(db, big, "TENDER_MISMATCH", big_rec, ON) is None
        off, off_rec = await seed_case(db, "off")
        assert await approval_policies.auto_handle(db, off, "TENDER_MISMATCH", off_rec, OFF) is None
        sampled, sampled_rec = await seed_case(db, "spot")
        all_sampled = {**ON, "auto_review_sample_rate": 1.0}
        assert (
            await approval_policies.auto_handle(
                db, sampled, "TENDER_MISMATCH", sampled_rec, all_sampled
            )
            is None
        )
        assert sampled_rec.status == "Proposed"

    run_with_db(scenario)
