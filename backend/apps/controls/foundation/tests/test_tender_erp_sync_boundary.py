"""Tender records can be changed only through the Foundation sync workflow."""

import asyncio

import httpx
from apps.controls.foundation.routes import router as foundation_router
from apps.controls.foundation.tender_packages import router as tender_package_router
from apps.controls.foundation.tenders import router as tender_router
from apps.security.authentication import current_user
from database import get_db
from fastapi import FastAPI
from models import AuditEvent, Base, FoundationReference
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_tender_crud_and_legacy_package_apply_are_blocked():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add(
                FoundationReference(
                    id="cash",
                    category="Tender",
                    code="Cash",
                    name="Cash",
                    active=True,
                    attributes={"tender_group": "Cash"},
                )
            )
            await db.commit()

        app = FastAPI()
        app.include_router(foundation_router)
        app.include_router(tender_router)
        app.include_router(tender_package_router)

        async def database():
            async with Session() as db:
                yield db

        async def identity():
            return {"user": "finance.user", "role": "finance"}

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[current_user] = identity
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            create = await client.post(
                "/api/tender-types",
                json={"code": "Card", "name": "Card", "tender_group": "Card"},
            )
            update = await client.put(
                "/api/tender-types/cash",
                json={"code": "Cash", "name": "Changed cash", "tender_group": "Cash"},
            )
            package_apply = await client.post(
                "/api/tender-types/package/apply",
                json={
                    "package": {
                        "format": "zetsa.tender-types",
                        "version": 1,
                        "tenders": [{"code": "Card", "name": "Card"}],
                    },
                    "preview_token": "a" * 64,
                    "reason": "Import accepted tender definitions",
                },
            )
            assert create.status_code == 405
            assert update.status_code == 405
            assert package_apply.status_code == 405
            assert "ERP-owned" in create.json()["detail"]
            assert "Foundation sync batch" in package_apply.json()["detail"]

        async with Session() as db:
            rows = (await db.execute(select(FoundationReference))).scalars().all()
            assert [(row.code, row.name) for row in rows] == [("Cash", "Cash")]
            events = (await db.execute(select(AuditEvent))).scalars().all()
            assert events == []
        await engine.dispose()

    asyncio.run(run())
