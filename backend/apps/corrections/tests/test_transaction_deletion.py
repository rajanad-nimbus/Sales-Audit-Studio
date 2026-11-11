"""Governed transaction deletion scenarios through the correction workflow."""

import asyncio
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import Base, CanonicalTransaction, SourceRecord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.corrections.effects import effective_amounts
from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.service import ingest
from apps.totals.calculation import load_transaction_batch


def test_finance_approval_deletes_transaction_without_erasing_source_history():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "day-one",
                    [
                        {
                            "source_record_id": "sale-1",
                            "record_type": "Sale",
                            "event_time": "2026-12-01T09:00:00Z",
                            "store_id": "S1",
                            "amount": "24.50",
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                source_record_id = transaction.source_record_id

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="DeleteTransaction",
                        proposed_values={"confirmation": "DELETE"},
                        rationale="Duplicate transaction confirmed against receipt",
                    ),
                    db,
                    {"role": "analyst", "user": "auditor.user"},
                )

                transaction = (
                    await db.execute(
                        select(CanonicalTransaction).where(CanonicalTransaction.id == transaction.id)
                    )
                ).scalar_one()
                assert proposal["status"] == "Proposed"
                assert transaction.disposition != "Deleted"

                transaction.signed_amount = Decimal("25.00")
                await db.commit()
                with pytest.raises(HTTPException) as stale:
                    await approve_adjustment(
                        proposal["id"], db, {"role": "finance", "user": "finance.user"}
                    )
                assert stale.value.status_code == 409
                assert proposal["status"] == "Proposed"

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="DeleteTransaction",
                        proposed_values={"confirmation": "DELETE"},
                        rationale="Duplicate receipt confirmed after refresh",
                    ),
                    db,
                    {"role": "analyst", "user": "auditor.user"},
                )
                approved = await approve_adjustment(
                    proposal["id"], db, {"role": "finance", "user": "finance.user"}
                )

                retained = (
                    await db.execute(
                        select(CanonicalTransaction).where(CanonicalTransaction.id == transaction.id)
                    )
                ).scalar_one()
                source = (
                    await db.execute(select(SourceRecord).where(SourceRecord.id == source_record_id))
                ).scalar_one()
                assert approved["status"] == "Approved"
                assert retained.disposition == "Deleted"
                assert retained.reconciliation_status == "Deleted"
                assert source.status == "Processed"
                assert await effective_amounts(db, [retained]) == {retained.id: 0}
                assert await load_transaction_batch(db, "S1", "2026-12-01", None) == []
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("batch_status", "item_state"),
    [("Pending", "Pending"), ("Sent", "Delivered"), ("Acknowledged", "Delivered")],
)
def test_downstream_delivery_blocks_transaction_deletion(batch_status, item_state):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "delivery-case",
                    [
                        {
                            "source_record_id": "delivered-sale",
                            "record_type": "Sale",
                            "event_time": "2026-12-01T09:00:00Z",
                            "store_id": "S1",
                            "amount": "24.50",
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                db.add(
                    ExportDestination(
                        id="destination",
                        name="ERP",
                        kind="file",
                        format="json",
                        config={},
                    )
                )
                db.add(
                    ExportBatch(
                        id="batch",
                        destination_id="destination",
                        dataset="audited_transactions",
                        status=batch_status,
                        idempotency_key="a" * 64,
                        created_by="test",
                    )
                )
                db.add(
                    ExportItem(
                        id="export-item",
                        batch_id="batch",
                        destination_id="destination",
                        dataset="audited_transactions",
                        object_id=transaction.id,
                        state=item_state,
                    )
                )
                await db.flush()
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="DeleteTransaction",
                        proposed_values={"confirmation": "DELETE"},
                        rationale="Duplicate transaction confirmed against receipt",
                    ),
                    db,
                    {"role": "analyst", "user": "auditor.user"},
                )

                with pytest.raises(HTTPException) as blocked:
                    await approve_adjustment(
                        proposal["id"], db, {"role": "finance", "user": "finance.user"}
                    )

                assert blocked.value.status_code == 409
                await db.refresh(transaction)
                assert transaction.disposition != "Deleted"
                assert proposal["status"] == "Proposed"
        finally:
            await engine.dispose()

    asyncio.run(run())
