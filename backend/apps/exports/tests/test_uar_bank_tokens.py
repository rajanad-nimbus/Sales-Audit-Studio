"""A UAR reference can carry the store's bank details; nothing else changes in the file."""

import asyncio
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    AuditTotal,
    AuditTotalDefinition,
    Bank,
    BankStore,
    Base,
    ExportDestination,
    StoreDay,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.uar import build_uar_totals
from apps.totals.schemas import TotalUsageBody


def run_db(scenario, *, bank=True):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="uar",
                    name="UAR Bank Deposit",
                    kind="file",
                    format="csv",
                    config={"target_application": "UAR", "uar_usage_type": "Bank Deposit"},
                )
                db.add_all(
                    [
                        destination,
                        StoreDay(
                            id="day",
                            store_id="1000",
                            business_date="2026-10-01",
                            status="Closed",
                            audit_version=1,
                        ),
                        AuditTotalDefinition(
                            id="deposit",
                            name="DEPOSIT",
                            revision=1,
                            status="Active",
                            usages=[
                                {
                                    "destination_id": "uar",
                                    "uar_usage_type": "Bank Deposit",
                                    "uar_reference_1": "{bank_id}",
                                    "uar_reference_2": "ACCT {bank_account_reference}",
                                    "uar_reference_3": "plain",
                                }
                            ],
                        ),
                        AuditTotal(
                            id="t",
                            store_day_id="day",
                            audit_version=1,
                            total_name="DEPOSIT",
                            definition_id="deposit",
                            calculated_amount=Decimal("50.00"),
                            currency="USD",
                        ),
                    ]
                )
                if bank:
                    db.add_all(
                        [
                            Bank(bank_id="B1", name="Main Bank"),
                            BankStore(
                                id="link",
                                bank_id="B1",
                                store_id="1000",
                                account_type="Checking",
                                consolidating=True,
                                account_reference="VAULT/1000",
                                partner_country="US",
                                partner_currency="USD",
                            ),
                        ]
                    )
                await db.commit()
                await scenario(db, destination)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_bank_tokens_are_replaced_with_the_stores_consolidating_account():
    async def scenario(db, destination):
        records, _, _, _ = await build_uar_totals(db, destination)
        assert records[0]["reference_1"] == "B1"
        assert records[0]["reference_2"] == "ACCT VAULT/1000"
        assert records[0]["reference_3"] == "plain"

    run_db(scenario)


def test_a_store_with_no_consolidating_account_holds_the_export_with_a_clear_reason():
    async def scenario(db, destination):
        with pytest.raises(HTTPException) as held:
            await build_uar_totals(db, destination)
        assert held.value.status_code == 422
        assert "1000" in held.value.detail and "Bank stores" in held.value.detail

    run_db(scenario, bank=False)


def test_an_unknown_reference_token_is_refused_when_the_usage_is_saved():
    with pytest.raises(ValidationError, match="Unknown reference token"):
        TotalUsageBody(destination_id="uar", uar_reference_1="{bank_idd}")
    assert TotalUsageBody(destination_id="uar", uar_reference_1="{bank_id}").uar_reference_1
