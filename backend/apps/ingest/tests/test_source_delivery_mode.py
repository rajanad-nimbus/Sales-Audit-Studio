"""A source is delivered end-of-day or by trickle polling, with a polling interval."""

import asyncio

import pytest
from apps.ingest.contracts import SourceSettingPatch
from apps.ingest.models import SourceSetting
from apps.ingest.routes import update_source
from apps.ingest.source_settings import effective
from models import AuditEvent, Base
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

IT = {"user": "it@example.test", "role": "it"}


def with_db(go):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                return await go(db)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_a_source_defaults_to_end_of_day_with_a_fifteen_minute_interval():
    state = effective("Shopify", None)
    assert (state["delivery_mode"], state["poll_interval_minutes"]) == ("end-of-day", 15)


def test_a_source_can_be_switched_to_trickle_polling_and_back_and_it_is_audited():
    async def go(db):
        trickle = await update_source(
            "Shopify",
            SourceSettingPatch(delivery_mode="trickle", poll_interval_minutes=10),
            db,
            IT,
        )
        row = await db.get(SourceSetting, "Shopify")
        saved = (row.delivery_mode, row.poll_interval_minutes)
        back = await update_source(
            "Shopify", SourceSettingPatch(delivery_mode="end-of-day"), db, IT
        )
        notes = [
            e.action_description
            for e in (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.event_type == "SOURCE_SETTING_CHANGED")
                )
            ).scalars()
        ]
        return trickle, saved, back, notes

    trickle, saved, back, notes = with_db(go)

    assert (trickle["delivery_mode"], trickle["poll_interval_minutes"]) == ("trickle", 10)
    assert saved == ("trickle", 10)
    assert (back["delivery_mode"], back["poll_interval_minutes"]) == ("end-of-day", 10)
    assert any("trickle" in note and "10" in note for note in notes)


@pytest.mark.parametrize("minutes", [0, 4, 1441])
def test_the_polling_interval_is_between_five_minutes_and_a_day(minutes):
    with pytest.raises(ValidationError):
        SourceSettingPatch(poll_interval_minutes=minutes)


def test_only_known_delivery_modes_are_accepted():
    with pytest.raises(ValidationError):
        SourceSettingPatch(delivery_mode="hourly")
