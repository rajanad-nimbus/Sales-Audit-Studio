"""Oracle SIMT receives one reversal and one revised line per approved quantity edit."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    Base,
    CanonicalTransaction,
    Case,
    ExportDestination,
    SalesAuditErrorDefinition,
    SourceRecord,
    StoreDay,
    SystemOption,
    TransactionAdjustment,
    TransactionLine,
)
from models import (
    Exception as ExceptionRow,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.audit.models import AuditEvent
from apps.exports.delivery import render
from apps.exports.sim_revisions import build_sim_revisions, render_simt
from apps.system.options import EXPORT_UNIT_KEY

DAY = "2026-11-01"
EVENT = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)


def test_simt_quantity_revision_exports_signed_reversal_and_revised_line_once(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sim", name="Oracle SIM", kind="file", format="flat",
                    config={"target_application": "SIM"},
                )
                source = SourceRecord(
                    id="source", source_system="POS", source_version="v1",
                    source_record_id="sale-1234", delivery_id="delivery-1", payload=b"{}",
                    payload_hash="a" * 64, received_at=EVENT, source_event_time=EVENT,
                )
                manual_source = SourceRecord(
                    id="manual-source", source_system="ManualAdjustment", source_version="v1",
                    source_record_id="return-2345", delivery_id="manual-delivery", payload=b"{}",
                    payload_hash="b" * 64, received_at=EVENT, source_event_time=EVENT,
                )
                tx = CanonicalTransaction(
                    id="tx", business_date=DAY, transaction_date=EVENT, event_timestamp=EVENT,
                    processing_timestamp=EVENT, settlement_date=DAY, transaction_type="Sale",
                    source_lineage="pos-map-v1", currency="USD", signed_amount=Decimal("10.00"),
                    store_id="42", channel_id="store", source_record_id="source",
                    transaction_number="1234", reconciliation_status="Matched", disposition="Open",
                    detail_status="Unbalanced",
                )
                line = TransactionLine(
                    id="line", transaction_id="tx", line_no=1, item_code="SKU-1",
                    quantity=Decimal("2.250"), unit_price=Decimal("10.00"),
                    gross_amount=Decimal("22.50"),
                    source_attributes={"item_type": "ITEM", "selling_unit": "EA", "sales_type": "R"},
                )
                return_tx = CanonicalTransaction(
                    id="tx-return", business_date=DAY, transaction_date=EVENT, event_timestamp=EVENT,
                    processing_timestamp=EVENT, settlement_date=DAY, transaction_type="Return",
                    source_lineage="manual-v1", currency="USD", signed_amount=Decimal("-10.00"),
                    store_id="42", channel_id="store", source_record_id="manual-source",
                    transaction_number="2345", reconciliation_status="Matched", disposition="Open",
                    detail_status="Unbalanced",
                )
                return_line = TransactionLine(
                    id="return-line", transaction_id="tx-return", line_no=2, item_code="SKU-2",
                    quantity=Decimal("-2.000"), unit_price=Decimal("10.00"),
                    gross_amount=Decimal("-20.00"),
                    source_attributes={"item_type": "REF", "selling_unit": "EA", "sales_type": "E"},
                )
                day = StoreDay(id="day", store_id="42", business_date=DAY, status="Auditing", totals_stale=False)
                adjustment = TransactionAdjustment(
                    id="adjustment-1", transaction_id="tx", adjustment_type="ItemQuantity",
                    proposed_values={
                        "line_no": 1, "before_quantity": "1.000", "applied_quantity": "2.250",
                        "before_item_code": "SKU-1", "before_source_attributes": {
                            "item_type": "ITEM", "selling_unit": "EA", "sales_type": "R",
                        }, "applied_source_attributes": {
                            "item_type": "ITEM", "selling_unit": "EA", "sales_type": "R",
                        }, "before_unit_price": "10.00", "applied_unit_price": "10.00",
                        "before_gross_amount": "10.00", "applied_gross_amount": "22.50",
                    },
                    rationale="Approved quantity correction", status="Approved", proposed_by="auditor",
                    reviewed_by="reviewer", reviewed_at=EVENT,
                )
                non_quantity_adjustment = TransactionAdjustment(
                    id="item-adjustment", transaction_id="tx", adjustment_type="Item",
                    proposed_values={"line_no": 1, "before_item_code": "SKU-1", "item_code": "SKU-2"},
                    rationale="Approved item code correction", status="Approved", proposed_by="auditor",
                    reviewed_by="reviewer", reviewed_at=EVENT,
                )
                db.add_all([destination, source, tx, line, day, adjustment, non_quantity_adjustment])
                return_adjustment = TransactionAdjustment(
                    id="return-adjustment", transaction_id="tx-return", adjustment_type="ItemQuantity",
                    proposed_values={
                        "line_no": 2, "before_quantity": "-1.000", "applied_quantity": "-2.000",
                        "before_item_code": "SKU-2", "before_source_attributes": {
                            "item_type": "REF", "selling_unit": "EA", "sales_type": "E",
                        }, "applied_source_attributes": {
                            "item_type": "REF", "selling_unit": "EA", "sales_type": "E",
                        }, "before_unit_price": "10.00", "applied_unit_price": "10.00",
                        "before_gross_amount": "-10.00", "applied_gross_amount": "-20.00",
                    },
                    rationale="Approved return quantity correction", status="Approved", proposed_by="auditor",
                    reviewed_by="reviewer", reviewed_at=EVENT,
                )
                db.add_all([manual_source, return_tx, return_line, return_adjustment])
                await db.commit()

                records, items, _, _ = await build_sim_revisions(db, destination)
                assert len(records) == 2
                record = next(row for row in records if row["transaction_number"] == "1234")
                return_record = next(row for row in records if row["transaction_number"] == "2345")
                assert record["revision_number"] == 1
                assert record["transaction_type"] == "SALES"
                assert record["pos_indicator"] == "Y"
                assert [Decimal(item["quantity"]) for item in record["items"]] == [Decimal("-1.000"), Decimal("2.250")]
                assert [Decimal(item["sales_value"]) for item in record["items"]] == [Decimal("-10.00"), Decimal("22.50")]
                assert return_record["transaction_type"] == "RETURN" and return_record["pos_indicator"] == "N"
                assert [Decimal(item["quantity"]) for item in return_record["items"]] == [Decimal("1.000"), Decimal("-2.000")]
                assert [Decimal(item["sales_value"]) for item in return_record["items"]] == [Decimal("10.00"), Decimal("-20.00")]
                assert {item[0] for item in items} == {adjustment.id, return_adjustment.id}

                body = render(destination, "sim_revisions", records, None, "idempotency-key").decode().splitlines()
                assert [row[:5].strip() for row in body] == ["FHEAD", "THEAD", "TDETL", "TDETL", "TTAIL", "THEAD", "TDETL", "TDETL", "TTAIL", "FTAIL"]
                assert body[0][15:19] == "SIMT" and body[0][19:29] == "0000000042"
                assert body[2][186:187] == "N" and body[2][187:199] == "000000010000"
                assert body[3][186:187] == "P" and body[3][187:199] == "000000022500"
                assert body[6][186:187] == "P" and body[6][187:199] == "000000010000"
                assert body[7][186:187] == "N" and body[7][187:199] == "000000020000"
                assert body[-1][-10:] == "0000000008"

                definition = SalesAuditErrorDefinition(
                    code="SIM001", description="SIM blocking error", short_description="SIM error",
                    recommended_solution="Resolve the SIM error", active=True,
                    export_impact_configured=True, export_block_destinations=["Oracle SIM"],
                )
                case = Case(
                    id="case", case_number="CASE-1", case_type="Transaction", business_date=DAY,
                    store_id="42", currency="USD",
                )
                error = ExceptionRow(
                    id="error", case_id="case", exception_type="SIM001", exception_family="SIM",
                    source_system="POS", detection_origin="Rule", detection_rule_id="SIM-RULE",
                    exception_amount=Decimal("1.00"), estimated_exposure=Decimal("1.00"),
                    severity="Medium", confidence="High", close_impact="No", status="Open",
                )
                created = AuditEvent(
                    id="created", event_type="CASE_CREATED", actor="system", object_type="Case",
                    object_id="case", case_id="case", action_description="Linked transaction",
                    after_state={"transaction_ids": ["tx"]},
                )
                db.add_all([definition, case, error, created])
                await db.commit()
                blocked, _, _, _ = await build_sim_revisions(db, destination)
                assert blocked == []  # Store Day unit skips the full day when a SIM error blocks.
                db.add(SystemOption(key=EXPORT_UNIT_KEY, value="Transaction", updated_at=EVENT))
                await db.commit()
                blocked, _, _, _ = await build_sim_revisions(db, destination)
                assert len(blocked) == 1 and blocked[0]["transaction_number"] == "2345"
                error.status = "Resolved"
                await db.commit()
                records, items, _, _ = await build_sim_revisions(db, destination)
                assert len(records) == 2

                from apps.exports import routes
                from apps.exports.schemas import RunIn

                monkeypatch.setattr(routes, "EXPORT_DIR", tmp_path)
                result = await routes.run_export(
                    RunIn(destination_id="sim", dataset="sim_revisions"),
                    db,
                    {"user": "it@example.test", "role": "it"},
                )
                assert result["status"] == "Sent" and result["batch_count"] == 1
                assert result["record_count"] == 2
                files = list(tmp_path.joinpath("Oracle_SIM").glob("SIMT_*.dat"))
                assert len(files) == 1 and os.path.exists(str(files[0]) + ".sha256")
                assert os.path.basename(files[0]).startswith("SIMT_0000000042_20261101_")
                assert files[0].stat().st_mode & 0o777 == 0o600
                assert files[0].parent.stat().st_mode & 0o777 == 0o700
                published_lines = files[0].read_text().splitlines()
                assert [row[:5].strip() for row in published_lines] == ["FHEAD", "THEAD", "TDETL", "TDETL", "TTAIL", "THEAD", "TDETL", "TDETL", "TTAIL", "FTAIL"]

                repeated, _, _, _ = await build_sim_revisions(db, destination)
                assert repeated == []
                next_adjustment = TransactionAdjustment(
                    id="adjustment-2", transaction_id="tx", adjustment_type="ItemQuantity",
                    proposed_values={
                        "line_no": 1, "before_quantity": "2.250", "applied_quantity": "3.250",
                        "before_item_code": "SKU-1", "before_source_attributes": {
                            "item_type": "ITEM", "selling_unit": "EA", "sales_type": "R",
                        }, "applied_source_attributes": {
                            "item_type": "ITEM", "selling_unit": "EA", "sales_type": "R",
                        }, "before_unit_price": "10.00", "applied_unit_price": "10.00",
                        "before_gross_amount": "22.50", "applied_gross_amount": "32.50",
                    },
                    rationale="Second approved quantity revision", status="Approved", proposed_by="auditor",
                    reviewed_by="reviewer", reviewed_at=EVENT + timedelta(seconds=1),
                )
                db.add(next_adjustment)
                await db.commit()
                next_records, next_items, _, _ = await build_sim_revisions(db, destination)
                assert len(next_records) == 1
                assert next_records[0]["transaction_number"] == "1234"
                assert next_records[0]["revision_number"] == 2
                assert [Decimal(item["quantity"]) for item in next_records[0]["items"]] == [Decimal("-2.250"), Decimal("3.250")]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_simt_requires_an_explicit_sim_target_and_validates_oracle_field_widths():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine)() as db:
                wrong = ExportDestination(id="generic", name="Generic", kind="file", format="flat", config={})
                with pytest.raises(HTTPException, match="targeted to Oracle SIM"):
                    await build_sim_revisions(db, wrong)
                invalid = [{
                    "store_id": "42", "business_date": DAY, "file_create_date": "20261101000000",
                    "transaction_number": "1234", "revision_number": 1, "transaction_date": "20261101093000",
                    "transaction_type": "SALES", "pos_indicator": "Y",
                    "items": [{
                        "item_sequence": 1, "item": "X" * 26, "item_number_type": "ITEM",
                        "item_status": "S", "quantity": "1", "sales_value": "1", "unit_retail": "1",
                    }],
                }]
                with pytest.raises(HTTPException, match="item exceeds"):
                    render_simt(invalid)
        finally:
            await engine.dispose()

    asyncio.run(run())
