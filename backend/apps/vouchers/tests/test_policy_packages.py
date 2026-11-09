"""Voucher policy package promotion is preview-bound and auditable."""

import asyncio

import pytest
from fastapi import HTTPException
from model_base import utcnow
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.audit.models import AuditEvent
from apps.vouchers import policy_packages as packages
from apps.vouchers.models import VoucherOption, VoucherRoutingPolicy

IT = {"user": "it@example.test", "role": "it"}
REASON = "Promote reviewed voucher aging and jurisdiction rules"


def package(*, tender_type="Gift Card", escheat_days=365, purge_days=3650):
    return packages.VoucherPolicyPackage(
        format="zetsa.voucher-policy",
        version=1,
        options=[
            packages.VoucherOptionConfig(
                tender_type=tender_type, escheat_days=escheat_days, purge_days=purge_days
            )
        ],
        routing=packages.VoucherRoutingConfig(
            enabled=True,
            hq_location={"country": "us", "state": "ca"},
            income_partner=" escheat-income ",
            income_partner_type="S2",
            rules=[{"country": "us", "state": "ca", "locations": ["HQ", "Store"]}],
        ),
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


def test_export_preview_apply_updates_tender_and_routing_policy_with_audit():
    async def scenario(db):
        exported = await packages.export_voucher_policy_package(db, IT)
        assert exported == {
            "format": "zetsa.voucher-policy",
            "version": 1,
            "options": [],
            "routing": {
                "enabled": False,
                "hq_location": None,
                "income_partner": None,
                "income_partner_type": None,
                "rules": [],
            },
        }

        proposed = package()
        assert proposed.routing.hq_location.country == "US"
        assert proposed.routing.income_partner == "escheat-income"
        assert proposed.routing.income_partner_type == "S2"
        preview = await packages.preview_voucher_policy_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"] and preview["changed"] and preview["routing_changed"]
        assert preview["counts"] == {"create": 1, "update": 0, "unchanged": 0, "remove": 0}

        result = await packages.apply_voucher_policy_package(
            packages.ApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert result["changed"]
        option = (await db.execute(select(VoucherOption))).scalar_one()
        assert (option.tender_type, option.escheat_days, option.purge_days) == (
            "Gift Card",
            365,
            3650,
        )
        routing = await db.get(VoucherRoutingPolicy, "default")
        assert routing is not None and routing.enabled
        assert routing.hq_location == {"country": "US", "state": "CA"}
        assert routing.income_partner_type == "S2"
        assert routing.rules == [{"country": "US", "state": "CA", "locations": ["Store", "HQ"]}]

        event = (await db.execute(select(AuditEvent))).scalar_one()
        assert event.event_type == "VOUCHER_POLICY_PACKAGE_APPLIED"
        assert event.actor == IT["user"]
        assert REASON in event.action_description
        assert event.before_state == {"options": [], "routing": exported["routing"]}
        assert event.after_state == result["policy"]

    run_with_db(scenario)


def test_stale_voucher_policy_preview_is_rejected_without_audit():
    async def scenario(db):
        proposed = package()
        preview = await packages.preview_voucher_policy_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        db.add(
            VoucherOption(
                tender_type="gift card",
                escheat_days=99,
                purge_days=None,
                updated_by="another-admin",
                updated_at=utcnow(),
            )
        )
        await db.commit()

        with pytest.raises(HTTPException) as stale:
            await packages.apply_voucher_policy_package(
                packages.ApplyRequest(
                    package=proposed, preview_token=preview["preview_token"], reason=REASON
                ),
                db,
                IT,
            )
        assert stale.value.status_code == 409
        assert "changed after preview" in stale.value.detail
        assert (await db.execute(select(AuditEvent))).scalars().all() == []
        assert (await db.execute(select(VoucherOption))).scalars().one().escheat_days == 99

    run_with_db(scenario)


def test_exported_voucher_policy_reimport_is_a_no_op():
    async def scenario(db):
        exported = await packages.export_voucher_policy_package(db, IT)
        proposed = packages.VoucherPolicyPackage.model_validate(exported)
        preview = await packages.preview_voucher_policy_package(
            packages.PreviewRequest(package=proposed), db, IT
        )
        assert preview["valid"] and preview["changed"] is False
        result = await packages.apply_voucher_policy_package(
            packages.ApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            IT,
        )
        assert result["changed"] is False
        assert (await db.execute(select(VoucherOption))).scalars().all() == []
        assert (await db.execute(select(VoucherRoutingPolicy))).scalars().all() == []
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)
