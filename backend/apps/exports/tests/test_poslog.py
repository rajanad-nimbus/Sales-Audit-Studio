"""POSLog is selected from eligible sales and returns and reserved by Store Day."""

import asyncio
import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

from models import (
    Base,
    CanonicalTransaction,
    ExportBatch,
    ExportDestination,
    ExportItem,
    RegisterEvent,
    StoreDay,
    TransactionLine,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.delivery import render, write_file_delivery
from apps.exports.poslog import build_poslog

DAY = "2026-11-01"
EVENT = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)


def transaction(identifier, business_date=DAY):
    return CanonicalTransaction(
        id=identifier,
        business_date=business_date,
        transaction_date=EVENT,
        event_timestamp=EVENT,
        processing_timestamp=EVENT,
        settlement_date=DAY,
        transaction_type="Sale",
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("9.00"),
        store_id="42",
        register_id="03",
        transaction_number=identifier,
        channel_id="store",
        reconciliation_status="Matched",
        disposition="Closed",
        detail_status="Balanced",
    )


def test_poslog_selects_and_delivers_eligible_store_day_xml_once():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="Sales audit POSLog",
                    kind="file",
                    format="xml",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        StoreDay(id="day", store_id="42", business_date=DAY, status="Closed"),
                        StoreDay(
                            id="day-next",
                            store_id="42",
                            business_date="2026-11-02",
                            status="Closed",
                        ),
                        transaction("tx-1"),
                        transaction("tx-2", "2026-11-02"),
                        TransactionLine(
                            id="line-1",
                            transaction_id="tx-1",
                            line_no=1,
                            item_code="SKU<&1",
                            description="Snack & drink",
                            quantity=Decimal("2"),
                            unit_price=Decimal("4.50"),
                            gross_amount=Decimal("9.00"),
                            tax_amount=Decimal("0.50"),
                            source_attributes={"department": "4"},
                        ),
                        TransactionLine(
                            id="line-2",
                            transaction_id="tx-2",
                            line_no=1,
                            item_code="SKU-2",
                            description="Later sale",
                            quantity=Decimal("1"),
                            unit_price=Decimal("3.00"),
                            gross_amount=Decimal("3.00"),
                            tax_amount=Decimal("0.00"),
                            source_attributes={"department": "4"},
                        ),
                    ]
                )
                await db.commit()
                records, items, _, _ = await build_poslog(db, destination)
                assert len(records) == len(items) == 1
                assert records[0]["item"] == "SKU<&1"
                body = render(destination, "oracle_poslog", records, None, "key")
                payload = ElementTree.fromstring(body)
                assert payload.findtext("Transaction/RetailStoreID") == "42"
                assert payload.findtext("Transaction/WorkstationID") == ""
                assert payload.findtext("Transaction/TillID") == "03"
                assert (
                    payload.findtext("Transaction/RetailTransaction/LineItem/Item/ItemID")
                    == "SKU<&1"
                )
                assert (
                    payload.findtext("Transaction/RetailTransaction/LineItem/Item/Description")
                    == "Snack & drink"
                )
                filename_batch = ExportBatch(
                    id="filename-batch",
                    destination_id="sales-audit",
                    dataset="oracle_poslog",
                    status="Pending",
                    idempotency_key="filename-key",
                    created_by="it",
                    payload_hash=hashlib.sha256(body).hexdigest(),
                )
                published = Path(
                    write_file_delivery(
                        destination,
                        filename_batch,
                        body,
                        Path("/tmp") / "poslog-test-export",
                    )
                )
                assert published.name.startswith("POSLOG_42_20261101_")
                assert (
                    hashlib.sha256(body).hexdigest()
                    in published.with_suffix(".xml.sha256").read_text()
                )
                batch = ExportBatch(
                    id="batch-1",
                    destination_id="sales-audit",
                    dataset="oracle_poslog",
                    status="Sent",
                    idempotency_key="key",
                    created_by="it",
                )
                db.add(batch)
                db.add(
                    ExportItem(
                        id="export-1",
                        batch_id=batch.id,
                        destination_id="sales-audit",
                        dataset="oracle_poslog",
                        object_id="line-1",
                        object_version=items[0][1],
                        state="Delivered",
                        store_id="42",
                        business_date=DAY,
                    )
                )
                await db.commit()
                repeated, _, _, _ = await build_poslog(db, destination)
                assert len(repeated) == 1
                assert repeated[0]["transaction_id"] == "tx-2"
                changed_line = await db.get(TransactionLine, "line-1")
                changed_line.gross_amount = Decimal("10.00")
                await db.commit()
                import pytest
                from fastapi import HTTPException

                with pytest.raises(HTTPException) as changed:
                    await build_poslog(db, destination)
                assert changed.value.status_code == 409
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_poslog_excludes_a_sale_post_voided_before_first_delivery():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit", name="Sales audit POSLog", kind="file", format="xml",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all([
                    destination,
                    StoreDay(id="day", store_id="42", business_date=DAY, status="Closed"),
                    transaction("7"),
                    TransactionLine(
                        id="line-7", transaction_id="7", line_no=1, item_code="SKU-7",
                        quantity=Decimal("1"), unit_price=Decimal("9"),
                        gross_amount=Decimal("9"), tax_amount=Decimal("0"),
                    ),
                    RegisterEvent(
                        id="void-7", source_record_id="void-7", source_format="RTLOG",
                        store_id="42", business_date=DAY, register_id="03", event_time=EVENT,
                        event_type="post_void", transaction_number="8",
                        original_transaction_number="7", original_register_id="03",
                        details={}, amount=Decimal("9"), currency="USD",
                    ),
                ])
                await db.commit()
                records, items, _, _ = await build_poslog(db, destination)
                assert records == []
                assert items == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_poslog_holds_day_when_a_previously_delivered_sale_is_post_voided():
    async def run():
        import pytest
        from fastapi import HTTPException

        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit", name="Sales audit POSLog", kind="file", format="xml",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all([
                    destination,
                    StoreDay(id="day", store_id="42", business_date=DAY, status="Closed"),
                    transaction("7"),
                    TransactionLine(
                        id="line-7", transaction_id="7", line_no=1, item_code="SKU-7",
                        quantity=Decimal("1"), unit_price=Decimal("9"),
                        gross_amount=Decimal("9"), tax_amount=Decimal("0"),
                    ),
                    ExportBatch(
                        id="prior-batch", destination_id="sales-audit", dataset="oracle_poslog",
                        status="Sent", idempotency_key="prior-key", created_by="it",
                    ),
                    ExportItem(
                        id="prior-item", batch_id="prior-batch", destination_id="sales-audit",
                        dataset="oracle_poslog", object_id="line-7", object_version="prior-v1",
                        state="Delivered", store_id="42", business_date=DAY,
                    ),
                    RegisterEvent(
                        id="void-7", source_record_id="void-7", source_format="RTLOG",
                        store_id="42", business_date=DAY, register_id="03", event_time=EVENT,
                        event_type="post_void", transaction_number="8",
                        original_transaction_number="7", original_register_id="03",
                        details={}, amount=Decimal("9"), currency="USD",
                    ),
                ])
                await db.commit()
                with pytest.raises(HTTPException) as held:
                    await build_poslog(db, destination)
                assert held.value.status_code == 409
                assert "post-voided" in held.value.detail
        finally:
            await engine.dispose()

    asyncio.run(run())
