"""Preview-first exchange for operational source admission and scheduler settings."""

import asyncio

import httpx
import pytest
from apps.ingest.source_setting_packages import (
    PackageApplyRequest,
    PackageRequest,
    SourceSettingEntry,
    SourceSettingsPackage,
    _package_config,
    apply_source_settings_package,
    export_source_settings_package,
    preview_source_settings_package,
    router,
)
from apps.security.authentication import current_user
from apps.store_days.models import StoreDay, StoreDayClosureRequest
from database import get_db
from fastapi import FastAPI, HTTPException
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def entry(source="POS", **changes):
    values = {
        "source_system": source,
        "enabled": True,
        "in_daily_batch": source not in {"OMS", "OMSControl"},
        "manual_sync": True,
        "require_day_close": False,
        "sync_frequency": None,
        "sync_time": None,
        "sync_weekday": None,
        "sync_timezone": None,
        "store_day_cutoff_time": None,
        "store_day_cutoff_timezone": None,
    }
    values.update(changes)
    return SourceSettingEntry(**values)


def package(*sources):
    return SourceSettingsPackage(format="zetsa.source-settings", version=1, sources=list(sources))


def test_legacy_source_package_preserves_new_expected_delivery_setting():
    current = {"POS": {"expected_delivery_count": 3}}
    legacy = _package_config(package(entry()), current)[0]
    explicit_clear = _package_config(
        package(entry(expected_delivery_count=None)), current
    )[0]
    assert legacy["expected_delivery_count"] == 3
    assert explicit_clear["expected_delivery_count"] is None


def test_source_settings_package_endpoints_are_mounted_on_the_ingest_router():
    from apps.ingest.routes import router as ingest_router

    paths = {route.path for route in ingest_router.routes}
    assert {
        "/api/ingest/sources/package",
        "/api/ingest/sources/package/preview",
        "/api/ingest/sources/package/apply",
    } <= paths


def test_source_settings_package_is_secret_free_and_exports_all_effective_sources():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                exported = await export_source_settings_package(db, {"role": "it"})
                assert exported["format"] == "zetsa.source-settings"
                assert exported["version"] == 1
                assert {row["source_system"] for row in exported["sources"]} == {
                    "POS",
                    "OMS",
                    "POSControl",
                    "OMSControl",
                    "Processor",
                    "Bank",
                    "ERP",
                    "Shopify",
                }
                assert exported["sources"][-1]["sync_frequency"] is None
                assert all(
                    "token" not in key.lower() and "password" not in key.lower() for key in exported
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_source_settings_preview_and_apply_are_audited_and_preserve_target_runtime_state():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from apps.ingest.models import SourceSetting

                db.add_all(
                    [
                        SourceSetting(
                            source_system="Shopify",
                            enabled=True,
                            in_daily_batch=True,
                            manual_sync=True,
                            sync_frequency="daily",
                            sync_time="01:00",
                            sync_timezone="UTC",
                            store_day_cutoff_time="01:00",
                            store_day_cutoff_timezone="UTC",
                            last_scheduled_status="Failed",
                            last_scheduled_message="target-only runtime status",
                        ),
                        StoreDay(
                            id="day-1",
                            store_id="S1",
                            business_date="2026-10-01",
                            audit_version=3,
                            totals_stale=False,
                        ),
                        StoreDayClosureRequest(
                            id="request-1",
                            store_day_id="day-1",
                            requested_by="finance@example.test",
                            evidence_basis="Current totals review",
                            status="Pending",
                        ),
                    ]
                )
                await db.commit()
                proposed = package(
                    entry("POS", enabled=False, require_day_close=True),
                    entry(
                        "Shopify",
                        sync_frequency="weekly",
                        sync_time="03:15",
                        sync_weekday=2,
                        sync_timezone="Asia/Kathmandu",
                        store_day_cutoff_time="02:30",
                        store_day_cutoff_timezone="Asia/Kathmandu",
                    ),
                )
                preview = await preview_source_settings_package(
                    PackageRequest(package=proposed), db, {"role": "it"}
                )
                assert preview["valid"]
                assert preview["counts"] == {"create": 1, "update": 1, "unchanged": 0}
                result = await apply_source_settings_package(
                    PackageApplyRequest(
                        package=proposed,
                        preview_token=preview["preview_token"],
                        reason="Promote reviewed source schedules",
                    ),
                    db,
                    {"user": "it@example.test", "role": "it"},
                )
                assert result == {"created": 1, "updated": 1, "unchanged": 0}
                pos = await db.get(SourceSetting, "POS")
                shopify = await db.get(SourceSetting, "Shopify")
                assert (pos.enabled, pos.require_day_close, pos.updated_by) == (
                    False,
                    True,
                    "it@example.test",
                )
                assert (shopify.sync_frequency, shopify.sync_weekday, shopify.sync_timezone) == (
                    "weekly",
                    2,
                    "Asia/Kathmandu",
                )
                assert (
                    shopify.store_day_cutoff_time,
                    shopify.store_day_cutoff_timezone,
                ) == ("02:30", "Asia/Kathmandu")
                assert shopify.last_scheduled_status is None
                assert shopify.last_scheduled_message is None
                db.expire_all()
                day = await db.get(StoreDay, "day-1")
                request = await db.get(StoreDayClosureRequest, "request-1")
                assert day.totals_stale is True
                assert request.status == "Superseded"
                events = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.event_type == "SOURCE_SETTING_PACKAGE_APPLIED"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {event.object_id for event in events} == {"POS", "Shopify"}
                assert all(event.actor == "it@example.test" for event in events)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_source_settings_apply_rejects_a_stale_preview():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from apps.ingest.models import SourceSetting

                proposed = package(entry("Bank", enabled=False))
                preview = await preview_source_settings_package(
                    PackageRequest(package=proposed), db, {"role": "it"}
                )
                db.add(SourceSetting(source_system="Bank", enabled=False))
                await db.commit()
                with pytest.raises(HTTPException) as error:
                    await apply_source_settings_package(
                        PackageApplyRequest(
                            package=proposed,
                            preview_token=preview["preview_token"],
                            reason="Promote reviewed source settings",
                        ),
                        db,
                        {"user": "it@example.test", "role": "it"},
                    )
                assert error.value.status_code == 409
                assert "changed after preview" in error.value.detail
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_source_settings_package_http_contract_is_it_write_only_and_reasoned():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            role = {"value": "finance"}

            async def test_db():
                async with session_factory() as db:
                    yield db

            async def test_identity():
                return {"user": "operator@example.test", "role": role["value"]}

            app.dependency_overrides[get_db] = test_db
            app.dependency_overrides[current_user] = test_identity
            payload = {
                "package": {
                    "format": "zetsa.source-settings",
                    "version": 1,
                    "sources": [
                        {
                            "source_system": "Bank",
                            "enabled": False,
                            "in_daily_batch": True,
                            "manual_sync": True,
                            "require_day_close": False,
                        }
                    ],
                }
            }
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                exported = await client.get("/api/ingest/sources/package")
                assert exported.status_code == 200
                assert len(exported.json()["sources"]) == 8
                denied = await client.post("/api/ingest/sources/package/preview", json=payload)
                assert denied.status_code == 403

                role["value"] = "it"
                preview = await client.post("/api/ingest/sources/package/preview", json=payload)
                assert preview.status_code == 200
                token = preview.json()["preview_token"]
                missing_reason = await client.post(
                    "/api/ingest/sources/package/apply",
                    json={**payload, "preview_token": token},
                )
                assert missing_reason.status_code == 422
                applied = await client.post(
                    "/api/ingest/sources/package/apply",
                    json={
                        **payload,
                        "preview_token": token,
                        "reason": "Promote reviewed source settings",
                    },
                )
                assert applied.status_code == 200
                assert applied.json() == {"created": 1, "updated": 0, "unchanged": 0}

            async with session_factory() as db:
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "SOURCE_SETTING_PACKAGE_APPLIED"
                        )
                    )
                ).scalar_one()
                assert event.actor == "operator@example.test"
                assert event.object_id == "Bank"
                assert "Promote reviewed source settings" in event.action_description
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "source,changes,message",
    [
        ("OMS", {"in_daily_batch": True}, "daily batch"),
        ("Bank", {"require_day_close": True}, "only to POS"),
        (
            "Bank",
            {"sync_frequency": "daily", "sync_time": "01:00", "sync_timezone": "UTC"},
            "Only Shopify",
        ),
        (
            "Shopify",
            {"sync_frequency": "weekly", "sync_time": "01:00", "sync_timezone": "UTC"},
            "weekday",
        ),
        (
            "Shopify",
            {
                "sync_frequency": "daily",
                "sync_time": "01:00",
                "sync_timezone": "Mars/Olympus",
            },
            "IANA time zone",
        ),
        (
            "POS",
            {
                "store_day_cutoff_time": "02:00",
                "store_day_cutoff_timezone": "UTC",
            },
            "Only online",
        ),
        (
            "OMS",
            {
                "store_day_cutoff_time": "02:00",
                "store_day_cutoff_timezone": "Mars/Olympus",
            },
            "IANA time zone",
        ),
        (
            "OMS",
            {"store_day_cutoff_time": "02:00"},
            "needs both",
        ),
    ],
)
def test_source_settings_package_enforces_source_specific_contracts(source, changes, message):
    with pytest.raises(ValueError, match=message):
        entry(source, **changes)
