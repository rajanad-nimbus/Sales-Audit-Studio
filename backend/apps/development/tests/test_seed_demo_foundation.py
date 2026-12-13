import asyncio

from apps.controls.foundation.models import FoundationReference
from apps.development import seed_demo_foundation as seed
from models import Base
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_demo_foundation_loads_idempotently_and_removes_only_its_own_rows():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="shopify",
                        category="Store",
                        code="SHOPIFY-MAIN",
                        name="Imported store",
                        attributes={"source": "Shopify"},
                    )
                )
                await db.commit()
                rows = seed.demo_rows()
                assert rows
                assert not [r for r in rows if r["code"].startswith("SHOPIFY-")]
                assert not [r for r in rows if "ledger variance" in r["name"].lower()]
                created, updated = await seed.load(db, rows)
                assert (created, updated) == (len(rows), 0)
                created, updated = await seed.load(db, rows)
                assert (created, updated) == (0, len(rows))
                await db.commit()
                assert await seed.remove(db, rows) == len(rows)
                await db.commit()
                assert await db.scalar(select(func.count()).select_from(FoundationReference)) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())
