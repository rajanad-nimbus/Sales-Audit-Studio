"""Sales Auditors can work their assigned case portfolio without Finance decision rights."""

import asyncio

import httpx
import pytest
from apps.agents.action_center import router
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_sales_auditor_case_workspace_is_store_scoped_and_rejects_unverified_assignees():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add_all(
                    [
                        Case(
                            id="s1-case",
                            case_number="S1-CASE",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S1",
                        ),
                        Case(
                            id="s2-case",
                            case_number="S2-CASE",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S2",
                        ),
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {
                    "user": "analyst@example.test",
                    "role": "analyst",
                    "store_scoped": True,
                    "stores": ["S1"],
                }

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                listed = await client.get("/api/action-center/cases")
                facets = await client.get("/api/action-center/facets")
                summary = await client.get("/api/action-center/summary")
                assigned = await client.post(
                    "/api/action-center/bulk",
                    json={"action": "assign", "ids": ["s1-case"], "params": {"assignee": "me"}},
                )
                cross_store = await client.post(
                    "/api/action-center/bulk",
                    json={"action": "assign", "ids": ["s2-case"], "params": {"assignee": "me"}},
                )
                team_assignment = await client.post(
                    "/api/action-center/bulk",
                    json={
                        "action": "assign",
                        "ids": ["s1-case"],
                        "params": {"assignee": "other@example.test"},
                    },
                )
                approval = await client.post(
                    "/api/action-center/bulk",
                    json={"action": "approve", "ids": ["s1-case"]},
                )

            assert listed.status_code == facets.status_code == summary.status_code == 200
            assert [row["case_number"] for row in listed.json()["items"]] == ["S1-CASE"]
            assert listed.json()["total"] == 1
            assert assigned.status_code == 200 and assigned.json()["ok"] == 1
            assert cross_store.status_code == 403
            assert team_assignment.status_code == 422
            assert approval.status_code == 403
            async with sessions() as db:
                assert (await db.get(Case, "s1-case")).assigned_to == "analyst@example.test"
                assert (await db.get(Case, "s2-case")).assigned_to is None
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("action", ["approve", "escalate", "advance", "priority"])
def test_analyst_cannot_submit_finance_or_case_administration_actions(action):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    Case(
                        id="case",
                        case_number="CASE",
                        case_type="Test",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                await db.commit()
            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {
                    "user": "analyst@example.test",
                    "role": "analyst",
                    "store_scoped": True,
                    "stores": ["S1"],
                }

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/action-center/bulk",
                    json={
                        "action": action,
                        "ids": ["case"],
                        "params": {"priority": "High"} if action == "priority" else {},
                    },
                )
            assert response.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())
