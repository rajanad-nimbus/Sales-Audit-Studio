"""The store-day cash position counts only the latest declaration per register, so a recount replaces it."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.cash.routes import (
    CashControlBody,
    CashDepositBody,
    declare_cash,
    record_deposit,
    store_day_position,
)
from models import Base, CanonicalTransaction, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance@example.test", "role": "finance"}


def test_recount_replaces_the_earlier_declaration_in_the_position():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(
                    StoreDay(
                        id="day-1", store_id="S1", business_date="2026-10-01", status="Auditing"
                    )
                )
                when = datetime(2026, 10, 1, tzinfo=UTC)
                db.add(
                    CanonicalTransaction(
                        id="tx-1",
                        business_date="2026-10-01",
                        transaction_date=when,
                        event_timestamp=when,
                        processing_timestamp=when,
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("100.00"),
                        store_id="S1",
                        register_id="R1",
                        channel_id="Store",
                        tender_type="Cash",
                    )
                )
                await db.flush()
                for declared in ("90.00", "95.00"):  # the second count replaces the first
                    await declare_cash(
                        CashControlBody(
                            store_id="S1",
                            business_date="2026-10-01",
                            register_id="R1",
                            declared_cash=Decimal(declared),
                            paid_out=Decimal("0"),
                            safe_drop=Decimal("0"),
                        ),
                        db,
                        FINANCE,
                    )
                await record_deposit(
                    CashDepositBody(
                        store_id="S1",
                        business_date="2026-10-01",
                        deposit_reference="DEP-1",
                        deposited_amount=Decimal("60.00"),
                    ),
                    db,
                    FINANCE,
                )
                position = await store_day_position("S1", "2026-10-01", db, FINANCE)
                assert position["declarations"] == 1
                assert position["expected_amount"] == "100.00"
                assert position["accounted_amount"] == "95.00"
                assert position["variance_amount"] == "5.00"  # short
                assert position["banked_amount"] == "60.00"
                assert position["left_to_bank_amount"] == "35.00"
                assert position["currency"] == "USD"
        finally:
            await engine.dispose()

    asyncio.run(run())
