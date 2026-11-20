"""Reassignments retain the previous and new case owners in the audit history."""

import asyncio

import httpx
from apps.agents.action_center import router
from apps.security import authentication as auth
from apps.security.models import VerifiedStoreUser
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base, Case
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_manager_reassignment_records_previous_and_new_owner():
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
                            id="case-1",
                            case_number="CASE-1",
                            case_type="Tax mismatch",
                            business_date="2026-10-01",
                            store_id="S1",
                            assigned_to="alice@example.test",
                        ),
                        VerifiedStoreUser(
                            assignment_identifier="bob-id",
                            user_identifier="bob@example.test",
                            identity_id="bob-identity",
                            display_name="Bob Auditor",
                            role="analyst",
                        ),
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "manager@example.test", "role": "analyst"}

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
                        "action": "assign",
                        "ids": ["case-1"],
                        "params": {"assignee": "bob@example.test"},
                    },
                )

            assert response.status_code == 200
            assert response.json()["ok"] == 1
            async with sessions() as db:
                case = await db.get(Case, "case-1")
                event = await db.scalar(
                    select(AuditEvent).where(
                        AuditEvent.event_type == "CASE_UPDATED",
                        AuditEvent.object_id == "case-1",
                    )
                )
                assert case.assigned_to == "bob@example.test"
                assert event is not None
                assert event.actor == "manager@example.test"
                assert event.before_state["assigned_to"] == "alice@example.test"
                assert event.after_state["assigned_to"] == "bob@example.test"
        finally:
            await engine.dispose()

    asyncio.run(run())
