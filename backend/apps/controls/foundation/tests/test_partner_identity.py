"""The optional Oracle partner-ID uniqueness rule covers all foundation write paths."""

import asyncio

import httpx
from apps.controls.foundation.routes import router as foundation_router
from apps.security.authentication import current_user
from apps.system.options import PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY
from apps.system.routes import router as system_router
from database import get_db
from fastapi import FastAPI
from model_base import utcnow
from models import Base, FoundationReference, SystemOption
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_partner_uniqueness_option_guards_manual_and_staged_reference_updates():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add_all(
                [
                    SystemOption(
                        key=PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY,
                        value="true",
                        updated_by="it.user",
                        updated_at=utcnow(),
                    ),
                    FoundationReference(
                        id="partner-a",
                        category="Partner",
                        code="A",
                        name="Supplier level 1",
                        active=True,
                        attributes={"oracle_partner_type": "S1", "oracle_partner_id": "1001"},
                    ),
                    FoundationReference(
                        id="partner-b",
                        category="Partner",
                        code="B",
                        name="Supplier level 2",
                        active=True,
                        attributes={"oracle_partner_type": "S2", "oracle_partner_id": "2002"},
                    ),
                ]
            )
            await db.commit()

        app = FastAPI()
        app.include_router(foundation_router)
        app.include_router(system_router)

        async def database():
            async with Session() as db:
                yield db

        async def identity():
            return {"user": "it.user", "role": "it"}

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[current_user] = identity
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            create_duplicate = await client.post(
                "/api/foundation",
                json={
                    "category": "Partner",
                    "code": "C",
                    "name": "Supplier level 3",
                    "attributes": {"oracle_partner_type": "S3", "oracle_partner_id": "1001"},
                },
            )
            update_duplicate = await client.put(
                "/api/foundation/partner-b",
                json={
                    "category": "Partner",
                    "code": "B",
                    "name": "Supplier level 2",
                    "attributes": {"oracle_partner_type": "S2", "oracle_partner_id": "1001"},
                },
            )
            preview_duplicate = await client.post(
                "/api/foundation/import/preview",
                json={
                    "csv_text": (
                        "category,code,name,active,attr_oracle_partner_type,attr_oracle_partner_id\n"
                        "Partner,C,Supplier level 3,true,S3,1001"
                    ),
                    "categories": ["Partner"],
                    "file_name": "partners.csv",
                },
            )

        assert create_duplicate.status_code == 405
        assert "ERP-owned" in create_duplicate.json()["detail"]
        assert update_duplicate.status_code == 405
        assert preview_duplicate.status_code == 200
        assert preview_duplicate.json()["valid"] is False
        assert "1001" in preview_duplicate.json()["errors"][0]["message"]
        await engine.dispose()

    asyncio.run(run())
