"""Prompts are versioned and seeded from the YAML defaults. A change is proposed with a reason and only takes
effect when a different administrator approves it; every step is audited."""

import asyncio

import httpx
from apps.agents import prompts
from apps.agents.prompt_routes import router
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

NAME = "narration_system"


def with_api(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            who = {"role": "admin", "name": "author"}

            async def identity():
                return {"user": f"{who['name']}@example.test", "role": who["role"]}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                await scenario(client, who, sessions)
        finally:
            prompts.set_active({})
            await engine.dispose()

    asyncio.run(run())


def test_every_prompt_is_seeded_as_version_one_from_its_yaml_file():
    async def scenario(client, who, sessions):
        listed = (await client.get("/api/agent/prompts")).json()["prompts"]
        assert {p["name"] for p in listed} == set(prompts.PROMPTS)
        assert all(p["active_version"] == 1 and not p["modified"] for p in listed)
        assert {p["group"] for p in listed} == {
            "Investigation",
            "Specialists",
            "Assistant and narration",
        }

    with_api(scenario)


URL = f"/api/agent/prompts/{NAME}"


async def propose(
    client, text="Be brief for {reviewer_audience}.", reason="Shorter notes for Finance"
):
    return await client.post(f"{URL}/proposals", json={"text": text, "reason": reason})


def test_a_proposal_changes_nothing_until_a_second_administrator_approves_it():
    async def scenario(client, who, sessions):
        before = prompts.render(NAME)
        proposed = await propose(client)
        assert proposed.status_code == 200 and proposed.json()["status"] == "Pending"
        assert proposed.json()["preview"] == "Be brief for finance reviewer."
        assert prompts.render(NAME) == before
        detail = (await client.get(URL)).json()
        assert detail["active_version"] == 1 and detail["pending_proposal"] == proposed.json()["id"]
        listed = (await client.get("/api/agent/prompts")).json()
        assert [p["id"] for p in listed["pending"]] == [proposed.json()["id"]]

        pid = proposed.json()["id"]
        own = await client.post(f"/api/agent/prompts/proposals/{pid}/approve", json={})
        assert own.status_code == 403

        who["name"] = "reviewer"
        approved = await client.post(f"/api/agent/prompts/proposals/{pid}/approve", json={})
        body = approved.json()
        assert approved.status_code == 200 and body["active_version"] == 2 and body["modified"]
        assert body["pending_proposal"] is None
        assert body["proposals"][0]["decided_by"] == "reviewer@example.test"
        assert [h["version"] for h in body["history"]] == [2, 1]
        assert body["history"][0]["created_by"] == "author@example.test"
        assert prompts.render(NAME) == "Be brief for finance reviewer."
        listed = (await client.get("/api/agent/prompts")).json()
        assert listed["pending"] == [] and listed["recent"][0]["status"] == "Approved"
        mine = next(p for p in listed["prompts"] if p["name"] == NAME)
        assert mine["preview"] == "Be brief for finance reviewer."

        async with sessions() as db:
            events = (
                (
                    await db.execute(
                        select(AuditEvent.event_type).where(
                            AuditEvent.event_type.like("AGENT_PROMPT_%")
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert sorted(events) == ["AGENT_PROMPT_CHANGED", "AGENT_PROMPT_PROPOSED"]

    with_api(scenario)


def test_restoring_an_earlier_version_needs_the_same_approval():
    async def scenario(client, who, sessions):
        pid = (await propose(client)).json()["id"]
        who["name"] = "reviewer"
        await client.post(f"/api/agent/prompts/proposals/{pid}/approve", json={})

        restore = await client.post(
            f"{URL}/proposals/restore", json={"version": 1, "reason": "Notes became too terse"}
        )
        assert restore.status_code == 200 and restore.json()["kind"] == "restore"
        assert prompts.render(NAME) == "Be brief for finance reviewer."
        who["name"] = "author"
        back = (
            await client.post(
                f"/api/agent/prompts/proposals/{restore.json()['id']}/approve", json={}
            )
        ).json()
        assert back["active_version"] == 1 and not back["modified"]
        assert "concise" in prompts.render(NAME)
        assert len(back["history"]) == 2  # nothing is deleted

    with_api(scenario)


def test_rejecting_and_withdrawing_close_a_proposal_without_changing_the_prompt():
    async def scenario(client, who, sessions):
        pid = (await propose(client)).json()["id"]
        assert (await propose(client, text="Other {reviewer_audience}.")).status_code == 409
        who["name"] = "reviewer"
        short = await client.post(f"/api/agent/prompts/proposals/{pid}/reject", json={"note": "no"})
        assert short.status_code == 422
        assert (
            await client.post(f"/api/agent/prompts/proposals/{pid}/withdraw")
        ).status_code == 403
        rejected = await client.post(
            f"/api/agent/prompts/proposals/{pid}/reject",
            json={"note": "Finance still needs the full rationale"},
        )
        assert rejected.status_code == 200 and rejected.json()["active_version"] == 1
        assert rejected.json()["proposals"][0]["status"] == "Rejected"
        again = await client.post(f"/api/agent/prompts/proposals/{pid}/approve", json={})
        assert again.status_code == 409

        who["name"] = "author"
        second = (await propose(client)).json()["id"]
        withdrawn = await client.post(f"/api/agent/prompts/proposals/{second}/withdraw")
        assert withdrawn.json()["proposals"][0]["status"] == "Withdrawn"
        assert (await client.get(URL)).json()["active_version"] == 1

    with_api(scenario)


def test_a_proposal_goes_stale_when_the_active_version_changes_first():
    async def scenario(client, who, sessions):
        first = (await propose(client)).json()["id"]
        who["name"] = "reviewer"
        await client.post(f"/api/agent/prompts/proposals/{first}/approve", json={})
        second = (await propose(client, text="Plain words for {reviewer_audience}.")).json()["id"]
        restore = (
            await client.post(
                f"{URL}/proposals/restore", json={"version": 1, "reason": "Back to the default"}
            )
        ).status_code
        assert restore == 409  # one open change per prompt
        async with sessions() as db:
            from apps.agents.models import PromptVersion
            from sqlalchemy import update

            await db.execute(update(PromptVersion).values(is_active=False))
            await db.execute(
                update(PromptVersion).where(PromptVersion.version == 1).values(is_active=True)
            )
            await db.commit()
        who["name"] = "author"
        stale = await client.post(f"/api/agent/prompts/proposals/{second}/approve", json={})
        assert stale.status_code == 409 and "changed after" in stale.json()["detail"]

    with_api(scenario)


def test_invalid_unchanged_and_unknown_requests_are_rejected():
    async def scenario(client, who, sessions):
        assert (await propose(client, text="hi {nope}")).status_code == 422
        assert (await propose(client, reason="short")).status_code == 422
        current = (await client.get(URL)).json()["text"]
        assert (await propose(client, text=current)).status_code == 422
        restore = await client.post(
            f"{URL}/proposals/restore", json={"version": 9, "reason": "Restore a missing one"}
        )
        assert restore.status_code == 404
        assert (await client.get("/api/agent/prompts/unknown")).status_code == 404
        assert (await client.post(f"{URL}/versions", json={"text": "x"})).status_code in (404, 405)

    with_api(scenario)


def test_sales_auditor_may_read_prompts_but_cannot_propose_or_decide():
    async def scenario(client, who, sessions):
        pid = (await propose(client)).json()["id"]
        who["role"] = "analyst"
        assert (await client.get("/api/agent/prompts")).status_code == 200
        assert (await client.get(URL)).json()["preview"]
        assert (await propose(client, text="Hello.")).status_code == 403
        assert (
            await client.post(f"/api/agent/prompts/proposals/{pid}/approve", json={})
        ).status_code == 403

    with_api(scenario)




def test_two_it_admins_can_change_prompts_but_finance_cannot():
    async def scenario(client, who, sessions):
        who["role"] = "it"
        proposed = await propose(client)
        assert proposed.status_code == 200
        proposal_id = proposed.json()["id"]

        who["role"] = "finance"
        denied = await client.post(
            f"/api/agent/prompts/proposals/{proposal_id}/approve", json={}
        )
        assert denied.status_code == 403

        who.update(role="it", name="second-it-admin")
        approved = await client.post(
            f"/api/agent/prompts/proposals/{proposal_id}/approve", json={}
        )
        assert approved.status_code == 200
        assert approved.json()["active_version"] == 2
        assert approved.json()["proposals"][0]["decided_by"] == "second-it-admin@example.test"

    with_api(scenario)
