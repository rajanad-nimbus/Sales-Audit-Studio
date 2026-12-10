"""Return-link lookups search only a window of business dates around the record they start from."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from apps.ingest.audit_rules import original_sales
from apps.ingest.limits import RETURN_LINK_WINDOW_DAYS
from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.ingest.service import link_returns
from apps.transactions.models import CanonicalTransaction
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

RETURN_DATE = date(2026, 10, 1)
INSIDE = RETURN_DATE - timedelta(days=30)
OUTSIDE = RETURN_DATE - timedelta(days=RETURN_LINK_WINDOW_DAYS + 1)


def row(
    transaction_id: str,
    kind: str,
    business_date: date,
    *,
    store_id: str = "S1",
    lineage: str = "POS",
    original_reference: str | None = None,
    payment_reference: str | None = None,
) -> list:
    moment = datetime.combine(business_date, datetime.min.time(), tzinfo=UTC)
    source_id = f"source-{transaction_id}"
    return [
        SourceRecord(
            id=source_id,
            source_system="Shopify" if lineage == "shopify-map-v1" else "POS",
            source_version="1",
            source_record_id=transaction_id.upper(),
            delivery_id=f"delivery-{transaction_id}",
            payload=b"{}",
            payload_hash=source_id,
            received_at=moment,
            source_event_time=moment,
        ),
        CanonicalTransaction(
            id=transaction_id,
            business_date=business_date.isoformat(),
            transaction_date=moment,
            event_timestamp=moment,
            processing_timestamp=moment,
            settlement_date=business_date.isoformat(),
            transaction_type=kind,
            source_lineage=lineage,
            currency="USD",
            signed_amount=Decimal("-10.00") if kind == "Return" else Decimal("10.00"),
            store_id=store_id,
            channel_id="POS",
            source_record_id=source_id,
            original_reference=original_reference,
            payment_reference=payment_reference,
        ),
    ]


def run(rows: list, action):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(ReconciliationPolicy(id="policy", name="policy", active=True))
                db.add_all(rows)
                await db.commit()
                return await action(db)
        finally:
            await engine.dispose()

    return asyncio.run(go())


async def link_of(db, return_id: str, keys: set) -> str | None:
    await link_returns(db, keys)
    return (await db.get(CanonicalTransaction, return_id)).original_transaction_id


def test_a_return_links_a_sale_inside_the_window():
    rows = [
        *row("sale", "Sale", INSIDE, payment_reference="PAY-1"),
        *row("return", "Return", RETURN_DATE, original_reference="PAY-1"),
    ]
    keys = {("S1", "PAY-1", RETURN_DATE.isoformat())}
    assert run(rows, lambda db: link_of(db, "return", keys)) == "sale"


def test_a_return_whose_sale_is_outside_the_window_stays_unlinked():
    rows = [
        *row("sale", "Sale", OUTSIDE, payment_reference="PAY-1"),
        *row("return", "Return", RETURN_DATE, original_reference="PAY-1"),
    ]
    keys = {("S1", "PAY-1", RETURN_DATE.isoformat())}
    assert run(rows, lambda db: link_of(db, "return", keys)) is None


def test_an_arriving_sale_links_pending_returns_only_inside_its_window():
    rows = [
        *row("sale", "Sale", INSIDE, payment_reference="PAY-1"),
        *row("near", "Return", RETURN_DATE, original_reference="PAY-1"),
        *row(
            "far",
            "Return",
            INSIDE + timedelta(days=RETURN_LINK_WINDOW_DAYS + 1),
            original_reference="PAY-1",
        ),
    ]
    keys = {("S1", "PAY-1", INSIDE.isoformat())}

    async def links(db):
        await link_returns(db, keys)
        return {
            return_id: (await db.get(CanonicalTransaction, return_id)).original_transaction_id
            for return_id in ("near", "far")
        }

    assert run(rows, links) == {"near": "sale", "far": None}


def test_a_shopify_refund_finds_its_order_only_inside_the_window():
    def rows_with_order(order_date: date) -> list:
        return [
            *row("order", "Order", order_date, lineage="shopify-map-v1", payment_reference="1001"),
            *row(
                "refund",
                "Return",
                RETURN_DATE,
                lineage="shopify-map-v1",
                original_reference="1001",
            ),
        ]

    async def found(db):
        refund = await db.get(CanonicalTransaction, "refund")
        return {key: sale.id for key, sale in (await original_sales(db, [refund])).items()}

    assert run(rows_with_order(INSIDE), found) == {"refund": "order"}
    assert run(rows_with_order(OUTSIDE), found) == {}
