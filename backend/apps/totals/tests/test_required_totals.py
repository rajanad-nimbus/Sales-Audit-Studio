"""System-required totals: OVRSHT_S always, OVRSHT_B at Register or Cashier balancing."""

import asyncio

import pytest
from fastapi import HTTPException
from models import AuditTotalDefinition, Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.totals.required import required_total_problems
from apps.totals.routes import create_definition, update_definition
from apps.totals.schemas import TotalDefinitionBody

USER = {"user": "finance.user"}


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


async def live_required(db, name):
    created = await create_definition(
        TotalDefinitionBody(name=name, required_by_system=True), db, USER
    )
    row = await db.get(AuditTotalDefinition, created["id"])
    row.status = "Active"
    await db.commit()
    return created


def test_ovrsht_s_is_needed_before_production_at_any_balancing_level():
    async def scenario(db):
        assert len(await required_total_problems(db, "Store")) == 1
        await live_required(db, "OVRSHT_S")
        assert await required_total_problems(db, "Store") == []

    run_with_db(scenario)


def test_ovrsht_b_is_also_needed_for_register_or_cashier_balancing():
    async def scenario(db):
        await live_required(db, "OVRSHT_S")
        for level in ("Register", "Cashier"):
            assert "OVRSHT_B" in " ".join(await required_total_problems(db, level))
        await live_required(db, "OVRSHT_B")
        assert await required_total_problems(db, "Cashier") == []

    run_with_db(scenario)


def test_a_worksheet_or_retired_required_total_does_not_count():
    async def scenario(db):
        created = await live_required(db, "OVRSHT_S")
        (await db.get(AuditTotalDefinition, created["id"])).active = False
        await db.commit()
        assert await required_total_problems(db, "Store")

    run_with_db(scenario)


def test_a_required_total_cannot_be_revised_into_retirement_or_losing_its_flag():
    async def scenario(db):
        created = await live_required(db, "OVRSHT_S")
        for change in ({"active": False}, {"required_by_system": False}):
            with pytest.raises(HTTPException) as refused:
                await update_definition(
                    created["id"],
                    TotalDefinitionBody(name="x", **{"required_by_system": True, **change}),
                    db,
                    USER,
                )
            assert refused.value.status_code == 422
        kept = await update_definition(
            created["id"], TotalDefinitionBody(name="x", required_by_system=True), db, USER
        )
        assert kept["revision"] == 2

    run_with_db(scenario)
