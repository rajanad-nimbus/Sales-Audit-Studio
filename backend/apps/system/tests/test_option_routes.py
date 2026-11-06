"""HTTP contract scenarios for the backdated transaction age system option."""

import asyncio

import httpx
from database import get_db
from fastapi import FastAPI
from models import Base, FoundationReference
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.audit.models import AuditEvent
from apps.security.authentication import current_user
from apps.system.models import SystemOption
from apps.system.options import (
    AUTO_AUDIT_AFTER_IMPORT_KEY,
    AUTO_STORE_DAY_CLOSE_KEY,
    BACKDATED_TRANSACTION_DAYS_KEY,
    CARD_NUMBER_MASK_KEY,
    CARD_SECURITY_LEVEL_KEY,
    DEFAULT_CHAIN_KEY,
    DUPLICATE_MISSING_CHECKS_KEY,
    EXPORT_UNIT_KEY,
    PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY,
    STORE_DAY_ORDER_KEY,
)
from apps.system.routes import router


async def app_with_role(role: str):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router)

    async def get_test_db():
        async with session_factory() as db:
            yield db

    async def test_identity():
        return {"user": "it.user", "role": role}

    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[current_user] = test_identity
    return app, engine, session_factory


def test_backdated_transaction_limit_update_audits_change_and_unlimited_reset():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get("/api/system-options/backdated-transaction-limit")
                assert initial.status_code == 200
                assert initial.json()["max_days"] is None

                bounded = await client.put(
                    "/api/system-options/backdated-transaction-limit", json={"max_days": 0}
                )
                assert bounded.status_code == 200
                assert bounded.json()["max_days"] == 0
                assert bounded.json()["updated_by"] == "it.user"

                unlimited = await client.put(
                    "/api/system-options/backdated-transaction-limit", json={"max_days": None}
                )
                assert unlimited.status_code == 200
                assert unlimited.json()["max_days"] is None

            async with session_factory() as db:
                option = await db.get(SystemOption, BACKDATED_TRANSACTION_DAYS_KEY)
                assert option.value == "unlimited"
                assert option.updated_by == "it.user"
                events = (await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.event_type == "BACKDATED_TRANSACTION_LIMIT_CHANGED"
                    )
                )).scalars().all()
                assert len(events) == 2
                assert events[0].before_state["max_days"] == "unlimited"
                assert events[0].after_state["max_days"] == "0"
                assert events[1].before_state["max_days"] == "0"
                assert events[1].after_state["max_days"] == "unlimited"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_backdated_transaction_limit_rejects_out_of_range_values_without_mutation():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                for value in (-1, 3651):
                    response = await client.put(
                        "/api/system-options/backdated-transaction-limit",
                        json={"max_days": value},
                    )
                    assert response.status_code == 422

            async with session_factory() as db:
                assert await db.get(SystemOption, BACKDATED_TRANSACTION_DAYS_KEY) is None
                assert (await db.execute(
                    select(AuditEvent)
                )).scalars().all() == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_only_it_can_change_backdated_transaction_limit():
    async def run():
        app, engine, _session_factory = await app_with_role("finance")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.put(
                    "/api/system-options/backdated-transaction-limit", json={"max_days": 7}
                )
                assert response.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_duplicate_missing_checks_option_is_it_only_and_audits_changes():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get(
                    "/api/system-options/duplicate-missing-transaction-checks"
                )
                assert initial.status_code == 200
                assert initial.json()["enabled"] is True

                updated = await client.put(
                    "/api/system-options/duplicate-missing-transaction-checks",
                    json={"enabled": False},
                )
                assert updated.status_code == 200
                assert updated.json()["enabled"] is False
                assert updated.json()["updated_by"] == "it.user"

                async def finance_identity():
                    return {"user": "finance.user", "role": "finance"}

                app.dependency_overrides[current_user] = finance_identity
                denied = await client.put(
                    "/api/system-options/duplicate-missing-transaction-checks",
                    json={"enabled": True},
                )
                assert denied.status_code == 403

            async with session_factory() as db:
                option = await db.get(SystemOption, DUPLICATE_MISSING_CHECKS_KEY)
                assert option.value == "false" and option.updated_by == "it.user"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "DUPLICATE_MISSING_CHECKS_CHANGED"
                        )
                    )
                ).scalar_one()
                assert event.before_state["enabled"] is True
                assert event.after_state["enabled"] is False
                assert event.actor == "it.user"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_export_unit_of_work_is_it_only_validated_and_audited():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get("/api/system-options/export-unit-of-work")
                assert initial.status_code == 200
                assert initial.json()["unit_of_work"] == "Store Day"

                invalid = await client.put(
                    "/api/system-options/export-unit-of-work",
                    json={"unit_of_work": "transaction"},
                )
                assert invalid.status_code == 422

                updated = await client.put(
                    "/api/system-options/export-unit-of-work",
                    json={"unit_of_work": "Transaction"},
                )
                assert updated.status_code == 200
                assert updated.json()["unit_of_work"] == "Transaction"
                assert updated.json()["updated_by"] == "it.user"

                async def finance_identity():
                    return {"user": "finance.user", "role": "finance"}

                app.dependency_overrides[current_user] = finance_identity
                denied = await client.put(
                    "/api/system-options/export-unit-of-work",
                    json={"unit_of_work": "Store Day"},
                )
                assert denied.status_code == 403

            async with session_factory() as db:
                option = await db.get(SystemOption, EXPORT_UNIT_KEY)
                assert option.value == "Transaction" and option.updated_by == "it.user"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "EXPORT_UNIT_OF_WORK_CHANGED"
                        )
                    )
                ).scalar_one()
                assert event.before_state["unit_of_work"] == "Store Day"
                assert event.after_state["unit_of_work"] == "Transaction"
                assert event.actor == "it.user"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_automatic_audit_and_close_options_expose_defaults_and_audited_it_updates():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        cases = (
            (
                "/api/system-options/audit-after-import",
                AUTO_AUDIT_AFTER_IMPORT_KEY,
                "AUTOMATIC_AUDIT_AFTER_IMPORT_CHANGED",
                False,
                True,
            ),
            (
                "/api/system-options/automatic-store-day-close",
                AUTO_STORE_DAY_CLOSE_KEY,
                "AUTOMATIC_STORE_DAY_CLOSE_CHANGED",
                True,
                False,
            ),
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                for path, _key, _event_type, default, updated_value in cases:
                    initial = await client.get(path)
                    assert initial.status_code == 200
                    assert initial.json()["enabled"] is default

                    updated = await client.put(path, json={"enabled": updated_value})
                    assert updated.status_code == 200
                    assert updated.json()["enabled"] is updated_value
                    assert updated.json()["updated_by"] == "it.user"

                    async def finance_identity():
                        return {"user": "finance.user", "role": "finance"}

                    app.dependency_overrides[current_user] = finance_identity
                    denied = await client.put(path, json={"enabled": default})
                    assert denied.status_code == 403
                    async def it_identity():
                        return {"user": "it.user", "role": "it"}

                    app.dependency_overrides[current_user] = it_identity

            async with session_factory() as db:
                for _path, key, event_type, default, updated_value in cases:
                    option = await db.get(SystemOption, key)
                    assert option.value == str(updated_value).lower()
                    assert option.updated_by == "it.user"
                    event = (
                        await db.execute(
                            select(AuditEvent).where(AuditEvent.event_type == event_type)
                        )
                    ).scalar_one()
                    assert event.before_state["enabled"] is default
                    assert event.after_state["enabled"] is updated_value
                    assert event.actor == "it.user"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_store_day_order_option_is_finance_readable_and_it_only_audited():
    async def run():
        app, engine, session_factory = await app_with_role("finance")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get(
                    "/api/system-options/store-days-worked-in-order"
                )
                assert initial.status_code == 200
                assert initial.json()["enabled"] is False

                denied = await client.put(
                    "/api/system-options/store-days-worked-in-order",
                    json={"enabled": True},
                )
                assert denied.status_code == 403

                async def it_identity():
                    return {"user": "it.user", "role": "it"}

                app.dependency_overrides[current_user] = it_identity
                updated = await client.put(
                    "/api/system-options/store-days-worked-in-order",
                    json={"enabled": True},
                )
                assert updated.status_code == 200
                assert updated.json()["enabled"] is True
                assert updated.json()["updated_by"] == "it.user"

            async with session_factory() as db:
                option = await db.get(SystemOption, STORE_DAY_ORDER_KEY)
                assert option.value == "true" and option.updated_by == "it.user"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "STORE_DAY_ORDER_POLICY_CHANGED"
                        )
                    )
                ).scalar_one()
                assert event.before_state["enabled"] is False
                assert event.after_state["enabled"] is True
                assert event.actor == "it.user"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_card_security_level_is_readable_by_finance_and_it_only_mutable_with_audit():
    async def run():
        app, engine, session_factory = await app_with_role("finance")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                current = await client.get("/api/system-options/card-security")
                assert current.status_code == 200
                assert current.json()["security_level"] == "Restricted Access"
                assert current.json()["levels"] == ["Restricted Access", "Block"]

                denied = await client.put(
                    "/api/system-options/card-security", json={"security_level": "Block"}
                )
                assert denied.status_code == 403

                async def test_it_identity():
                    return {"user": "it.user", "role": "it"}

                app.dependency_overrides[current_user] = test_it_identity
                applied = await client.put(
                    "/api/system-options/card-security", json={"security_level": "Block"}
                )
                assert applied.status_code == 200
                assert applied.json()["updated_by"] == "it.user"

            async with session_factory() as db:
                option = await db.get(SystemOption, CARD_SECURITY_LEVEL_KEY)
                assert option.value == "Block" and option.updated_by == "it.user"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "CARD_SECURITY_LEVEL_CHANGED"
                        )
                    )
                ).scalar_one()
                assert event.before_state["security_level"] == "Restricted Access"
                assert event.after_state["security_level"] == "Block"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_partner_id_uniqueness_is_it_only_and_rejects_existing_duplicates():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with session_factory() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="partner-1",
                            category="Partner",
                            code="P1",
                            name="Partner one",
                            active=True,
                            attributes={"oracle_partner_id": "1001", "oracle_partner_type": "S1"},
                        ),
                        FoundationReference(
                            id="partner-2",
                            category="Partner",
                            code="P2",
                            name="Partner two",
                            active=True,
                            attributes={"oracle_partner_id": "1001", "oracle_partner_type": "S2"},
                        ),
                    ]
                )
                await db.commit()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                current = await client.get(
                    "/api/system-options/partner-id-unique-across-types"
                )
                denied_finance = await client.put(
                    "/api/system-options/partner-id-unique-across-types",
                    json={"enabled": True},
                )
                assert current.status_code == 200 and current.json()["enabled"] is False
                assert denied_finance.status_code == 409
                assert denied_finance.json()["detail"]["duplicates"] == {"1001": ["P1", "P2"]}

                async def finance_identity():
                    return {"user": "finance.user", "role": "finance"}

                app.dependency_overrides[current_user] = finance_identity
                forbidden = await client.put(
                    "/api/system-options/partner-id-unique-across-types",
                    json={"enabled": False},
                )
                assert forbidden.status_code == 403
            async with session_factory() as db:
                assert await db.get(SystemOption, PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY) is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_card_number_mask_validates_and_audits_the_configured_character():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                for invalid in ("12", "7", " "):
                    response = await client.put(
                        "/api/system-options/card-number-mask",
                        json={"mask_character": invalid},
                    )
                    assert response.status_code == 422

                applied = await client.put(
                    "/api/system-options/card-number-mask", json={"mask_character": "~"}
                )
                assert applied.status_code == 200
                assert applied.json()["mask_character"] == "~"
                current = await client.get("/api/system-options/card-number-mask")
                assert current.json()["mask_character"] == "~"
                assert current.json()["updated_by"] == "it.user"

            async with session_factory() as db:
                option = await db.get(SystemOption, CARD_NUMBER_MASK_KEY)
                assert option.value == "~"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "CARD_NUMBER_MASK_CHANGED"
                        )
                    )
                ).scalar_one()
                assert event.before_state["mask_character"] == "•"
                assert event.after_state["mask_character"] == "~"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_default_chain_is_validated_saved_and_audited():
    async def run():
        app, engine, session_factory = await app_with_role("it")
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                initial = await client.get("/api/system-options/default-chain")
                assert initial.status_code == 200 and initial.json()["chain_id"] is None
                invalid = await client.put(
                    "/api/system-options/default-chain", json={"chain_id": "  CHAIN-1 "}
                )
                assert invalid.status_code == 200
                assert invalid.json()["chain_id"] == "CHAIN-1"
                cleared = await client.put(
                    "/api/system-options/default-chain", json={"chain_id": "   "}
                )
                assert cleared.status_code == 200 and cleared.json()["chain_id"] is None

            async with session_factory() as db:
                option = await db.get(SystemOption, DEFAULT_CHAIN_KEY)
                assert option.value == ""
                events = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "DEFAULT_CHAIN_CHANGED"
                        )
                    )
                ).scalars().all()
                assert len(events) == 2
                assert events[0].after_state["chain_id"] == "CHAIN-1"
                assert events[1].before_state["chain_id"] == "CHAIN-1"
        finally:
            await engine.dispose()

    asyncio.run(run())
