import asyncio
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal

from models import Base, ExportBatch, ExportDestination, ExportItem, RegisterEvent, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports import selection
from apps.exports.selection import build


def test_reim_dsd_exports_only_audited_eligible_paid_outs_and_versions_content():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="reim", name="ReIM", kind="file", format="json", config={}
                )
                db.add(destination)
                db.add_all(
                    [
                        StoreDay(id="closed", store_id="S1", business_date="2026-10-01", status="Closed"),
                        StoreDay(id="open", store_id="S2", business_date="2026-10-01", status="Open"),
                    ]
                )

                def event(event_id, store="S1", subtype="MV", audit_code=None, audited=True, details=None):
                    return RegisterEvent(
                        id=event_id,
                        source_record_id=event_id,
                        source_format="rtlog",
                        store_id=store,
                        business_date="2026-10-01",
                        register_id="01",
                        cashier_id="C1",
                        event_time=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        event_type="paid_out",
                        sub_type=subtype,
                        transaction_number=event_id,
                        reason_code="SUPPLY",
                        details=details or {},
                        amount=Decimal("25.00"),
                        currency="USD",
                        audited=audited,
                        audit_code=audit_code,
                    )

                db.add_all(
                    [
                        event(
                            "eligible",
                            details={
                                "vendor_number": "V1",
                                "vendor_invoice_number": "INV1",
                                "payment_reference_number": "PAY1",
                                "proof_of_delivery_number": "POD1",
                            },
                        ),
                        event(
                            "expense-no-pod",
                            subtype="EV",
                            details={
                                "vendor_number": "V2",
                                "vendor_invoice_number": "INV2",
                            },
                        ),
                        event("no-match-reference", subtype="EV"),
                        event("employee", subtype="EE"),
                        event("error", audit_code="PAIDOUT_REASON_REQ"),
                        event("not-audited", audited=False),
                        event("open-day", store="S2"),
                    ]
                )
                await db.commit()

                records, items, _, _ = await build(db, destination, "reim_dsd_invoices")
                assert [record["event_id"] for record in records] == ["eligible", "expense-no-pod"]
                assert records[0]["vendor_invoice_number"] == "INV1"
                assert records[0]["assumed_paid"] is True
                assert records[0]["assumed_received"] is True
                assert records[1]["assumed_paid"] is True
                assert records[1]["assumed_received"] is False
                assert items[0][0] == "eligible"
                first_version = items[0][1]

                corrected_record = {**records[0], "payment_reference_number": "PAY2"}
                corrected_version = "v" + hashlib.sha256(
                    json.dumps(corrected_record, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()[:39]
                assert corrected_version != first_version

                batch = ExportBatch(
                    id="old-batch",
                    destination_id="reim",
                    dataset="reim_dsd_invoices",
                    idempotency_key="old-batch-key",
                    created_by="it",
                )
                db.add(batch)
                db.add_all(
                    [
                        ExportItem(
                            id=f"old-item-{object_id}",
                            batch_id=batch.id,
                            destination_id="reim",
                            dataset="reim_dsd_invoices",
                            object_id=object_id,
                            object_version=version,
                            state="Pending",
                        )
                        for object_id, version, _ in items
                    ]
                )
                await db.flush()
                saved_event = await db.get(RegisterEvent, "eligible")
                saved_event.details = {**saved_event.details, "payment_reference_number": "PAY2"}
                await db.commit()
                revised_records, revised_items, _, _ = await build(
                    db, destination, "reim_dsd_invoices"
                )
                assert len(revised_records) == 1
                assert revised_records[0]["payment_reference_number"] == "PAY2"
                assert revised_items[0][1] == corrected_version
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_reim_dsd_selection_fills_batch_after_reserved_versions(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="reim", name="ReIM", kind="file", format="json", config={}
                )
                day = StoreDay(id="day", store_id="S1", business_date="2026-10-01", status="Closed")
                db.add_all([destination, day])
                for event_id in ("a-reserved", "b-available"):
                    db.add(
                        RegisterEvent(
                            id=event_id,
                            source_record_id=event_id,
                            source_format="rtlog",
                            store_id="S1",
                            business_date="2026-10-01",
                            event_time=datetime(2026, 10, 1, 10, tzinfo=UTC),
                            event_type="paid_out",
                            sub_type="MV",
                            transaction_number=event_id,
                            details={"vendor_invoice_number": f"INV-{event_id}"},
                            amount=Decimal("10.00"),
                            currency="USD",
                            audited=True,
                        )
                    )
                await db.commit()

                _, items, _, _ = await build(db, destination, "reim_dsd_invoices")
                first_item = items[0]
                batch = ExportBatch(
                    id="existing-batch",
                    destination_id="reim",
                    dataset="reim_dsd_invoices",
                    idempotency_key="existing-key",
                    created_by="it",
                )
                db.add(batch)
                db.add(
                    ExportItem(
                        id="existing-item",
                        batch_id=batch.id,
                        destination_id="reim",
                        dataset="reim_dsd_invoices",
                        object_id=first_item[0],
                        object_version=first_item[1],
                        state="Pending",
                    )
                )
                await db.commit()

                monkeypatch.setattr(selection, "MAX_BATCH", 1)
                records, items, _, _ = await build(db, destination, "reim_dsd_invoices")
                assert [record["event_id"] for record in records] == ["b-available"]
                assert [item[0] for item in items] == ["b-available"]
        finally:
            await engine.dispose()

    asyncio.run(run())
