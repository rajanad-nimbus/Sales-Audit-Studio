"""The judgment-rule API: who may read and write, and the full create, edit, promote and retire flow."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from apps.agents.judgment_routes import router
from apps.agents.models import DecisionSignal
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

RULE = {
    "exception_type": "TENDER_MISMATCH",
    "scope": {"amount_min": 0, "amount_max": 10},
    "guidance": {"proposed_disposition": "Adjust", "proposed_action_class": "Financial"},
    "text": "Small tender variances are usually timing differences.",
}


def with_api(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            who = {"role": "analyst"}

            async def identity():
                return {"user": f"{who['role']}@example.test", "role": who["role"]}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                await scenario(client, who, sessions)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_a_sales_auditor_runs_the_whole_rule_lifecycle_and_each_step_is_audited():
    async def scenario(client, who, sessions):
        created = (await client.post("/api/agent/judgment-rules", json=RULE)).json()
        assert (
            created["state"] == "Candidate"
            and created["version"] == 1
            and created["origin"] == "manual"
        )
        rule_id = created["id"]
        edited = (
            await client.post(
                f"/api/agent/judgment-rules/{rule_id}/versions",
                json={"text": "Clearer wording.", "change_note": "tone"},
            )
        ).json()
        assert edited["version"] == 2 and [v["version"] for v in edited["versions"]] == [1, 2]
        promoted = (await client.post(f"/api/agent/judgment-rules/{rule_id}/promote")).json()
        assert promoted["state"] == "Active" and promoted["promoted_by"] == "analyst@example.test"
        assert (
            await client.post(f"/api/agent/judgment-rules/{rule_id}/promote")
        ).status_code == 409
        listing = (await client.get("/api/agent/judgment-rules?state=Active")).json()
        assert listing["totals"]["Active"] == 1 and [r["id"] for r in listing["rules"]] == [rule_id]
        retired = (await client.post(f"/api/agent/judgment-rules/{rule_id}/retire")).json()
        assert retired["state"] == "Retired"
        assert (
            await client.post(f"/api/agent/judgment-rules/{rule_id}/versions", json={"text": "x"})
        ).status_code == 409
        async with sessions() as db:
            events = [
                e.event_type
                for e in (await db.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars()
            ]
        assert {
            "JUDGMENT_RULE_CREATED",
            "JUDGMENT_RULE_EDITED",
            "JUDGMENT_RULE_PROMOTED",
            "JUDGMENT_RULE_RETIRED",
        } <= set(events)

    with_api(scenario)


def test_finance_and_it_can_read_rules_but_only_sales_auditors_change_them():
    async def scenario(client, who, sessions):
        rule_id = (await client.post("/api/agent/judgment-rules", json=RULE)).json()["id"]
        for role in ("finance", "it"):
            who["role"] = role
            assert (await client.get("/api/agent/judgment-rules")).status_code == 200
            assert (await client.get(f"/api/agent/judgment-rules/{rule_id}")).status_code == 200
            assert (await client.post("/api/agent/judgment-rules", json=RULE)).status_code == 403
            assert (
                await client.post(f"/api/agent/judgment-rules/{rule_id}/promote")
            ).status_code == 403
            assert (
                await client.post(f"/api/agent/judgment-rules/{rule_id}/retire")
            ).status_code == 403
            assert (await client.post("/api/agent/judgment-rules/distill/run")).status_code == 403
        who["role"] = "viewer"
        assert (await client.get("/api/agent/judgment-rules")).status_code == 403

    with_api(scenario)


def test_the_distiller_endpoint_creates_candidates_from_recorded_decisions():
    async def scenario(client, who, sessions):
        async with sessions() as db:
            db.add_all(
                DecisionSignal(
                    id=f"s{n}",
                    human_decision_id=f"h{n}",
                    case_id=f"c{n}",
                    recommendation_id=f"r{n}",
                    exception_type="TENDER_MISMATCH",
                    store_id="S1",
                    currency="USD",
                    amount=Decimal("4.00"),
                    disposition_type="Adjust",
                    action_class="Financial",
                    confidence="High",
                    decision="Approved",
                    actor="a",
                    decided_at=datetime.now(UTC),
                )
                for n in range(1, 6)
            )
            await db.commit()
        first = (await client.post("/api/agent/judgment-rules/distill/run")).json()
        assert len(first["created"]) == 1 and first["created"][0]["state"] == "Candidate"
        assert first["created"][0]["supports"] == 5
        assert (await client.post("/api/agent/judgment-rules/distill/run")).json() == {
            "created": []
        }
        detail = (await client.get(f"/api/agent/judgment-rules/{first['created'][0]['id']}")).json()
        assert len(detail["cases"]) == 5

    with_api(scenario)


def test_bad_input_is_refused():
    async def scenario(client, who, sessions):
        assert (
            await client.post("/api/agent/judgment-rules", json={**RULE, "text": "  "})
        ).status_code == 422
        assert (await client.get("/api/agent/judgment-rules?state=Bogus")).status_code == 422
        assert (await client.get("/api/agent/judgment-rules/missing")).status_code == 404
        assert (await client.post("/api/agent/judgment-rules", json=RULE)).status_code == 200
        assert (
            await client.post("/api/agent/judgment-rules", json=RULE)
        ).status_code == 409  # same scope and guidance

    with_api(scenario)
