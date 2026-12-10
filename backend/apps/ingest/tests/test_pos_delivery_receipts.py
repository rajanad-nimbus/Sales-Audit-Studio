"""POS delivery receipts: one per Store Day in a delivery, counting that Store Day's own records."""

import asyncio

from apps.ingest.models import PosDeliveryReceipt
from apps.ingest.routes import record_pos_deliveries
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def receipt_counts(records, *, extra_scopes=None) -> dict[tuple[str, str], int]:
    """Record one delivery and return each receipt's record count by (store, business date)."""

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await record_pos_deliveries(db, "delivery-1", records, extra_scopes=extra_scopes)
                await db.commit()
                rows = (await db.execute(select(PosDeliveryReceipt))).scalars().all()
                return {(row.store_id, row.business_date): row.record_count for row in rows}
        finally:
            await engine.dispose()

    return asyncio.run(scenario())


def sale(store_id: str, business_date: str) -> dict:
    return {"store_id": store_id, "business_date": business_date, "record_type": "Sale"}


def test_a_delivery_covering_two_stores_counts_each_store_days_own_records():
    records = [sale("S1", "2026-10-01")] * 3 + [sale("S2", "2026-10-01")] * 2

    assert receipt_counts(records) == {("S1", "2026-10-01"): 3, ("S2", "2026-10-01"): 2}


def test_a_delivery_covering_two_business_dates_counts_each_dates_own_records():
    records = [sale("S1", "2026-10-01")] * 4 + [sale("S1", "2026-10-02")]

    assert receipt_counts(records) == {("S1", "2026-10-01"): 4, ("S1", "2026-10-02"): 1}


def test_a_single_store_day_delivery_records_its_full_size():
    records = [sale("S1", "2026-10-01")] * 6

    assert receipt_counts(records, extra_scopes={("S1", "2026-10-01")}) == {("S1", "2026-10-01"): 6}


def test_a_store_day_named_only_by_the_delivery_counts_none_of_its_records():
    records = [sale("S1", "2026-10-01")] * 2

    assert receipt_counts(records, extra_scopes={("S9", "2026-10-01")}) == {
        ("S1", "2026-10-01"): 2,
        ("S9", "2026-10-01"): 0,
    }
