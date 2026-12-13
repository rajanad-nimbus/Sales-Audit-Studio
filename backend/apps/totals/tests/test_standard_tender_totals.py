"""The standard tender totals count each tender's own amount, so a split-tender sale is divided correctly."""

import asyncio
from decimal import Decimal

from models import AuditTotalDefinition, Base, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest import service
from apps.ingest.pos_formats import standard
from apps.ingest.tests.test_rtlog import build, run
from apps.totals.calculation import calculate_store_day, effective_definitions
from apps.totals.standard import STANDARD_TOTALS

DAY = "2026-10-01"


def split_sale(builder):
    builder.head(transaction_number=7)
    builder.item("SHIRT", qty="10000", unit="1000000")
    builder.add("TTEND", group="CASH", type_id="1000", sign="P", amount="700000")
    builder.add("TTEND", group="CCARD", type_id="3000", sign="P", amount="300000")


def test_tender_totals_split_a_two_tender_sale_by_tender_amount():
    [transaction] = run(build((split_sale, None)).replace("20140717", "20261001")).transactions
    record = standard.ingest_record(transaction, "USD")

    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="4241", business_date=DAY, status="Auditing"))
                db.add_all(
                    AuditTotalDefinition(
                        **{
                            "measure": "Amount",
                            "level": "Store",
                            "status": "Active",
                            "calculation_basis": "Raw",
                            "revision": 1,
                            "id": f"standard-{total['name']}",
                            **total,
                        }
                    )
                    for total in STANDARD_TOTALS
                )
                assert (await service.ingest(db, "POS", "rtlog", [record]))["quarantined"] == 0
                definitions = await effective_definitions(db, DAY, "4241")
                totals = await calculate_store_day(db, "4241", DAY, definitions)
                ids = {definition.name: definition.id for definition in definitions}

                def total(name):
                    return sum(totals.configured_totals[ids[name]].values())

                assert total("TEND_CASH") == Decimal("70")
                assert total("TEND_CARD") == Decimal("30")
                assert total("TEND_STORECREDIT") == Decimal("0")
                assert total("SALES_POS") == Decimal("100")
        finally:
            await engine.dispose()

    asyncio.run(exercise())
