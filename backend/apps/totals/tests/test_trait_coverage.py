"""Location traits on live totals must reach real stores."""

import asyncio

from models import AuditTotalDefinition, Base, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.totals.trait_coverage import trait_coverage_problems


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def store(code, *traits):
    return FoundationReference(
        id=f"s-{code}",
        category="Store",
        code=code,
        name=code,
        attributes={"location_traits": list(traits)},
    )


def total(name, traits, **over):
    return AuditTotalDefinition(
        id=f"t-{name}", name=name, location_traits=traits, **{"status": "Active", **over}
    )


def test_a_trait_no_store_has_is_reported():
    async def scenario(db):
        db.add_all([store("S1", "East"), total("EASTONLY", ["Eest"])])
        await db.commit()
        problems = await trait_coverage_problems(db)
        assert len(problems) == 1 and "EASTONLY" in problems[0] and "Eest" in problems[0]

    run_with_db(scenario)


def test_a_required_total_must_reach_every_store():
    async def scenario(db):
        db.add_all(
            [
                store("S1", "East"),
                store("S2", "West"),
                store("S3"),
                total("OVRSHT_S", ["East"], required_by_system=True),
            ]
        )
        await db.commit()
        [problem] = await trait_coverage_problems(db)
        assert "does not reach 2 store(s): S2, S3" in problem

    run_with_db(scenario)


def test_an_all_stores_trait_on_every_store_is_clean_and_so_is_no_trait():
    async def scenario(db):
        db.add_all(
            [
                store("S1", "All Stores"),
                store("S2", "All Stores", "West"),
                total("OVRSHT_S", ["All Stores"], required_by_system=True),
                total("EVERYWHERE", []),
                total("DRAFT", ["Nowhere"], status="Worksheet"),
            ]
        )
        await db.commit()
        assert await trait_coverage_problems(db) == []

    run_with_db(scenario)
