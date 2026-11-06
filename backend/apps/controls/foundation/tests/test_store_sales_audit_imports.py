"""ERP-owned Store attributes are read-only outside the sync batch."""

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


def test_store_sales_import_configuration_requires_an_erp_sync_batch():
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
                    attributes={"sales_audit_imports": ["POS"]},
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
            endpoint = "/api/foundation/store-1/sales-audit-imports"
            denied_identity = identity.copy()
            denied_identity["role"] = "auditor"

            async def denied_user():
                return denied_identity

            app.dependency_overrides[current_user] = denied_user
            denied = await client.put(
                endpoint,
                json={"systems": ["OMS"], "reason": "Configure online feeds"},
            )
            assert denied.status_code == 403

            app.dependency_overrides[current_user] = current_identity
            invalid_reason = await client.put(
                endpoint, json={"systems": ["OMS"], "reason": "   "}
            )
            duplicate_system = await client.put(
                endpoint,
                json={"systems": ["POS", "POS"], "reason": "Duplicate source setup"},
            )
            assert invalid_reason.status_code == 422
            assert duplicate_system.status_code == 422

            response = await client.put(
                endpoint,
                json={"systems": ["OMS", "POS"], "reason": "Both channels now expected"},
            )
            assert response.status_code == 405
            assert "ERP-owned" in response.json()["detail"]

        async with Session() as db:
            events = (await db.execute(select(AuditEvent))).scalars().all()
            assert events == []
        await engine.dispose()

    asyncio.run(run())


def test_expected_pos_register_roster_requires_an_erp_sync_batch():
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
                    attributes={"sales_audit_imports": ["POS"]},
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
            endpoint = "/api/foundation/store-1/expected-pos-registers"
            denied_identity = identity.copy()
            denied_identity["role"] = "auditor"

            async def denied_user():
                return denied_identity

            app.dependency_overrides[current_user] = denied_user
            denied = await client.put(
                endpoint,
                json={"registers": ["R1"], "reason": "Set expected register roster"},
            )
            assert denied.status_code == 403

            app.dependency_overrides[current_user] = current_identity
            duplicate = await client.put(
                endpoint,
                json={
                    "registers": ["R1", "R1"],
                    "reason": "Duplicate register should be refused",
                },
            )
            assert duplicate.status_code == 422
            blank_register = await client.put(
                endpoint,
                json={
                    "registers": ["R1", "  "],
                    "reason": "Blank register should be refused",
                },
            )
            assert blank_register.status_code == 422

            response = await client.put(
                endpoint,
                json={
                    "registers": [" R2 ", "R1"],
                    "reason": "These registers trade at this store",
                },
            )
            assert response.status_code == 405
            assert "ERP-owned" in response.json()["detail"]

        async with Session() as db:
            events = (await db.execute(select(AuditEvent))).scalars().all()
            assert events == []
        await engine.dispose()

    asyncio.run(run())
