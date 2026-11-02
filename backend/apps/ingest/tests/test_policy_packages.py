"""Reconciliation policy promotion is preview-bound, finance-applied, and audited."""

import asyncio

import pytest
from apps.audit.models import AuditEvent
from apps.ingest import policy_packages as packages
from apps.ingest.models import ReconciliationPolicy
from fastapi import HTTPException
from model_base import utcnow
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance@example.test", "role": "finance"}
REASON = "Promote reviewed settlement tolerances"


def package(**overrides):
    policy = {
        "amount_tolerance": "1.25",
        "amount_tolerance_currency": "usd",
        "settlement_day_tolerance": 1,
        "duplicate_lookback_days": 14,
        "allow_cross_store_returns": False,
        "gap_min_count": 12,
        "gap_share": "0.1250",
    }
    policy.update(overrides)
    return packages.ReconciliationPolicyPackage(
        format="zetsa.reconciliation-policy",
        version=1,
        policy=packages.ReconciliationPolicyConfig(**policy),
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


def test_export_preview_apply_normalizes_currency_and_records_policy_audit():
    async def scenario(db):
        exported = await packages.export_reconciliation_policy_package(db, FINANCE)
        assert exported == {
            "format": "zetsa.reconciliation-policy",
            "version": 1,
            "policy": {
                "amount_tolerance": "0.00",
                "amount_tolerance_currency": "USD",
                "settlement_day_tolerance": 0,
                "duplicate_lookback_days": 0,
                "allow_cross_store_returns": False,
                "gap_min_count": 10,
                "gap_share": "0.1000",
            },
        }

        proposed = package(allow_cross_store_returns=True)
        assert proposed.policy.amount_tolerance_currency == "USD"
        preview = await packages.preview_reconciliation_policy_package(
            packages.ReconciliationPolicyPackagePreviewRequest(package=proposed), db, FINANCE
        )
        assert preview["valid"] and preview["changed"] and preview["preview_token"]
        result = await packages.apply_reconciliation_policy_package(
            packages.ReconciliationPolicyPackageApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            FINANCE,
        )
        assert result["changed"]
        [active] = (
            (await db.execute(select(ReconciliationPolicy).where(ReconciliationPolicy.active)))
            .scalars()
            .all()
        )
        assert active.amount_tolerance == proposed.policy.amount_tolerance
        assert active.amount_tolerance_currency == "USD"
        assert active.allow_cross_store_returns is True

        event = (await db.execute(select(AuditEvent))).scalar_one()
        assert event.event_type == "RECONCILIATION_POLICY_PACKAGE_APPLIED"
        assert event.actor == FINANCE["user"]
        assert REASON in event.action_description
        assert event.before_state == exported["policy"]
        assert event.after_state == result["policy"]

    run_with_db(scenario)


def test_older_package_without_cross_store_setting_preserves_existing_policy():
    async def scenario(db):
        active = package(allow_cross_store_returns=True).policy
        db.add(
            ReconciliationPolicy(
                id="existing-policy",
                name="existing-policy",
                amount_tolerance=active.amount_tolerance,
                amount_tolerance_currency=active.amount_tolerance_currency,
                settlement_day_tolerance=active.settlement_day_tolerance,
                duplicate_lookback_days=active.duplicate_lookback_days,
                allow_cross_store_returns=True,
                gap_min_count=active.gap_min_count,
                gap_share=active.gap_share,
                active=True,
                updated_at=utcnow(),
            )
        )
        await db.commit()
        legacy = package(allow_cross_store_returns=None)
        preview = await packages.preview_reconciliation_policy_package(
            packages.ReconciliationPolicyPackagePreviewRequest(package=legacy), db, FINANCE
        )
        assert preview["current"]["allow_cross_store_returns"] is True
        assert preview["proposed"]["allow_cross_store_returns"] is True
        assert preview["changed"] is False

    run_with_db(scenario)


def test_policy_apply_refuses_a_stale_preview_without_audit_event():
    async def scenario(db):
        proposed = package()
        preview = await packages.preview_reconciliation_policy_package(
            packages.ReconciliationPolicyPackagePreviewRequest(package=proposed), db, FINANCE
        )
        db.add(
            ReconciliationPolicy(
                id="policy-from-another-admin",
                name="Concurrent policy update",
                amount_tolerance="2.00",
                amount_tolerance_currency="USD",
                settlement_day_tolerance=0,
                duplicate_lookback_days=0,
                gap_min_count=10,
                gap_share="0.1000",
                active=True,
                updated_at=utcnow(),
            )
        )
        await db.commit()

        with pytest.raises(HTTPException) as stale:
            await packages.apply_reconciliation_policy_package(
                packages.ReconciliationPolicyPackageApplyRequest(
                    package=proposed, preview_token=preview["preview_token"], reason=REASON
                ),
                db,
                FINANCE,
            )
        assert stale.value.status_code == 409
        assert "changed after preview" in stale.value.detail
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)


def test_exported_policy_is_a_no_op_when_reapplied():
    async def scenario(db):
        exported = await packages.export_reconciliation_policy_package(db, FINANCE)
        proposed = packages.ReconciliationPolicyPackage.model_validate(exported)
        preview = await packages.preview_reconciliation_policy_package(
            packages.ReconciliationPolicyPackagePreviewRequest(package=proposed), db, FINANCE
        )
        assert preview["changed"] is False
        result = await packages.apply_reconciliation_policy_package(
            packages.ReconciliationPolicyPackageApplyRequest(
                package=proposed, preview_token=preview["preview_token"], reason=REASON
            ),
            db,
            FINANCE,
        )
        assert result == {"changed": False}
        assert (await db.execute(select(ReconciliationPolicy))).scalars().all() == []
        assert (await db.execute(select(AuditEvent))).scalars().all() == []

    run_with_db(scenario)
