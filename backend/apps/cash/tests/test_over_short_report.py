"""The over/short report sums short and over separately, by store, register, cashier or day."""

import asyncio
from decimal import Decimal

import pytest
from apps.cash.routes import over_short_report
from fastapi import HTTPException
from models import Base, CanonicalTransaction, CashControl
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance", "role": "finance"}


def declaration(index, store, day, register, cashier, variance, tender="Cash"):
    return CashControl(
        id=f"c{index}",
        store_id=store,
        business_date=day,
        register_id=register,
        cashier_id=cashier,
        tender_type=tender,
        declared_cash=Decimal("0"),
        variance_amount=Decimal(variance),
        declared_by="x",
    )


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        declaration(1, "S1", "2026-10-01", "R1", "A", "5"),  # short 5
                        declaration(2, "S1", "2026-10-01", "R2", "B", "-3"),  # over 3
                        declaration(3, "S1", "2026-10-02", "R1", "A", "0"),  # balanced
                        declaration(4, "S2", "2026-10-01", "R1", "C", "-10"),  # over 10
                        declaration(5, "S1", "2026-10-01", "R1", "A", "99", tender="Card"),
                    ]
                )
                await db.commit()
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_short_and_over_do_not_offset_each_other():
    async def scenario(db):
        report = await over_short_report("store", None, None, None, db, FINANCE)
        by_store = {row["store_id"]: row for row in report["rows"]}
        assert by_store["S1"]["short"] == 5 and by_store["S1"]["over"] == 3
        assert by_store["S1"]["declarations"] == 3 and by_store["S1"]["out_of_balance"] == 2
        assert by_store["S1"]["net_short"] == 2
        assert by_store["S2"]["over"] == 10 and by_store["S2"]["short"] == 0
        # Card declarations are not cash over/short, so the 99 is left out.
        assert report["totals"] == {
            "declarations": 4,
            "by_currency": [{"currency": "USD", "declarations": 4, "short": 5, "over": 13}],
        }
        assert report["rows"][0]["store_id"] == "S2"  # largest absolute variance first

    run_with_db(scenario)


def test_over_short_totals_and_groups_do_not_mix_currencies():
    from datetime import UTC, datetime

    async def scenario(db):
        stamp = datetime(2026, 10, 1, tzinfo=UTC)
        db.add_all(
            [
                CanonicalTransaction(
                    id="usd-day-one",
                    store_id="S1",
                    business_date="2026-10-01",
                    transaction_date=stamp,
                    event_timestamp=stamp,
                    processing_timestamp=stamp,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="test",
                    signed_amount=Decimal("1"),
                    currency="USD",
                    channel_id="Store",
                ),
                CanonicalTransaction(
                    id="eur-day-two",
                    store_id="S1",
                    business_date="2026-10-02",
                    transaction_date=stamp,
                    event_timestamp=stamp,
                    processing_timestamp=stamp,
                    settlement_date="2026-10-02",
                    transaction_type="Sale",
                    source_lineage="test",
                    signed_amount=Decimal("1"),
                    currency="EUR",
                    channel_id="Store",
                ),
                CanonicalTransaction(
                    id="eur-store-two",
                    store_id="S2",
                    business_date="2026-10-01",
                    transaction_date=stamp,
                    event_timestamp=stamp,
                    processing_timestamp=stamp,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="test",
                    signed_amount=Decimal("1"),
                    currency="EUR",
                    channel_id="Store",
                ),
            ]
        )
        await db.commit()
        report = await over_short_report("store", None, None, None, db, FINANCE)
        by_store_currency = {(row["store_id"], row["currency"]): row for row in report["rows"]}
        assert by_store_currency[("S1", "USD")]["short"] == 5
        assert by_store_currency[("S1", "USD")]["over"] == 3
        assert by_store_currency[("S1", "EUR")]["net_short"] == 0
        assert by_store_currency[("S2", "EUR")]["over"] == 10
        assert report["totals"] == {
            "declarations": 4,
            "by_currency": [
                {"currency": "EUR", "declarations": 2, "short": 0, "over": 10},
                {"currency": "USD", "declarations": 2, "short": 5, "over": 3},
            ],
        }

    run_with_db(scenario)


def test_mixed_currency_store_day_has_no_comparable_amounts():
    from datetime import UTC, datetime

    async def scenario(db):
        stamp = datetime(2026, 10, 1, tzinfo=UTC)
        db.add_all(
            [
                CanonicalTransaction(
                    id=f"{currency.lower()}-s1-day-one",
                    store_id="S1",
                    business_date="2026-10-01",
                    transaction_date=stamp,
                    event_timestamp=stamp,
                    processing_timestamp=stamp,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="test",
                    signed_amount=Decimal("1"),
                    currency=currency,
                    channel_id="Store",
                )
                for currency in ("USD", "EUR")
            ]
        )
        await db.commit()
        report = await over_short_report("store", "2026-10-01", "2026-10-01", "S1", db, FINANCE)
        [row] = report["rows"]
        assert row["currency"] is None
        assert row["declarations"] == 2
        assert row["short"] is row["over"] is row["net_short"] is None
        assert report["totals"] == {
            "declarations": 2,
            "by_currency": [{"currency": None, "declarations": 2, "short": None, "over": None}],
        }

    run_with_db(scenario)


def test_grouping_date_range_and_store_scope():
    async def scenario(db):
        by_register = await over_short_report("register", None, None, None, db, FINANCE)
        assert {(r["store_id"], r["register_id"]) for r in by_register["rows"]} == {
            ("S1", "R1"),
            ("S1", "R2"),
            ("S2", "R1"),
        }
        by_day = await over_short_report("date", "2026-10-02", None, None, db, FINANCE)
        assert [r["business_date"] for r in by_day["rows"]] == ["2026-10-02"]
        manager = {"user": "m", "role": "store_manager", "store_scoped": True, "stores": ["S2"]}
        scoped = await over_short_report("cashier", None, None, None, db, manager)
        assert [(r["store_id"], r["cashier_id"]) for r in scoped["rows"]] == [("S2", "C")]

    run_with_db(scenario)


def test_register_recount_still_reports_the_prior_short():
    from datetime import UTC, datetime

    from apps.cash.routes import CashControlBody, declare_cash
    from apps.store_days.tests.test_store_day_agent import run_with_db as empty_db
    from models import CanonicalTransaction, StoreDay

    async def scenario(db):
        stamp = datetime(2026, 10, 1, tzinfo=UTC)
        db.add_all(
            [
                StoreDay(id="day", store_id="S1", business_date="2026-10-01", status="Auditing"),
                CanonicalTransaction(
                    id="sale",
                    store_id="S1",
                    business_date="2026-10-01",
                    transaction_date=stamp,
                    event_timestamp=stamp,
                    processing_timestamp=stamp,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    signed_amount=Decimal("130"),
                    currency="USD",
                    register_id="R1",
                    tender_type="Cash",
                    channel_id="Store",
                ),
            ]
        )
        await db.commit()
        for amount in ("120", "130"):
            await declare_cash(
                CashControlBody(
                    store_id="S1",
                    business_date="2026-10-01",
                    register_id="R1",
                    declared_cash=Decimal(amount),
                ),
                db,
                FINANCE,
            )
        report = await over_short_report("register", None, None, "S1", db, FINANCE)
        [row] = report["rows"]
        assert (row["declarations"], row["out_of_balance"], row["short"]) == (2, 1, Decimal("10"))

    empty_db(scenario)


def test_over_short_report_filters_to_the_selected_register_or_cashier():
    async def scenario(db):
        register = await over_short_report(
            "register", "2026-10-01", "2026-10-01", "S1", db, FINANCE, register_id="R1"
        )
        assert [
            (row["register_id"], row["declarations"], row["short"]) for row in register["rows"]
        ] == [("R1", 1, Decimal("5.00"))]
        assert register["totals"] == {
            "declarations": 1,
            "by_currency": [
                {
                    "currency": "USD",
                    "declarations": 1,
                    "short": Decimal("5.00"),
                    "over": Decimal("0.00"),
                }
            ],
        }

        cashier = await over_short_report(
            "cashier", "2026-10-01", "2026-10-01", "S1", db, FINANCE, cashier_id="B"
        )
        assert [
            (row["cashier_id"], row["declarations"], row["over"]) for row in cashier["rows"]
        ] == [("B", 1, Decimal("3.00"))]

        with pytest.raises(HTTPException, match="register_id requires group_by=register"):
            await over_short_report("cashier", None, None, "S1", db, FINANCE, register_id="R1")

    run_with_db(scenario)
