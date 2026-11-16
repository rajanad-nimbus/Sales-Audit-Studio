"""Transaction Audit Trail includes the delivery revisions that belong to that transaction."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.transactions.detail_routes import transaction_audit_trail
from models import (
    Base,
    CanonicalTransaction,
    ExportBatch,
    ExportDestination,
    ExportItem,
    TransactionLine,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance@example.test", "role": "finance"}
NOW = datetime(2026, 10, 1, 9, tzinfo=UTC)


def test_transaction_audit_trail_includes_its_transaction_and_line_delivery_revisions():
    async def scenario(db):
        db.add_all(
            [
                CanonicalTransaction(
                    id=transaction_id,
                    business_date="2026-10-01",
                    transaction_date=NOW,
                    event_timestamp=NOW,
                    processing_timestamp=NOW,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    currency="USD",
                    signed_amount=Decimal("10.00"),
                    store_id="S1",
                    register_id="R1",
                    channel_id="store",
                    transaction_number=number,
                    detail_status="Balanced",
                )
                for transaction_id, number in (("t1", "100"), ("t2", "200"))
            ]
        )
        db.add_all(
            [
                TransactionLine(
                    id="line-1",
                    transaction_id="t1",
                    line_no=1,
                    item_code="SKU-1",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10.00"),
                    gross_amount=Decimal("10.00"),
                ),
                TransactionLine(
                    id="line-2",
                    transaction_id="t2",
                    line_no=1,
                    item_code="SKU-2",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10.00"),
                    gross_amount=Decimal("10.00"),
                ),
            ]
        )
        destination = ExportDestination(
            id="sales-audit-destination",
            name="SalesAudit",
            kind="file",
            format="xml",
            config={"target_application": "SalesAudit"},
            enabled=True,
        )
        db.add(destination)
        await db.flush()
        batches = [
            ExportBatch(
                id="batch-tx",
                destination_id=destination.id,
                dataset="audited_transactions",
                status="Acknowledged",
                idempotency_key="key-tx",
                created_by="finance@example.test",
                acked_at=NOW,
            ),
            ExportBatch(
                id="batch-line",
                destination_id=destination.id,
                dataset="oracle_poslog",
                status="Sent",
                idempotency_key="key-line",
                created_by="finance@example.test",
                sent_at=NOW,
            ),
            ExportBatch(
                id="batch-unrelated",
                destination_id=destination.id,
                dataset="oracle_poslog",
                status="Sent",
                idempotency_key="key-unrelated",
                created_by="finance@example.test",
                sent_at=NOW,
            ),
        ]
        db.add_all(batches)
        await db.flush()
        db.add_all(
            [
                ExportItem(
                    id="item-tx",
                    batch_id="batch-tx",
                    destination_id=destination.id,
                    dataset="audited_transactions",
                    object_id="t1",
                    object_version="v1",
                    state="Delivered",
                    store_id="S1",
                    business_date="2026-10-01",
                    delivered_at=NOW,
                ),
                ExportItem(
                    id="item-line",
                    batch_id="batch-line",
                    destination_id=destination.id,
                    dataset="oracle_poslog",
                    object_id="line-1",
                    object_version="content-v1",
                    state="Delivered",
                    store_id="S1",
                    business_date="2026-10-01",
                    delivered_at=NOW,
                ),
                ExportItem(
                    id="item-unrelated",
                    batch_id="batch-unrelated",
                    destination_id=destination.id,
                    dataset="oracle_poslog",
                    object_id="line-2",
                    object_version="content-v1",
                    state="Delivered",
                    store_id="S1",
                    business_date="2026-10-01",
                    delivered_at=NOW,
                ),
            ]
        )
        await db.flush()

        result = await transaction_audit_trail("t1", 1, 25, "json", db=db, user=FINANCE)

        assert result["total"] == 0
        assert {row["id"] for row in result["export_revisions"]} == {"item-tx", "item-line"}
        by_dataset = {row["dataset"]: row for row in result["export_revisions"]}
        assert by_dataset["audited_transactions"]["batch_status"] == "Acknowledged"
        assert by_dataset["oracle_poslog"]["object_version"] == "content-v1"
        assert result["export_revisions_truncated"] is False

        older = await transaction_audit_trail(
            "t1", 1, 25, "json", db=db, user=FINANCE, export_page=2, export_page_size=1
        )
        assert len(older["export_revisions"]) == 1
        assert older["export_revisions_page"] == 2
        assert older["export_revisions_truncated"] is False

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())
