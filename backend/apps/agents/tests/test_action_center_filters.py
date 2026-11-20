"""Action Center filters reject malformed or reversed calendar-date ranges."""

import asyncio
import csv
import io
from decimal import Decimal

import httpx
import pytest
from apps.agents import action_center
from apps.agents.action_center import router
from apps.security import authentication as auth
from apps.security.models import UserRoleAssignment, VerifiedStoreUser
from database import get_db
from fastapi import FastAPI
from models import Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_manager_assignee_lookup_returns_only_verified_effective_sales_auditors():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add_all(
                    [
                        VerifiedStoreUser(
                            assignment_identifier="alice-id",
                            user_identifier="alice@example.test",
                            identity_id="alice-identity",
                            display_name="Alice Auditor",
                            role="analyst",
                        ),
                        VerifiedStoreUser(
                            assignment_identifier="bob-id",
                            user_identifier="bob@example.test",
                            identity_id="bob-identity",
                            display_name="Bob Former Auditor",
                            role="analyst",
                        ),
                        VerifiedStoreUser(
                            assignment_identifier="carol-id",
                            user_identifier="carol@example.test",
                            identity_id="carol-identity",
                            display_name="Carol Finance",
                            role="finance",
                        ),
                        UserRoleAssignment(
                            assignment_identifier="bob-id",
                            role="finance",
                            reason="Role transfer",
                            assigned_by="admin@example.test",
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
                all_auditors = await client.get("/api/action-center/assignees")
                searched = await client.get("/api/action-center/assignees", params={"q": "alice"})

            assert all_auditors.status_code == searched.status_code == 200
            assert all_auditors.json()["total"] == 1
            assert all_auditors.json()["items"] == [
                {"user_identifier": "alice@example.test", "display_name": "Alice Auditor"}
            ]
            assert searched.json()["items"] == all_auditors.json()["items"]
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-02-30"},
        {"date_to": "20261001"},
        {"date_from": "2026-10-02", "date_to": "2026-10-01"},
    ],
)
def test_action_center_rejects_invalid_date_filters(params):
    async def run():
        app = FastAPI()
        app.include_router(router)

        async def identity():
            return {"user": "finance@example.test", "role": "finance"}

        async def unused_database():
            yield None

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = unused_database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/action-center/cases", params=params)
        assert response.status_code == 422

    asyncio.run(run())


def test_action_center_rejects_unbounded_page_numbers():
    async def run():
        app = FastAPI()
        app.include_router(router)

        async def identity():
            return {"user": "finance@example.test", "role": "finance"}

        async def unused_database():
            yield None

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = unused_database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/action-center/cases", params={"page": 10_001})
        assert response.status_code == 422

    asyncio.run(run())


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "unknown"},
        {"dir": "sideways"},
        {"store": ",".join(f"S{i}" for i in range(101))},
        {"store": "S" * 51},
    ],
)
def test_action_center_rejects_invalid_query_options(params):
    async def run():
        app = FastAPI()
        app.include_router(router)

        async def identity():
            return {"user": "finance@example.test", "role": "finance"}

        async def unused_database():
            yield None

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = unused_database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/action-center/cases", params=params)
        assert response.status_code == 422

    asyncio.run(run())


@pytest.mark.parametrize(
    "params",
    [
        {"stage": "unknown"},
        {"sla": "late"},
        {"snoozed": "yes"},
        {"min_amount": "NaN"},
        {"max_amount": "Infinity"},
        {"min_amount": "20", "max_amount": "10"},
    ],
)
def test_action_center_rejects_unsupported_or_inconsistent_filters(params):
    async def run():
        app = FastAPI()
        app.include_router(router)

        async def identity():
            return {"user": "finance@example.test", "role": "finance"}

        async def unused_database():
            yield None

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = unused_database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/action-center/cases", params=params)
        assert response.status_code == 422

    asyncio.run(run())


def test_action_center_accepts_supported_filter_values():
    from apps.agents.action_center import filters

    supported = filters(
        store="STORE-1", stage="open", sla="at_risk", snoozed="only", min_amount=1, max_amount=10
    )
    assert supported.store == "STORE-1" and supported.stage == "open"
    assert supported.min_amount == Decimal("1") and supported.max_amount == Decimal("10")


def test_action_center_amount_bounds_preserve_decimal_precision():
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
                            id="case-amount-10-10",
                            case_number="CASE-10-10",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S1",
                            total_exception_amount=Decimal("10.10"),
                        ),
                        Case(
                            id="case-amount-10-11",
                            case_number="CASE-10-11",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S1",
                            total_exception_amount=Decimal("10.11"),
                        ),
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "finance@example.test", "role": "finance"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get(
                    "/api/action-center/cases",
                    params={"min_amount": "10.10", "max_amount": "10.10"},
                )
                invalid_precision = await client.get(
                    "/api/action-center/cases", params={"min_amount": "10.101"}
                )

            assert response.status_code == 200
            assert [item["case_number"] for item in response.json()["items"]] == ["CASE-10-10"]
            assert invalid_precision.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_finance_posting_references_are_not_action_center_work_or_bulk_investigation_targets():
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
                            id="case-finance-reference",
                            case_number="FINANCE-REFERENCE",
                            case_type="Finance posting reference",
                            business_date="2026-10-01",
                            store_id="S1",
                        ),
                        Case(
                            id="case-legacy-gl-label",
                            case_number="LEGACY-GL-LABEL",
                            case_type="GL Posting Variance",
                            business_date="2026-10-01",
                            store_id="S1",
                        ),
                        Case(
                            id="case-sales-audit",
                            case_number="SALES-AUDIT",
                            case_type="Item Not Found",
                            business_date="2026-10-01",
                            store_id="S1",
                        ),
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "finance@example.test", "role": "finance"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                work = await client.get("/api/action-center/cases")
                submitted = await client.post(
                    "/api/action-center/bulk",
                    json={"action": "investigate", "ids": ["case-finance-reference"]},
                )

            assert work.status_code == 200
            assert [row["case_number"] for row in work.json()["items"]] == ["SALES-AUDIT"]
            assert submitted.status_code == 200
            assert submitted.json()["requested"] == 1
            assert submitted.json()["ok"] == 0
            assert submitted.json()["skipped"] == [
                {
                    "case_id": "case-finance-reference",
                    "case_number": "FINANCE-REFERENCE",
                    "reason": "Finance posting reference is handled in Finance, not the Sales Audit Action Center",
                }
            ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_action_center_export_refuses_to_return_a_silent_partial_file(monkeypatch):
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
                            id=f"case-{index}",
                            case_number=f"CASE-{index}",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S1",
                        )
                        for index in range(3)
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(action_center.router)

            async def identity():
                return {"user": "finance@example.test", "role": "finance"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            monkeypatch.setattr(action_center, "MAX_ACTION_CENTER_EXPORT_CASES", 2)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get("/api/action-center/export.csv")

            assert response.status_code == 413
            assert "Export contains 3 cases" in response.json()["detail"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_action_center_csv_export_neutralizes_spreadsheet_formulas():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    Case(
                        id="case-formula",
                        case_number="=1+1",
                        case_type="+SUM(A1:A2)",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                await db.commit()

            app = FastAPI()
            app.include_router(action_center.router)

            async def identity():
                return {"user": "finance@example.test", "role": "finance"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get("/api/action-center/export.csv")

            assert response.status_code == 200
            rows = list(csv.reader(io.StringIO(response.text)))
            assert "currency" in rows[0]
            assert "amount_needs_review" in rows[0]
            case_number_column = rows[0].index("case_number")
            case_type_column = rows[0].index("case_type")
            assert rows[1][case_number_column] == "'=1+1"
            assert rows[1][case_type_column] == "'+SUM(A1:A2)"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "select_all",
    [
        {"date_from": "2026-02-30"},
        {"date_from": "2026-10-02", "date_to": "2026-10-01"},
    ],
)
def test_bulk_select_all_uses_the_same_date_validation(select_all):
    async def run():
        app = FastAPI()
        app.include_router(router)

        async def identity():
            return {"user": "finance@example.test", "role": "finance"}

        async def unused_database():
            yield None

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = unused_database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/action-center/bulk",
                json={"action": "assign", "select_all": select_all},
            )
        assert response.status_code == 422

    asyncio.run(run())


def test_select_all_bulk_batches_exclude_cases_processed_by_the_previous_batch(monkeypatch):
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
                            id=f"case-{number}",
                            case_number=f"CASE-{number}",
                            case_type="Test",
                            business_date="2026-10-01",
                            store_id="S1",
                            assigned_to=None,
                        )
                        for number in range(1, 4)
                    ]
                )
                await db.commit()

            monkeypatch.setattr(action_center, "BULK_LIMIT", 1)
            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "finance@example.test", "role": "finance"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                first = await client.post(
                    "/api/action-center/bulk",
                    json={
                        "action": "assign",
                        "select_all": {"stage": "open"},
                        "params": {"assignee": "first-reviewer"},
                    },
                )
                first_body = first.json()
                second = await client.post(
                    "/api/action-center/bulk",
                    json={
                        "action": "assign",
                        "select_all": {"stage": "open"},
                        "exclude_ids": first_body.get("batch_ids", []),
                        "params": {"assignee": "second-reviewer"},
                    },
                )
                second_body = second.json()
                third = await client.post(
                    "/api/action-center/bulk",
                    json={
                        "action": "assign",
                        "select_all": {"stage": "open"},
                        "exclude_ids": first_body["batch_ids"] + second_body["batch_ids"],
                        "params": {"assignee": "third-reviewer"},
                    },
                )
                third_body = third.json()

            assert first.status_code == second.status_code == third.status_code == 200
            assert first_body["truncated"] is True
            assert first_body["batch_ids"] == ["case-1"]
            assert second_body["truncated"] is True
            assert second_body["batch_ids"] == ["case-2"]
            assert third_body["truncated"] is False
            assert third_body["batch_ids"] == ["case-3"]
            assert set(first_body["batch_ids"]).isdisjoint(second_body["batch_ids"])
            async with sessions() as db:
                assert (await db.get(Case, "case-1")).assigned_to == "first-reviewer"
                assert (await db.get(Case, "case-2")).assigned_to == "second-reviewer"
                assert (await db.get(Case, "case-3")).assigned_to == "third-reviewer"
        finally:
            await engine.dispose()

    asyncio.run(run())
