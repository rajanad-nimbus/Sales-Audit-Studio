"""The shared Data Exchange system-options package keeps its preview and audit contract."""

import asyncio

import pytest
from fastapi import HTTPException
from model_base import utcnow
from models import AuditTotalDefinition, Base, FoundationReference
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.audit.models import AuditEvent
from apps.system import packages
from apps.system.models import SystemOption
from apps.system.options import (
    BALANCING_LEVEL_KEY,
    PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY,
    SASTDYCR_COMMIT_INTERVAL_KEY,
    inventory_reservation_policy,
    workstation_transaction_number_enabled,
)

IT = {"user": "it@example.test", "role": "it"}
REASON = "Promote reviewed operational settings"


def package(**overrides):
    options = {
        "export_unit_of_work": "Transaction",
        "store_days_worked_in_order": True,
        "max_backdated_transaction_days": 14,
        "duplicate_missing_transaction_checks": True,
        "automatic_audit_after_import": False,
        "automatic_store_day_close": True,
        "card_security_level": "Restricted Access",
        "card_number_mask": "*",
    }
    options.update(overrides)
    return packages.SystemOptionsPackage(
        format="zetsa.system-options", version=1, options=packages.SystemOptionsConfig(**options)
    )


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


def test_export_preview_and_apply_write_each_changed_option_with_one_audit_event():
    async def scenario(db):
        exported = await packages.export_system_options_package(db, IT)
        assert exported["format"] == "zetsa.system-options" and exported["version"] == 1

        proposed = package()
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"] and preview["changed"]
        assert preview["preview_token"]
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert result["changed"]
        assert result["options"]["export_unit_of_work"] == "Transaction"
        assert result["options"]["store_days_worked_in_order"] is True

        stored = (await db.execute(select(SystemOption))).scalars().all()
        assert {row.key for row in stored} >= {
            packages.EXPORT_UNIT_KEY,
            packages.STORE_DAY_ORDER_KEY,
            packages.BACKDATED_TRANSACTION_DAYS_KEY,
            packages.CARD_NUMBER_MASK_KEY,
        }
        event = (await db.execute(select(AuditEvent))).scalar_one()
        assert event.event_type == "SYSTEM_OPTIONS_PACKAGE_APPLIED"
        assert event.actor == IT["user"]
        expected_state = proposed.options.model_dump(mode="json")
        expected_state["partner_id_unique_across_types"] = False
        assert event.after_state == expected_state
        assert REASON in event.action_description

    run_with_db(scenario)


def test_sastdycr_commit_interval_is_governed_and_legacy_packages_preserve_it():
    async def scenario(db):
        db.add(
            SystemOption(
                key=SASTDYCR_COMMIT_INTERVAL_KEY,
                value="25",
                updated_by="it@example.test",
                updated_at=utcnow(),
            )
        )
        await db.commit()

        legacy_package = package(export_unit_of_work="Transaction")
        legacy_preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=legacy_package), db, IT
        )
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=legacy_package,
                preview_token=legacy_preview["preview_token"],
                reason=REASON,
            ),
            db,
            IT,
        )
        assert result["options"]["sastdycr_commit_interval"] == 25
        assert (await db.get(SystemOption, SASTDYCR_COMMIT_INTERVAL_KEY)).value == "25"

        configured = package(sastdycr_commit_interval=4)
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=configured), db, IT
        )
        assert preview["changes"] == [
            {
                "key": "sastdycr_commit_interval",
                "label": "Expected Store Day commit interval (stores)",
                "current": 25,
                "proposed": 4,
            }
        ]
        await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=configured, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert (await db.get(SystemOption, SASTDYCR_COMMIT_INTERVAL_KEY)).value == "4"

    run_with_db(scenario)


def test_sastdycr_commit_interval_rejects_nonpositive_and_excessive_values():
    with pytest.raises(ValueError):
        packages.SystemOptionsConfig(sastdycr_commit_interval=0)
    with pytest.raises(ValueError):
        packages.SystemOptionsConfig(sastdycr_commit_interval=100_001)


def test_apply_refuses_a_preview_after_an_option_changes():
    async def scenario(db):
        proposed = package(export_unit_of_work="Transaction")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        db.add(
            SystemOption(
                key=packages.EXPORT_UNIT_KEY,
                value="Transaction",
                updated_by="another-admin",
                updated_at=utcnow(),
            )
        )
        await db.commit()

        with pytest.raises(HTTPException) as stale:
            await packages.apply_system_options_package(
                packages.ApplyRequest(
                    package=proposed, preview_token=preview["preview_token"], reason=REASON
                ),
                db,
                IT,
            )
        assert stale.value.status_code == 409
        assert "changed after preview" in stale.value.detail
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)


def test_exported_package_previews_as_no_change_without_audit_event():
    async def scenario(db):
        exported = await packages.export_system_options_package(db, IT)
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=packages.SystemOptionsPackage.model_validate(exported)),
            db,
            IT,
        )
        assert preview["valid"] and preview["changed"] is False
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=packages.SystemOptionsPackage.model_validate(exported),
                preview_token=preview["preview_token"],
                reason=REASON,
            ),
            db,
            IT,
        )
        assert result == {"changed": False}
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)


def test_fuel_department_is_normalized_and_required_when_fuel_is_excluded():
    config = packages.SystemOptionsConfig(
        fuel_items_included=False,
        fuel_department=" 0042 ",
    )
    values = packages._config_values(config)
    assert config.fuel_department == "0042"
    assert values[packages.FUEL_ITEMS_INCLUDED_KEY] == "false"
    assert values[packages.FUEL_DEPARTMENT_KEY] == "0042"

    with pytest.raises(ValueError, match="Configure a fuel department"):
        packages.SystemOptionsConfig(fuel_items_included=False)


def test_default_chain_is_trimmed_and_included_in_promoted_options():
    config = packages.SystemOptionsConfig(default_chain="  CHAIN-7  ")
    assert config.default_chain == "CHAIN-7"
    assert packages._config_values(config)[packages.DEFAULT_CHAIN_KEY] == "CHAIN-7"

    async def scenario(db):
        proposed = package(default_chain="CHAIN-7")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert result["options"]["default_chain"] == "CHAIN-7"
        assert (await db.get(SystemOption, packages.DEFAULT_CHAIN_KEY)).value == "CHAIN-7"

    run_with_db(scenario)


def test_system_balancing_level_is_previewed_promoted_and_audited():
    async def scenario(db):
        db.add(
            AuditTotalDefinition(
                id="required-balance-over-short",
                name="OVRSHT_B",
                revision=1,
                start_date="2019-12-20",
                status="Active",
                active=True,
                level="Store",
                required_by_system=True,
            )
        )
        db.add(SystemOption(key=BALANCING_LEVEL_KEY, value="Register", updated_at=utcnow()))
        await db.commit()
        legacy_package = package()
        legacy_preview = packages._preview(
            legacy_package, await packages._current_config(db)
        )
        assert legacy_preview["proposed"]["balancing_level"] == "Register"
        assert BALANCING_LEVEL_KEY not in packages._config_values(legacy_package.options)

        proposed = package(balancing_level="Cashier")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"]
        assert any(change["key"] == "balancing_level" for change in preview["changes"])
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert result["options"]["balancing_level"] == "Cashier"
        stored = await db.get(SystemOption, BALANCING_LEVEL_KEY)
        assert stored is not None and stored.value == "Cashier"
        event = (await db.execute(select(AuditEvent))).scalar_one()
        assert event.before_state["balancing_level"] == "Register"
        assert event.after_state["balancing_level"] == "Cashier"

    run_with_db(scenario)


def test_register_or_cashier_balancing_requires_effective_active_ovrsht_b():
    async def scenario(db):
        proposed = package(balancing_level="Register")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert not preview["valid"]
        assert "OVRSHT_B" in preview["errors"][0]["message"]

        # The system-required flag is also checked.
        db.add(
            AuditTotalDefinition(
                id="store-balance-over-short",
                name="OVRSHT_B",
                revision=1,
                start_date="2019-12-20",
                status="Active",
                active=True,
                level="Store",
                required_by_system=False,
            )
        )
        await db.commit()
        store_definition_preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert not store_definition_preview["valid"]
        await db.delete(await db.get(AuditTotalDefinition, "store-balance-over-short"))
        await db.commit()

        total = AuditTotalDefinition(
            id="valid-balance-over-short",
            name="OVRSHT_B",
            revision=1,
            start_date="2019-12-20",
            status="Active",
            active=True,
            level="Store",
            required_by_system=True,
        )
        db.add(total)
        await db.commit()
        valid_preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert valid_preview["valid"]
        total.active = False
        await db.commit()
        with pytest.raises(HTTPException) as rejected:
            await packages.apply_system_options_package(
                packages.ApplyRequest(
                    package=proposed,
                    preview_token=valid_preview["preview_token"],
                    reason=REASON,
                ),
                db,
                IT,
            )
        assert rejected.value.status_code == 409
        assert await db.get(SystemOption, BALANCING_LEVEL_KEY) is None
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)


def test_balancing_level_apply_rechecks_ovrsht_b_after_a_valid_preview():
    async def scenario(db):
        total = AuditTotalDefinition(
            id="required-balance-over-short",
            name="OVRSHT_B",
            revision=1,
            start_date="2019-12-20",
            status="Active",
            active=True,
            level="Store",
            required_by_system=True,
        )
        db.add(total)
        await db.commit()

        proposed = package(balancing_level="Cashier")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"]

        total.active = False
        await db.commit()
        with pytest.raises(HTTPException) as rejected:
            await packages.apply_system_options_package(
                packages.ApplyRequest(
                    package=proposed,
                    preview_token=preview["preview_token"],
                    reason=REASON,
                ),
                db,
                IT,
            )
        assert rejected.value.status_code == 409
        assert await db.get(SystemOption, BALANCING_LEVEL_KEY) is None

    run_with_db(scenario)


def test_fuel_audit_policy_survives_preview_and_apply():
    async def scenario(db):
        proposed = package(fuel_items_included=False, fuel_department="0042")
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed,
                preview_token=preview["preview_token"],
                reason=REASON,
            ),
            db,
            IT,
        )

        assert result["options"]["fuel_items_included"] is False
        assert result["options"]["fuel_department"] == "0042"
        assert await packages.fuel_merchandise_policy(db) == (False, "0042")

    run_with_db(scenario)


def test_oracle_inventory_reservation_options_default_and_promote_with_audit():
    async def scenario(db):
        assert await inventory_reservation_policy(db) == (True, False)
        proposed = package(
            inventory_reservation_for_layaway=False,
            inventory_reservation_from_sim=True,
        )
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert {change["key"] for change in preview["changes"]} >= {
            "inventory_reservation_for_layaway",
            "inventory_reservation_from_sim",
        }
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed,
                preview_token=preview["preview_token"],
                reason=REASON,
            ),
            db,
            IT,
        )
        assert result["options"]["inventory_reservation_for_layaway"] is False
        assert result["options"]["inventory_reservation_from_sim"] is True
        assert await inventory_reservation_policy(db) == (False, True)

    run_with_db(scenario)


def test_workstation_transaction_number_option_defaults_off_and_promotes_with_audit():
    async def scenario(db):
        assert await workstation_transaction_number_enabled(db) is False
        proposed = package(transaction_number_appended_with_workstation_id=True)
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert any(
            change["key"] == "transaction_number_appended_with_workstation_id"
            for change in preview["changes"]
        )
        result = await packages.apply_system_options_package(
            packages.ApplyRequest(
                package=proposed,
                preview_token=preview["preview_token"],
                reason=REASON,
            ),
            db,
            IT,
        )
        assert result["options"]["transaction_number_appended_with_workstation_id"] is True
        assert await workstation_transaction_number_enabled(db) is True

    run_with_db(scenario)


def test_partner_id_uniqueness_is_validated_and_legacy_packages_preserve_it():
    async def scenario(db):
        db.add_all(
            [
                SystemOption(
                    key=PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY,
                    value="true",
                    updated_at=utcnow(),
                ),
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

        exported = await packages.export_system_options_package(db, IT)
        assert exported["options"]["partner_id_unique_across_types"] is True

        legacy = package()
        legacy_preview = packages._preview(legacy, await packages._current_config(db))
        assert legacy_preview["proposed"]["partner_id_unique_across_types"] is True
        assert PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY not in packages._config_values(legacy.options)

        proposed = package(partner_id_unique_across_types=True)
        preview = await packages.preview_system_options_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"] is False
        assert preview["errors"][0]["duplicates"] == {"1001": ["P1", "P2"]}
        with pytest.raises(HTTPException) as conflict:
            await packages.apply_system_options_package(
                packages.ApplyRequest(
                    package=proposed, preview_token=preview["preview_token"], reason=REASON
                ),
                db,
                IT,
            )
        assert conflict.value.status_code == 409

    run_with_db(scenario)
