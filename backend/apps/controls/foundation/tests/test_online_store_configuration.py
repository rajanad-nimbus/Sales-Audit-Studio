"""Online Store Day behavior is restricted, reasoned, and audited."""

import asyncio

import httpx
from apps.controls.foundation.routes import router as foundation_router
from apps.security.authentication import current_user
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base, FoundationReference
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_online_store_configuration_is_synced_from_erp_instead_of_edited_directly():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add(
                FoundationReference(
                    id="store-1",
                    category="Store",
                    code="S1",
                    name="Store 1",
                    active=True,
                    attributes={"source": "Shopify", "shopify_id": 1, "online_store": False},
                )
            )
            await db.commit()

        app = FastAPI()
        app.include_router(foundation_router)
        identity = {"role": "it", "user": "it.user"}

        async def database():
            async with Session() as db:
                yield db

        async def current_identity():
            return identity

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[current_user] = current_identity
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.put(
                "/api/foundation/store-1/online-store",
                json={"online_store": True, "reason": "Shopify web orders are day based"},
            )
            assert response.status_code == 405
            assert "ERP-owned" in response.json()["detail"]

            identity.update(role="auditor")
            denied = await client.put(
                "/api/foundation/store-1/online-store",
                json={"online_store": False, "reason": "Should be restricted"},
            )
            assert denied.status_code == 403

            identity.update(role="it")
            invalid_reason = await client.put(
                "/api/foundation/store-1/online-store",
                json={"online_store": False, "reason": "Valid audit reason"},
            )
            assert invalid_reason.status_code == 405

        async with Session() as db:
            events = (await db.execute(select(AuditEvent))).scalars().all()
            assert events == []
        await engine.dispose()

    asyncio.run(run())
