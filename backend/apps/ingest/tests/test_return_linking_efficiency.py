"""Return linking should stop reading sales after resolving its pending page."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.ingest.service import link_return_page, link_returns, return_candidate_query
from apps.transactions.models import CanonicalTransaction
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


class SaleStream:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.rows_seen = 0
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            row = next(self.rows)
        except StopIteration:
            raise StopAsyncIteration from None
        self.rows_seen += 1
        return row

    async def close(self):
        self.closed = True


class SaleDatabase:
    def __init__(self, rows):
        self.stream_result = SaleStream(rows)

    async def stream(self, _query):
        return self.stream_result


def test_return_linking_stops_after_all_page_returns_find_their_earliest_sale():
    returns = [
        SimpleNamespace(
            store_id="S1",
            original_reference="PAY-1",
            original_transaction_id=None,
            business_date="2026-10-01",
        ),
        SimpleNamespace(
            store_id="S1",
            original_reference="PAY-2",
            original_transaction_id=None,
            business_date="2026-10-01",
        ),
    ]
    sales = [
        (SimpleNamespace(id="sale-1", store_id="S1", payment_reference="PAY-1"), None),
        (SimpleNamespace(id="sale-2", store_id="S1", payment_reference="PAY-2"), None),
        (SimpleNamespace(id="later-1", store_id="S1", payment_reference="PAY-1"), None),
        (SimpleNamespace(id="later-2", store_id="S1", payment_reference="PAY-2"), None),
    ]
    db = SaleDatabase(sales)

    linked = asyncio.run(link_return_page(db, returns))

    assert linked == 2
    assert [item.original_transaction_id for item in returns] == ["sale-1", "sale-2"]
    assert db.stream_result.rows_seen == 2
    assert db.stream_result.closed


def test_single_store_return_candidate_scan_uses_event_order_index():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
                query = return_candidate_query(
                    {("S1", "PAY-1"), ("S1", "PAY-2")}, ("2025-08-27", "2027-11-05")
                )
                sql = str(
                    query.compile(
                        dialect=connection.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                )
                plan = await connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql)
                details = " ".join(row[3] for row in plan.fetchall())
                assert "ix_ct_store_type_event_id" in details
                assert "TEMP B-TREE FOR ORDER BY" not in details
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_cross_store_policy_links_only_a_unique_exact_reference_from_the_same_source():
    async def run(*, enabled: bool, duplicate_sale: bool = False, sale_source: str = "POS"):
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 12, tzinfo=UTC)

                def source(source_id: str, external_id: str, system: str = "POS"):
                    return SourceRecord(
                        id=source_id,
                        source_system=system,
                        source_version="1",
                        source_record_id=external_id,
                        delivery_id=f"delivery-{source_id}",
                        payload=b"{}",
                        payload_hash=source_id,
                        received_at=now,
                        source_event_time=now,
                    )

                def transaction(
                    transaction_id: str,
                    store_id: str,
                    kind: str,
                    source_id: str,
                    *,
                    original_reference: str | None = None,
                    payment_reference: str | None = None,
                ):
                    return CanonicalTransaction(
                        id=transaction_id,
                        business_date="2026-10-01",
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date="2026-10-01",
                        transaction_type=kind,
                        source_lineage="POS",
                        currency="USD",
                        signed_amount=Decimal("10.00") if kind == "Sale" else Decimal("-10.00"),
                        store_id=store_id,
                        channel_id="POS",
                        source_record_id=source_id,
                        original_reference=original_reference,
                        payment_reference=payment_reference,
                    )

                db.add_all(
                    [
                        ReconciliationPolicy(
                            id="policy", name="policy", active=True,
                            allow_cross_store_returns=enabled,
                        ),
                        source("sale-source", "SALE-100", sale_source),
                        source("return-source", "RETURN-100"),
                        transaction(
                            "sale-1", "S2", "Sale", "sale-source",
                            payment_reference="SALE-100",
                        ),
                        transaction(
                            "return-1", "S1", "Return", "return-source",
                            original_reference="SALE-100",
                        ),
                    ]
                )
                if duplicate_sale:
                    db.add(source("duplicate-source", "SALE-100"))
                    db.add(
                        transaction(
                            "sale-2", "S3", "Sale", "duplicate-source",
                            payment_reference="SALE-100",
                        )
                    )
                await db.commit()
                linked = await link_returns(db, {("S2", "SALE-100", "2026-10-01")})
                result = await db.get(CanonicalTransaction, "return-1")
                return linked, result.original_transaction_id
        finally:
            if engine.sync_engine.pool is not None:
                await engine.dispose()

    assert asyncio.run(run(enabled=False)) == (0, None)
    assert asyncio.run(run(enabled=True)) == (1, "sale-1")
    assert asyncio.run(run(enabled=True, duplicate_sale=True)) == (0, None)
    assert asyncio.run(run(enabled=True, sale_source="OMS")) == (0, None)
