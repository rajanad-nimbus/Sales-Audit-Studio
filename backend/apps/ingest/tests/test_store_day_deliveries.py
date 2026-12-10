"""Scheduled loads split into one delivery per source, store and business date."""

import asyncio

from apps.ingest import store_day_deliveries
from apps.ingest.store_day_deliveries import delivery_pages, ingest_store_day_deliveries
from models import Base, CanonicalTransaction, SourceRecord
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def sale(record_id: str, store: str, day: str) -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{day}T10:00:00Z",
        "amount": "10.00",
        "store_id": store,
        "payment_reference": f"PAY-{record_id}",
    }


def test_records_split_into_one_page_per_store_and_business_date():
    records = [
        sale("a", "S1", "2026-10-01"),
        sale("b", "S2", "2026-10-01"),
        sale("c", "S1", "2026-10-01"),
        sale("d", "S1", "2026-10-02"),
        {"source_record_id": "broken"},
    ]

    pages = delivery_pages("POS", records)

    assert [
        (page.store_id, page.business_date, [r["source_record_id"] for r in page.records])
        for page in pages
    ] == [
        ("S1", "2026-10-01", ["a", "c"]),
        ("S2", "2026-10-01", ["b"]),
        ("S1", "2026-10-02", ["d"]),
        (None, None, ["broken"]),
    ]
    assert [page.delivery_id("BATCH-X") for page in pages] == [
        "BATCH-X-S1-2026-10-01",
        "BATCH-X-S2-2026-10-01",
        "BATCH-X-S1-2026-10-02",
        "BATCH-X-unassigned",
    ]


def test_a_store_day_over_the_delivery_limit_is_paged(monkeypatch):
    monkeypatch.setattr(store_day_deliveries, "MAX_DELIVERY_RECORDS", 2)
    records = [sale(str(n), "S1", "2026-10-01") for n in range(5)]

    pages = delivery_pages("POS", records)

    assert [len(page.records) for page in pages] == [2, 2, 1]
    assert [page.delivery_id("P") for page in pages] == [
        "P-S1-2026-10-01",
        "P-S1-2026-10-01-p2",
        "P-S1-2026-10-01-p3",
    ]


def test_an_empty_feed_is_still_one_delivery():
    [page] = delivery_pages("POS", [])
    assert (page.records, page.delivery_id("P")) == ([], "P")


def test_paged_deliveries_ingest_every_record_once_and_a_resend_skips_them(monkeypatch):
    monkeypatch.setattr(store_day_deliveries, "MAX_DELIVERY_RECORDS", 2)
    records = [sale(str(n), "S1" if n % 2 else "S2", "2026-10-01") for n in range(7)]

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                checkpoints = []

                async def checkpoint(totals):
                    checkpoints.append(totals["received"])
                    await db.commit()

                first = await ingest_store_day_deliveries(
                    db, "POS", "BATCH-1", records, after_each=checkpoint
                )
                again = await ingest_store_day_deliveries(db, "POS", "BATCH-2", records)
                await db.commit()
                deliveries = (
                    await db.execute(select(SourceRecord.delivery_id).distinct())
                ).scalars()
                transactions = await db.scalar(
                    select(func.count()).select_from(CanonicalTransaction)
                )
                return first, again, checkpoints, sorted(deliveries), transactions
        finally:
            await engine.dispose()

    first, again, checkpoints, deliveries, transactions = asyncio.run(go())

    assert (first["received"], first["canonical_created"], first["deliveries"]) == (7, 7, 4)
    assert checkpoints == [2, 4, 6, 7]
    assert (again["canonical_created"], again["duplicates_skipped"]) == (0, 7)
    assert deliveries == [
        "BATCH-1-S1-2026-10-01",
        "BATCH-1-S1-2026-10-01-p2",
        "BATCH-1-S2-2026-10-01",
        "BATCH-1-S2-2026-10-01-p2",
    ]
    assert transactions == 7


def test_a_shopify_sync_over_the_delivery_limit_is_ingested_in_pages(monkeypatch):
    from apps.ingest import auto_audit
    from apps.ingest.shopify import adapter as shopify_adapter
    from apps.ingest.shopify import routes as shopify_routes

    monkeypatch.setattr(store_day_deliveries, "MAX_DELIVERY_RECORDS", 2)
    orders = [
        {
            "source_record_id": f"SHOP-{n}",
            "record_type": "Order",
            "store_id": "S1",
            "event_time": f"2026-10-0{1 + n % 2}T10:00:00Z",
            "amount": "10.00",
            "currency": "USD",
            "payment_reference": f"order-{n}",
        }
        for n in range(5)
    ]

    async def fetch(*_args, **_kwargs):
        return {"Shopify": orders}

    async def no_audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(shopify_adapter, "fetch_shopify_feed", fetch)
    monkeypatch.setattr(auto_audit, "reconcile_after_import", no_audit)

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                request = shopify_routes.ShopifySyncRequest()
                first = await shopify_routes.sync_shopify(request, db, {"user": "it"})
                again = await shopify_routes.sync_shopify(request, db, {"user": "it"})
                deliveries = (
                    await db.execute(select(func.count(SourceRecord.delivery_id.distinct())))
                ).scalar()
                transactions = await db.scalar(
                    select(func.count()).select_from(CanonicalTransaction)
                )
                return first, again, deliveries, transactions
        finally:
            await engine.dispose()

    first, again, deliveries, transactions = asyncio.run(go())

    assert (first.received, first.canonical_created) == (5, 5)
    assert again.canonical_created == 0
    # Day 1 holds orders 0, 2 and 4 (two pages); day 2 holds 1 and 3 (one page).
    assert (deliveries, transactions) == (3, 5)
