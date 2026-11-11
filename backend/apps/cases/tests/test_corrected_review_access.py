"""Access and lifecycle boundaries for corrected-detail actions."""

import asyncio

import pytest
from apps.cases.corrected_detail_review import refresh_follow_up_lineage_action, router
from apps.security.authentication import role_allowed
from fastapi import HTTPException
from models import Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_corrected_detail_actions_require_finance_role():
    for path in ("/api/cases/{case_id}/review-corrected-detail", "/api/cases/{case_id}/refresh-follow-up-lineage"):
        route = next(route for route in router.routes if route.path == path)
        roles = next(dep.call.roles for dep in route.dependant.dependencies if hasattr(dep.call, "roles"))
        assert role_allowed("finance", roles, "POST", path)
        assert not role_allowed("analyst", roles, "POST", path)
        assert not role_allowed("auditor", roles, "POST", path)


def test_refresh_rejects_unassigned_inactive_and_non_follow_up_cases():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all([Case(id="open", case_number="open", case_type="Test", store_id="S1", business_date="2026-10-01"),
                            Case(id="closed", case_number="closed", case_type="Test", store_id="S1", business_date="2026-10-01", status="Closed")])
                await db.commit()
                for case_id, user, status in (
                    ("open", {"user": "f", "role": "finance", "store_scoped": True, "stores": ["S2"]}, 403),
                    ("closed", {"user": "f", "role": "finance"}, 409),
                    ("open", {"user": "f", "role": "finance"}, 409),
                    ("missing", {"user": "f", "role": "finance"}, 404),
                ):
                    with pytest.raises(HTTPException) as error:
                        await refresh_follow_up_lineage_action(case_id, db, user)
                    assert error.value.status_code == status
        finally:
            await engine.dispose()

    asyncio.run(run())
