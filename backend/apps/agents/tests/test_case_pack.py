"""The case review pack gathers rule checks, findings, learned rules and the approval verdict in one read."""

import asyncio
from datetime import date
from decimal import Decimal

import httpx
from apps.agents import judgment_rules
from apps.agents.case_pack_routes import router
from apps.cases.models import Case, Recommendation
from apps.cases.models import Exception as CaseException
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_pack_lists_the_rule_check_the_learned_rule_and_why_a_person_is_needed():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as c:
                await c.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    Case(
                        id="c1",
                        case_number="C-1",
                        case_type="TENDER_MISMATCH",
                        business_date=str(date(2026, 12, 1)),
                        store_id="S1",
                        currency="USD",
                        total_exception_amount=Decimal("4.00"),
                        evidence_completeness=100,
                    )
                )
                db.add(
                    CaseException(
                        id="e1",
                        case_id="c1",
                        exception_type="TENDER_MISMATCH",
                        exception_family="Tender",
                        source_system="pos",
                        detection_origin="rule",
                        detection_rule_id="TRAN_OUT_BAL",
                        detection_rule_name="Out of balance",
                        exception_amount=Decimal("4.00"),
                        estimated_exposure=Decimal("4.00"),
                        severity="Low",
                        confidence="High",
                        close_impact="None",
                    )
                )
                db.add(
                    Recommendation(
                        id="r1",
                        case_id="c1",
                        investigation_id="i1",
                        disposition_type="Adjust",
                        action_class="Financial",
                        expected_workflow="adjust",
                        confidence="High",
                    )
                )
                rule = await judgment_rules.create_rule(
                    db,
                    exception_type="TENDER_MISMATCH",
                    scope={},
                    guidance={
                        "proposed_disposition": "Adjust",
                        "proposed_action_class": "Financial",
                    },
                    text="Small variances are timing.",
                    actor="a",
                )
                version = await judgment_rules.current_version(db, rule)
                await judgment_rules.record_application(db, rule, version, "c1", "r1", "agrees")
                await db.commit()
            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "a@example.test", "role": "analyst"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                pack = (await client.get("/api/agent/case-pack/c1")).json()
                assert (await client.get("/api/agent/case-pack/nope")).status_code == 404
            assert pack["rule_checks"][0]["rule_id"] == "TRAN_OUT_BAL"
            assert pack["recommendation"]["disposition"] == "Adjust"
            assert pack["approval"]["mode"] == "needs_approval"
            assert pack["handled_automatically"] is False
            assert pack["learned_rules"][0]["effect"] == "agrees"
        finally:
            await engine.dispose()

    asyncio.run(go())
