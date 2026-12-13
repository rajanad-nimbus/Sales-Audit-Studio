"""The read-only agent overview is available to audit roles that use its status in the UI."""

import asyncio

import httpx
from apps.agents import llm
from apps.agents.routes import router
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_agent_overview_is_readable_to_supported_roles_but_not_viewers(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            identity_state = {"role": "analyst"}

            async def identity():
                return {
                    "user": f"{identity_state['role']}@example.test",
                    "role": identity_state["role"],
                }

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            monkeypatch.setattr(llm, "credentials", lambda: "api")

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                for role in ("analyst", "finance", "it"):
                    identity_state["role"] = role
                    response = await client.get("/api/agent/config")
                    assert response.status_code == 200
                    payload = response.json()
                    assert payload["settings"]["auto_investigate"] in (True, False)
                    mode_notes = [
                        agent["mode_note"] for agent in payload["agents"] if "mode_note" in agent
                    ]
                    assert all(mode_notes)
                    assert all("LLM" not in note for note in mode_notes)
                    assert any("AI" in note for note in mode_notes)
                    policy = next(agent for agent in payload["agents"] if agent["actor"] == "policy-engine")
                    assert "Mark Awaiting Source Data" in policy["can"]
                    assert not any("evidence request" in action.lower() for action in policy["can"])
                    assert "source readiness" in policy["role"]

                identity_state["role"] = "it"
                changed = await client.put(
                    "/api/agent/settings", json={"investigator_max_turns": 7}
                )
                assert changed.status_code == 200
                assert changed.json()["investigator_max_turns"] == 7

                for role in ("finance", "analyst"):
                    identity_state["role"] = role
                    denied_change = await client.put(
                        "/api/agent/settings", json={"investigator_max_turns": 6}
                    )
                    assert denied_change.status_code == 403

                identity_state["role"] = "it"
                model_denied = await client.put(
                    "/api/agent/settings", json={"model": "claude-haiku-5-5"}
                )
                assert model_denied.status_code == 403

                identity_state["role"] = "admin"
                model_change = await client.put(
                    "/api/agent/settings", json={"model": "claude-haiku-5-5"}
                )
                assert model_change.status_code == 200
                platform_admin_change = await client.put(
                    "/api/agent/settings", json={"investigator_max_turns": 6}
                )
                assert platform_admin_change.status_code == 200

                identity_state["role"] = "viewer"
                denied = await client.get("/api/agent/config")
                assert denied.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())
