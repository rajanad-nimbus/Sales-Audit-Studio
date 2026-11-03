"""Personal regional and accessibility preferences belong to verified identities."""

import asyncio

import pytest
from fastapi import HTTPException
from models import Base
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.security.routes import (
    UserPreferenceInput,
    get_my_preferences,
    update_my_preferences,
    user_preference_identifier,
)


def test_preferences_default_then_save_all_regional_and_accessibility_fields():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                user = {
                    "user": "Finance.User@Example.Test",
                    "ontology_user_id": "identity-1",
                    "role": "finance",
                }
                assert await get_my_preferences(db, user) == {
                    "locale": "en-US",
                    "time_zone": "UTC",
                    "density": "comfortable",
                    "contrast": "standard",
                    "motion": "system",
                    "theme": "system",
                    "updated_at": None,
                }

                saved = await update_my_preferences(
                    UserPreferenceInput(
                        locale="fr-FR",
                        time_zone="Asia/Kathmandu",
                        density="compact",
                        contrast="high",
                        motion="reduce",
                        theme="dark",
                    ),
                    db,
                    user,
                )
                assert saved["locale"] == "fr-FR"
                assert saved["time_zone"] == "Asia/Kathmandu"
                assert saved["density"] == "compact"
                assert saved["contrast"] == "high"
                assert saved["motion"] == "reduce"
                assert saved["theme"] == "dark"
                assert saved["updated_at"]
                assert await get_my_preferences(db, user) == saved
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_preferences_follow_stable_identity_through_role_impersonation():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                actual = {
                    "user": "finance.user@example.test",
                    "ontology_user_id": "identity-1",
                    "role": "finance",
                }
                impersonated = {
                    "user": "admin@example.test",
                    "ontology_user_id": "identity-1",
                    "role": "it",
                    "impersonating": True,
                }
                another_identity = {
                    "user": "other@example.test",
                    "ontology_user_id": "identity-2",
                    "role": "finance",
                }
                await update_my_preferences(
                    UserPreferenceInput(locale="de-DE", time_zone="Europe/Berlin"), db, actual
                )

                assert await get_my_preferences(db, impersonated) == await get_my_preferences(
                    db, actual
                )
                assert (await get_my_preferences(db, another_identity))["locale"] == "en-US"
                assert user_preference_identifier(impersonated) == "identity-1"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_preferences_reject_unsupported_locale_time_zone_and_missing_identity():
    with pytest.raises(ValidationError):
        UserPreferenceInput(locale="it-IT")
    with pytest.raises(ValidationError, match="valid IANA time zone"):
        UserPreferenceInput(time_zone="Mars/Olympus")
    with pytest.raises(HTTPException) as error:
        user_preference_identifier({"user": "  ", "ontology_user_id": None})
    assert error.value.status_code == 400
