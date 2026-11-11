"""The transaction-entry context resolves Oracle Chain and Store/Banner references."""

import asyncio

import httpx
from database import get_db
from fastapi import FastAPI
from model_base import utcnow
from models import Base, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.corrections.routes import router
from apps.security.authentication import current_user
from apps.system.models import SystemOption
from apps.system.options import DEFAULT_CHAIN_KEY


def test_store_context_returns_configured_chain_and_active_banner_mapping():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            async with session_factory() as db:
                db.add_all(
                    [
                        SystemOption(
                            key=DEFAULT_CHAIN_KEY,
                            value="CHAIN-7",
                            updated_by="it",
                            updated_at=utcnow(),
                        ),
                        FoundationReference(
                            id="store-s1",
                            category="Store",
                            code="S1",
                            name="Store One",
                            active=True,
                            attributes={},
                        ),
                        FoundationReference(
                            id="banner-s1",
                            category="StoreBanner",
                            code="S1",
                            name="Store One Banner",
                            active=True,
                            attributes={"oracle_banner_id": "1001"},
                        ),
                    ]
                )
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def get_test_db():
                async with session_factory() as db:
                    yield db

            async def test_identity():
                return {"user": "auditor", "role": "analyst"}

            app.dependency_overrides[get_db] = get_test_db
            app.dependency_overrides[current_user] = test_identity
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get(
                    "/api/transaction-adjustments/stores/S1/context",
                    params={"business_date": "2026-10-01"},
                )
                assert response.status_code == 200
                assert response.json() == {
                    "store_id": "S1",
                    "business_date": "2026-10-01",
                    "chain_id": "CHAIN-7",
                    "banner_id": "1001",
                }
                invalid = await client.get(
                    "/api/transaction-adjustments/stores/S1/context",
                    params={"business_date": "2026-10-1"},
                )
                assert invalid.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())
