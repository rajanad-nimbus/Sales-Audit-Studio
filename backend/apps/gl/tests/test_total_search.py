"""The GL Transaction View searches current audited totals using its supported criteria."""

import asyncio
from datetime import UTC, datetime

import httpx
from apps.gl.routes import router
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import AuditTotal, AuditTotalDefinition, Base, FoundationReference, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_gl_total_search_filters_current_totals_and_returns_store_context():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add_all(
                [
                    FoundationReference(
                        id="store", category="Store", code="S1", name="Downtown", active=True
                    ),
                    StoreDay(
                        id="day",
                        store_id="S1",
                        business_date="2026-10-02",
                        status="Closed",
                        audit_version=2,
                        totals_stale=False,
                    ),
                    AuditTotalDefinition(id="total-def", name="Net Sales", total_id="DECCASH"),
                    AuditTotal(
                        id="total-current",
                        store_day_id="day",
                        audit_version=2,
                        total_name="Configured: Net Sales",
                        definition_id="total-def",
                        calculated_amount="125.50",
                        currency="USD",
                        created_at=datetime(2026, 10, 3, 1, tzinfo=UTC),
                    ),
                    AuditTotal(
                        id="total-old-version",
                        store_day_id="day",
                        audit_version=1,
                        total_name="Configured: Net Sales",
                        definition_id="total-def",
                        calculated_amount="110.00",
                        currency="USD",
                        created_at=datetime(2026, 10, 2, 1, tzinfo=UTC),
                    ),
                ]
            )
            await db.commit()
            identity = {"user": "sales.auditor", "role": "analyst"}
            app = FastAPI()
            app.include_router(router)

            async def current_identity():
                return identity

            async def database():
                yield db

            app.dependency_overrides[auth.current_user] = current_identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get(
                    "/api/gl/total-search",
                    params={
                        "store_id": "S1",
                        "processed_date": "2026-10-03",
                        "accounting_date": "2026-10-02",
                        "business_day": "2026-10-02",
                        "total_id": "DECCASH",
                    },
                )
                invalid_date = await client.get(
                    "/api/gl/total-search",
                    params={"store_id": "S1", "business_day": "2026-02-30"},
                )

            assert response.status_code == 200
            result = response.json()
            assert result["total"] == 1
            assert result["results"] == [
                {
                    "store_id": "S1",
                    "store_name": "Downtown",
                    "business_day": "2026-10-02",
                    "processed_date": "2026-10-03",
                    "accounting_date": "2026-10-02",
                        "total_id": "DECCASH",
                    "total_name": "Net Sales",
                    "level": "Store",
                    "dimension": None,
                    "rollup_key": None,
                    "total_value": "125.50",
                    "currency": "USD",
                    "audit_version": 2,
                }
            ]
            assert result["date_mapping"]["accounting_date"].startswith("Store Day business date")
            assert invalid_date.status_code == 422
        await engine.dispose()

    asyncio.run(run())
