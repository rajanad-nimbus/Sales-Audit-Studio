"""Deleting Worksheet revisions and searching total definitions."""

import asyncio

import pytest
from fastapi import HTTPException
from models import AuditEvent, AuditTotalDefinition, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.totals.routes import (
    create_definition,
    delete_definition,
    list_definitions,
    revision_history,
    update_definition,
)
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


async def search(db, **filters):
    arguments = dict(q=None, status=None, category=None, level=None, in_use=None)
    return await list_definitions(**{**arguments, **filters}, db=db, _=USER)


def test_a_worksheet_can_be_deleted_and_is_kept_for_the_audit_trail():
    async def scenario(db):
        created = await create_definition(TotalDefinitionBody(name="POS Net"), db, USER)
        result = await delete_definition(created["id"], db, USER)

        assert result["status"] == "Deleted"
        assert await search(db) == []
        history = await revision_history(created["id"], db, USER)
        assert [row["status"] for row in history] == ["Deleted"]
        event = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "TOTAL_DEFINITION_DELETED")
            )
        ).scalar_one()
        assert event.object_id == created["id"]
        assert event.actor == "finance.user"

    run_with_db(scenario)


def test_only_a_worksheet_can_be_deleted():
    async def scenario(db):
        created = await create_definition(TotalDefinitionBody(name="POS Net"), db, USER)
        row = await db.get(AuditTotalDefinition, created["id"])
        for status in ("Pending Approval", "Active"):
            row.status = status
            await db.commit()
            with pytest.raises(HTTPException) as refused:
                await delete_definition(created["id"], db, USER)
            assert refused.value.status_code == 409
        with pytest.raises(HTTPException) as missing:
            await delete_definition("no-such-id", db, USER)
        assert missing.value.status_code == 404

    run_with_db(scenario)


def test_a_deleted_worksheet_does_not_make_the_live_revision_stale():
    async def scenario(db):
        created = await create_definition(TotalDefinitionBody(name="POS Net"), db, USER)
        live = await db.get(AuditTotalDefinition, created["id"])
        live.status = "Active"
        await db.commit()
        draft = await update_definition(created["id"], TotalDefinitionBody(name="x"), db, USER)
        await delete_definition(draft["id"], db, USER)

        again = await update_definition(created["id"], TotalDefinitionBody(name="x"), db, USER)

        assert (draft["revision"], again["revision"]) == (2, 3)
        with pytest.raises(HTTPException) as deleted:
            await update_definition(draft["id"], TotalDefinitionBody(name="x"), db, USER)
        assert deleted.value.status_code == 409

    run_with_db(scenario)


def test_a_worksheet_used_by_a_combined_total_cannot_be_deleted():
    async def scenario(db):
        part = await create_definition(TotalDefinitionBody(name="Cash"), db, USER)
        other = await create_definition(TotalDefinitionBody(name="Card"), db, USER)
        await create_definition(
            TotalDefinitionBody(
                name="Both",
                calculation_basis="Combined",
                combined_total_ids=[part["id"], other["id"]],
                combined_total_operators=["+", "+"],
            ),
            db,
            USER,
        )

        with pytest.raises(HTTPException) as refused:
            await delete_definition(part["id"], db, USER)

        assert refused.value.status_code == 409
        assert "Both" in refused.value.detail

    run_with_db(scenario)


def test_search_matches_any_revision_and_returns_the_whole_total():
    async def scenario(db):
        cash = await create_definition(
            TotalDefinitionBody(name="Cash Sales", total_id="CASH", category="Miscellaneous"),
            db,
            USER,
        )
        card = await create_definition(
            TotalDefinitionBody(name="Card Sales", total_id="CARD", level="Register"), db, USER
        )
        (await db.get(AuditTotalDefinition, cash["id"])).status = "Active"
        await db.commit()
        worksheet = await update_definition(cash["id"], TotalDefinitionBody(name="x"), db, USER)

        by_text = await search(db, q="  card ")
        by_id = await search(db, q="cash")
        worksheets = await search(db, status="Worksheet")
        by_level = await search(db, level="Register")
        nothing = await search(db, q="zzz")

        assert {row["id"] for row in by_text} == {card["id"]}
        assert {row["id"] for row in by_id} == {cash["id"], worksheet["id"]}
        # the live revision comes back with the worksheet that matched
        assert {row["id"] for row in worksheets} == {
            cash["id"],
            worksheet["id"],
            card["id"],
        }
        assert {row["id"] for row in by_level} == {card["id"]}
        assert nothing == []

    run_with_db(scenario)
