"""Finance ACH estimate versioning and safe transfer preview behavior."""

import asyncio
from decimal import Decimal

import pytest
from apps.cash.ach_routes import (
    ACHAdjustmentBody,
    ACHAdjustmentUpdateBody,
    ACHBankMapping,
    ACHConfigurationBody,
    ACHEstimateBody,
    add_adjustment,
    delete_adjustment,
    get_transfer_configuration,
    put_transfer_configuration,
    record_transfer_estimate,
    transfer_readiness,
    update_adjustment,
)
from apps.store_days.models import StoreDay
from fastapi import HTTPException
from models import ACHStoreEstimate, AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance@example.test", "role": "finance"}
IT = {"user": "it@example.test", "role": "it"}
SCOPED_FINANCE = {
    "user": "store@example.test",
    "role": "finance",
    "store_scoped": True,
    "stores": ["S1"],
}
DAY = "2026-10-01"


def run_db(scenario):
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


def estimate(amount, today_adjustment="0.00"):
    return ACHEstimateBody(
        store_id="S1",
        business_date=DAY,
        currency="USD",
        estimated_deposit=Decimal(amount),
        today_estimated_adjustment=Decimal(today_adjustment),
        rationale="Treasury forecast reviewed",
    )


def test_estimates_are_versioned_finance_only_scoped_and_audited():
    async def scenario(db):
        db.add(StoreDay(id="day", store_id="S1", business_date=DAY, status="Open"))
        await db.flush()
        first = await record_transfer_estimate(estimate("100.00"), db, FINANCE)
        second = await record_transfer_estimate(estimate("110.00"), db, FINANCE)
        assert (first["version"], second["version"]) == (1, 2)
        rows = (await db.execute(select(ACHStoreEstimate))).scalars().all()
        assert len(rows) == 2
        events = (await db.execute(select(AuditEvent))).scalars().all()
        assert [row.event_type for row in events] == [
            "ACH_TRANSFER_ESTIMATE_RECORDED",
            "ACH_TRANSFER_ESTIMATE_RECORDED",
        ]
        from apps.cash.ach_routes import ACHEstimateBody
        from apps.security import scope

        with pytest.raises(HTTPException) as out_of_scope:
            scope.require_store(SCOPED_FINANCE, "S2")
        assert out_of_scope.value.status_code == 403
        assert (
            ACHEstimateBody(
                store_id="S2",
                business_date=DAY,
                currency="USD",
                estimated_deposit=Decimal("1"),
                rationale="Reviewed estimate",
            ).store_id
            == "S2"
        )

    run_db(scenario)


def test_it_configuration_uses_revision_checks_masks_credentials_by_design_and_audits_metadata():
    async def scenario(db):
        config = ACHConfigurationBody(
            revision=0,
            originator_name="Retail Co",
            originator_id="1234567890",
            enabled=True,
            banks=[
                ACHBankMapping(
                    store_id="S1",
                    bank_id="B1",
                    bank_name="Main Bank",
                    consolidating_account="CONSOL-1",
                    partner_country="us",
                    partner_currency="USD",
                    rdfi_account_type="Checking",
                )
            ],
        )
        saved = await put_transfer_configuration(config, db, IT)
        assert saved["revision"] == 1 and saved["configured"]
        assert saved["banks"][0]["partner_country"] == "US"
        assert "account_number" not in str(saved).lower()
        loaded = await get_transfer_configuration(db, FINANCE)
        assert loaded == saved
        with pytest.raises(HTTPException) as conflict:
            await put_transfer_configuration(config, db, IT)
        assert conflict.value.status_code == 409
        events = (await db.execute(select(AuditEvent))).scalars().all()
        assert len(events) == 1 and events[0].event_type == "ACH_TRANSFER_CONFIGURATION_UPDATED"

    run_db(scenario)


def test_transfer_preview_uses_oracle_estimate_adjustment_and_manual_adjustment(
    monkeypatch,
):
    async def scenario(db):
        db.add_all(
            [
                StoreDay(id="d1", store_id="S1", business_date=DAY, status="Open"),
                StoreDay(id="d2", store_id="S2", business_date=DAY, status="Open"),
            ]
        )
        await db.flush()
        await record_transfer_estimate(estimate("100.00"), db, FINANCE)
        await record_transfer_estimate(estimate("120.00", "2.00"), db, FINANCE)
        await add_adjustment(
            ACHAdjustmentBody(
                record_type="Store",
                store_id="S1",
                bank_id="BANK-1",
                account_reference="ACC-1",
                business_date=DAY,
                currency="USD",
                adjustment_amount=Decimal("5.00"),
                note="Estimate correction",
            ),
            db,
            FINANCE,
        )
        db.add(
            __import__("models").ACHTransferConfiguration(
                id="default",
                revision=1,
                originator_name="Retail Co",
                originator_id="1234567890",
                enabled=True,
                banks=[{"store_id": "S1", "bank_id": "B1", "consolidating_account": "C1"}],
            )
        )
        await db.flush()

        async def readiness(_db, days):
            return {
                "d1": {
                    "ingest": {"state": "Complete"},
                    "audit": {
                        "audit_status": "Audited",
                        "state": "Clean",
                        "audited": True,
                        "detail": "Audited",
                    },
                    "export": {"state": "Not exported", "pending": 0},
                },
                "d2": {
                    "ingest": {"state": "Incomplete"},
                    "audit": {
                        "audit_status": "Re-Totalling/Auditing Required",
                        "state": "Not totaled",
                        "audited": False,
                        "detail": "Not totaled",
                    },
                    "export": {"state": "Not exported", "pending": 0},
                },
            }

        monkeypatch.setattr("apps.cash.ach_routes.readiness", readiness)
        preview = await transfer_readiness(DAY, None, db, FINANCE)
        assert preview["transfer_file_created"] is False
        assert preview["items"][0]["estimated_deposit"] == Decimal("120.00")
        assert preview["items"][0]["store_adjustments"] == [
            {"currency": "USD", "amount": Decimal("5.00")}
        ]
        assert preview["items"][0]["today_estimated_adjustment"] == Decimal("2.00")
        assert preview["items"][0]["transfer_amount"] == Decimal("127.00")
        assert "Calculated" in preview["items"][0]["transfer_amount_status"]
        assert preview["items"][1]["eligible_for_review"] is False
        assert preview["items"][1]["transfer_amount"] is None
        assert any("secret manager" in blocker for blocker in preview["file_blockers"])

    run_db(scenario)


def test_transfer_preview_holds_amount_when_today_estimated_adjustment_is_missing(monkeypatch):
    async def scenario(db):
        db.add(StoreDay(id="d1", store_id="S1", business_date=DAY, status="Open"))
        await db.flush()
        estimate_body = estimate("120.00")
        estimate_body.today_estimated_adjustment = None
        await record_transfer_estimate(estimate_body, db, FINANCE)

        async def readiness(_db, days):
            return {
                "d1": {
                    "ingest": {"state": "Complete"},
                    "audit": {"audit_status": "Audited", "state": "Clean", "audited": True},
                    "export": {"state": "Not exported", "pending": 0},
                }
            }

        monkeypatch.setattr("apps.cash.ach_routes.readiness", readiness)
        preview = await transfer_readiness(DAY, None, db, FINANCE)
        assert preview["items"][0]["transfer_amount"] is None
        assert "adjustment is missing" in preview["items"][0]["transfer_amount_status"]
        assert (
            "One or more eligible stores lack today's estimated-deposit adjustment."
            in preview["file_blockers"]
        )

    run_db(scenario)


def test_transfer_preview_holds_amount_when_store_adjustment_currency_differs(monkeypatch):
    async def scenario(db):
        db.add(StoreDay(id="d1", store_id="S1", business_date=DAY, status="Open"))
        await db.flush()
        await record_transfer_estimate(estimate("120.00", "2.00"), db, FINANCE)
        await add_adjustment(
            ACHAdjustmentBody(
                record_type="Store",
                store_id="S1",
                bank_id="BANK-1",
                account_reference="ACCT-1",
                business_date=DAY,
                currency="EUR",
                adjustment_amount=Decimal("5.00"),
                note="Cross-currency adjustment scenario",
            ),
            db,
            FINANCE,
        )

        async def readiness(_db, days):
            return {
                "d1": {
                    "ingest": {"state": "Complete"},
                    "audit": {"audit_status": "Audited", "state": "Clean", "audited": True},
                    "export": {"state": "Not exported", "pending": 0},
                }
            }

        monkeypatch.setattr("apps.cash.ach_routes.readiness", readiness)
        preview = await transfer_readiness(DAY, None, db, FINANCE)
        assert preview["items"][0]["transfer_amount"] is None
        assert "currency does not match" in preview["items"][0]["transfer_amount_status"]
        assert any(
            "currency without a matching estimate" in blocker
            for blocker in preview["file_blockers"]
        )

    run_db(scenario)


def test_ach_adjustment_can_be_edited_and_deleted_with_audited_history():
    async def scenario(db):
        entry = await add_adjustment(
            ACHAdjustmentBody(
                record_type="Store",
                store_id="S1",
                bank_id="BANK-1",
                account_reference="ACCT-1",
                business_date=DAY,
                adjustment_amount=Decimal("10.00"),
                note="Initial amount",
            ),
            db,
            FINANCE,
        )
        updated = await update_adjustment(
            entry["id"],
            ACHAdjustmentUpdateBody(
                record_type="Store",
                store_id="S1",
                bank_id="BANK-2",
                account_reference="ACCT-2",
                business_date=DAY,
                adjustment_amount=Decimal("12.00"),
                note="Corrected amount",
            ),
            db,
            FINANCE,
        )
        assert updated["bank_id"] == "BANK-2"
        assert updated["account_reference"] == "ACCT-2"
        assert updated["adjustment_amount"] == Decimal("12.00")
        deleted = await delete_adjustment(entry["id"], "Entered in error", db, FINANCE)
        assert deleted["status"] == "Deleted"
        events = set((await db.execute(select(AuditEvent.event_type))).scalars().all())
        assert events == {
            "ACH_ADJUSTMENT_ADDED",
            "ACH_ADJUSTMENT_UPDATED",
            "ACH_ADJUSTMENT_DELETED",
        }

    run_db(scenario)
