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
                    assert response.json()["settings"]["auto_investigate"] in (True, False)

                identity_state["role"] = "viewer"
                denied = await client.get("/api/agent/config")
                assert denied.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())
