"""Cash-office behavior for synthetic RTLOG split-tender records."""

import asyncio
from decimal import Decimal

import pytest
from apps.cash.routes import CashControlBody, CashDepositBody, declare_cash, record_deposit
from apps.ingest import service
from apps.ingest.pos_formats import standard
from apps.ingest.tests.test_rtlog import build, run
from apps.totals.calculation import calculate_store_day, effective_definitions
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotalDefinition, Base, CashControl, CashDeposit, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.mark.parametrize("cash_largest", [True, False])
def test_split_tender_declaration_uses_each_tender_amount(cash_largest):
    def sale(builder):
        builder.head(transaction_number=7)
        builder.item("SHIRT", qty="10000", unit="1000000")
        cash = {
            "group": "CASH",
            "type_id": "1000",
            "sign": "P",
            "amount": "700000" if cash_largest else "300000",
        }
        card = {
            "group": "CCARD",
            "type_id": "3000",
            "sign": "P",
            "amount": "300000" if cash_largest else "700000",
        }
        for tender in [cash, card]:
            builder.add("TTEND", **tender)

    [transaction] = run(build((sale, None)).replace("20140717", "20261001")).transactions
    record = standard.ingest_record(transaction, "USD")
    assert record["amount"] == "100"
    assert record["tender_type"] == ("Cash" if cash_largest else "Card")

    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="day", store_id="4241", business_date="2026-10-01", status="Auditing"
                    )
                )
                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                assert (await service.ingest(db, "POS", "rtlog", [record]))["quarantined"] == 0
                declaration = await declare_cash(
                    CashControlBody(
                        store_id="4241",
                        business_date="2026-10-01",
                        declared_cash=Decimal("70" if cash_largest else "30"),
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                control = await db.get(CashControl, declaration["id"])
                expected_cash = Decimal("70" if cash_largest else "30")
                expected_card = Decimal("30" if cash_largest else "70")
                assert control.expected_amount == expected_cash
                assert control.status == "Balanced"
                card_declaration = await declare_cash(
                    CashControlBody(
                        store_id="4241",
                        business_date="2026-10-01",
                        tender_type="Card",
                        declared_cash=Decimal("30" if cash_largest else "70"),
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                card_control = await db.get(CashControl, card_declaration["id"])
                assert card_control.expected_amount == expected_card
                assert card_control.status == "Balanced"
                deposit = await record_deposit(
                    CashDepositBody(
                        store_id="4241",
                        business_date="2026-10-01",
                        deposit_reference="synthetic-bank",
                        deposited_amount=Decimal("70" if cash_largest else "30"),
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                deposit_row = await db.get(CashDeposit, deposit["id"])
                assert deposit_row.status == "Balanced"
                assert deposit_row.expected_amount == Decimal("70" if cash_largest else "30")
                # A later store-wide count replaces the earlier count for deposit reconciliation.
                misleading = await declare_cash(
                    CashControlBody(
                        store_id="4241",
                        business_date="2026-10-01",
                        declared_cash=Decimal("100" if cash_largest else "0"),
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                misleading_control = await db.get(CashControl, misleading["id"])
                assert misleading_control.expected_amount == expected_cash
                assert misleading_control.status == "Over/Short"
                await db.refresh(deposit_row)
                assert deposit_row.expected_amount == Decimal("100" if cash_largest else "0")
                assert deposit_row.variance_amount == Decimal("30" if cash_largest else "-30")
                assert deposit_row.status == "Over/Short"
                definitions = await effective_definitions(db, "2026-10-01", "4241")
                totals = await calculate_store_day(db, "4241", "2026-10-01", definitions)
                ids = {definition.name: definition.id for definition in definitions}
                assert sum(totals.configured_totals[ids["CASH"]].values()) == Decimal(
                    "70" if cash_largest else "30"
                )
                assert sum(totals.configured_totals[ids["VISA"]].values()) == Decimal(
                    "30" if cash_largest else "70"
                )
        finally:
            await engine.dispose()

    asyncio.run(exercise())
