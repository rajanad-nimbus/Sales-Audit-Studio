"""Expected tender amounts from the sales audit setup, exercised through POS ingestion."""

import asyncio
from decimal import Decimal

import pytest
from models import AuditTotalDefinition, Base, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest.service import ingest
from apps.totals.calculation import calculate_store_day, effective_definitions
from apps.totals.client_totals import CLIENT_TOTALS


@pytest.mark.parametrize("transaction_type,expected", [("Sale", "10"), ("Return", "-10")])
def test_approved_added_tender_flows_into_workbook_total(transaction_type, expected):
    from models import CanonicalTransaction

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                await db.commit()
                await ingest(db, "POS", "d", [{"source_record_id": "receipt", "record_type": transaction_type,
                    "event_time": "2026-10-01T10:00:00Z", "store_id": "S1", "amount": "10"}])
                await db.commit()
                tx = (await db.execute(select(CanonicalTransaction))).scalar_one()
                proposal = await propose_adjustment(AdjustmentBody(transaction_id=tx.id,
                    adjustment_type="TenderAddition", rationale="Receipt tender verified",
                    proposed_values={"tender_type": "Card", "client_tender_code": "VISA", "amount": "10"}),
                    db, {"user": "maker", "role": "finance"})
                await approve_adjustment(proposal["id"], db, {"user": "reviewer"})
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                totals = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {definition.name: definition.id for definition in definitions}
                assert sum(totals.configured_totals[ids["VISA"]].values()) == Decimal(expected)
        finally:
            await engine.dispose()
    asyncio.run(run())

# Group and type IDs are transcribed from the workbook's sales audit Calculated sheet, row 30.
TENDERS = [
    ("AGNCYVOU", "VOUCH", "4000"),
    ("AMAZON", "OTHERS", "9012"),
    ("AMEX", "CCARD", "3020"),
    ("BEALLSCC", "CCARD", "3120"),
    ("CASH", "CASH", "1000"),
    ("CHECK", "CHECK", "2000"),
    ("DISCOVER", "CCARD", "3030"),
    ("EBAY", "OTHERS", "9011"),
    ("GIFTCRDU", "VOUCH", "4040"),
    ("MASTERCD", "CCARD", "3010"),
    ("MCVISADBT", "DCARD", "1300"),
    ("OUTLTCC", "CCARD", "3130"),
    ("PAYPAL", "PAYPAL", "9010"),
    ("VIRTGC", "VOUCH", "4120"),
    ("VISA", "CCARD", "3000"),
    ("WALMART", "OTHERS", "9013"),
    ("MALLCERT", "VOUCH", "4060"),
]


def test_workbook_tenders_are_separated_and_cash_returns_reduce_totals():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                records = []
                for index, (_, group, type_id) in enumerate(TENDERS, 1):
                    records.append(
                        {
                            "source_record_id": f"sale-{index}",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": str(index),
                            "tender_type": "Other",
                            "tenders": [
                                {
                                    "tender_type": "Other",
                                    "amount": str(index),
                                    "source_attributes": {
                                        "tender_group": group,
                                        "tender_type_id": type_id,
                                    },
                                }
                            ],
                        }
                    )
                records.append(
                    {
                        "source_record_id": "cash-return",
                        "record_type": "Return",
                        "event_time": "2026-10-01T11:00:00Z",
                        "store_id": "S1",
                        "amount": "2",
                        "tender_type": "Cash",
                        "tenders": [
                            {
                                "tender_type": "Cash",
                                "amount": "2",
                                "source_attributes": {
                                    "tender_group": "CASH",
                                    "tender_type_id": "1000",
                                },
                            }
                        ],
                    }
                )
                records.append(
                    {
                        "source_record_id": "split-sale",
                        "record_type": "Sale",
                        "event_time": "2026-10-01T12:00:00Z",
                        "store_id": "S1",
                        "amount": "10",
                        "tender_type": "Cash",
                        "tenders": [
                            {"tender_type": "Cash", "amount": "4", "client_tender_code": "CASH"},
                            {"tender_type": "Card", "amount": "6", "client_tender_code": "VISA"},
                        ],
                    }
                )
                outcome = await ingest(db, "POS", "tenders", records)
                assert outcome["quarantined"] == 0
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                calculated = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {d.name: d.id for d in definitions}
                for index, (name, _, _) in enumerate(TENDERS, 1):
                    if name == "MALLCERT":
                        # The sales audit setup workbook lists MALLCERT and MALLCERTP as calculated,
                        # declared and over/short totals, but both catalog rows are inactive.
                        assert "MALLCERT" not in ids and "MALLCERTP" not in ids
                        continue
                    adjustments = {"CASH": 19, "VISA": 6}
                    expected = Decimal(index + adjustments.get(name, 0))
                    assert sum(calculated.configured_totals[ids[name]].values()) == expected, name
                assert sum(calculated.configured_totals[ids["CASHTOTAL"]].values()) == Decimal("30")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_cash_total_includes_both_workbook_check_tender_type_ids():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**total, revision=1) for total in CLIENT_TOTALS)
                await ingest(
                    db,
                    "POS",
                    "cash-total-check-types",
                    [
                        {
                            "source_record_id": "cash-check-check2",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T12:00:00Z",
                            "store_id": "S1",
                            "amount": "14",
                            "tender_type": "Other",
                            "tenders": [
                                {
                                    "tender_type": "Cash",
                                    "amount": "2",
                                    "source_attributes": {
                                        "tender_group": "CASH",
                                        "tender_type_id": "1000",
                                    },
                                },
                                {
                                    "tender_type": "Other",
                                    "amount": "5",
                                    "source_attributes": {
                                        "tender_group": "CHECK",
                                        "tender_type_id": "2000",
                                    },
                                },
                                {
                                    "tender_type": "Other",
                                    "amount": "7",
                                    "source_attributes": {
                                        "tender_group": "CHECK",
                                        "tender_type_id": "2020",
                                    },
                                },
                            ],
                        }
                    ],
                )
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                totals = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {definition.name: definition.id for definition in definitions}
                assert sum(totals.configured_totals[ids["CASH"]].values()) == Decimal("2")
                assert sum(totals.configured_totals[ids["CHECK"]].values()) == Decimal("12")
                assert sum(totals.configured_totals[ids["CASHTOTAL"]].values()) == Decimal("14")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_return_reduces_each_workbook_tender_without_cross_counting():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                records = []
                for index, (name, group, type_id) in enumerate(TENDERS, 1):
                    for kind, amount in (("Sale", str(index + 10)), ("Return", "1")):
                        records.append(
                            {
                                "source_record_id": f"{name}-{kind}",
                                "record_type": kind,
                                "event_time": "2026-10-01T10:00:00Z",
                                "store_id": "S1",
                                "amount": amount,
                                "tenders": [
                                    {
                                        "tender_type": "Other",
                                        "amount": amount,
                                        "source_attributes": {
                                            "tender_group": group,
                                            "tender_type_id": type_id,
                                        },
                                    }
                                ],
                            }
                        )
                result = await ingest(db, "POS", "tender-returns", records)
                assert result["canonical_created"] == 34 and result["quarantined"] == 0
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                calculation = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {d.name: d.id for d in definitions}
                for index, (name, _, _) in enumerate(TENDERS, 1):
                    if name == "MALLCERT":
                        assert "MALLCERT" not in ids and "MALLCERTP" not in ids
                        continue
                    expected = index + 9
                    if name == "CASH":
                        expected += len(TENDERS) + 9  # CASH also includes the MALLCERT tender.
                    assert sum(calculation.configured_totals[ids[name]].values()) == Decimal(
                        expected
                    ), name
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_voucher_credit_issued_on_a_return_contributes_to_mcrissue():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                result = await ingest(
                    db,
                    "POS",
                    "mcr-return",
                    [
                        {
                            "source_record_id": "mcr-return",
                            "record_type": "Return",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "20",
                            "tender_type": "Voucher",
                            "tenders": [
                                {
                                    "tender_type": "Voucher",
                                    "amount": "20",
                                    "source_attributes": {
                                        "tender_group": "VOUCH",
                                        "tender_type_id": "4040",
                                    },
                                }
                            ],
                        }
                    ],
                )
                assert result["canonical_created"] == 1 and result["quarantined"] == 0
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                calculation = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {definition.name: definition.id for definition in definitions}
                assert sum(calculation.configured_totals[ids["MCRISSUE"]].values()) == Decimal(
                    "-20"
                )
                assert sum(calculation.configured_totals[ids["GIFTCRDU"]].values()) == Decimal(
                    "-20"
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_split_tender_sale_and_refunds_follow_refund_tender():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                common = {"event_time": "2026-10-01T10:00:00Z", "store_id": "S1"}

                def tender(code, amount):
                    return {
                        "tender_type": "Cash" if code == "CASH" else "Card",
                        "client_tender_code": code,
                        "amount": amount,
                    }

                records = [
                    {
                        **common,
                        "source_record_id": "sale",
                        "record_type": "Sale",
                        "amount": "100",
                        "tenders": [tender("CASH", "30"), tender("VISA", "70")],
                    },
                    {
                        **common,
                        "source_record_id": "mixed-return",
                        "record_type": "Return",
                        "amount": "30",
                        "tenders": [tender("CASH", "10"), tender("VISA", "20")],
                    },
                    {
                        **common,
                        "source_record_id": "card-return",
                        "record_type": "Return",
                        "amount": "5",
                        "tenders": [tender("VISA", "5")],
                    },
                ]
                outcome = await ingest(db, "POS", "split-returns", records)
                assert outcome["canonical_created"] == 3 and outcome["quarantined"] == 0
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                totals = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                ids = {definition.name: definition.id for definition in definitions}
                assert sum(totals.configured_totals[ids["CASH"]].values()) == Decimal("20")
                assert sum(totals.configured_totals[ids["VISA"]].values()) == Decimal("45")
                assert sum(totals.configured_totals[ids["CASHTOTAL"]].values()) == Decimal("20")
                assert totals.source_totals[("POS Net", "Tender", "Cash")] == Decimal("20")
                assert totals.source_totals[("POS Net", "Tender", "Card")] == Decimal("45")
        finally:
            await engine.dispose()

    asyncio.run(run())
