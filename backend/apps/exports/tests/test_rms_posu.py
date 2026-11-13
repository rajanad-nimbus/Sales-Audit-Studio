"""Oracle POSU sales/returns rollups are reserved one Store Day at a time."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    Base,
    CanonicalTransaction,
    ExportBatch,
    ExportDestination,
    ExportItem,
    StoreDay,
    SystemOption,
    TransactionLine,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.rms_posu import build_rms_posu
from apps.system.options import EXPORT_UNIT_KEY

DAY = "2026-11-01"
EVENT = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)


def sale(transaction_id: str, *, kind="Sale", store="42", code="SKU-1", sales_type="R"):
    return CanonicalTransaction(
        id=transaction_id,
        business_date=DAY,
        transaction_date=EVENT,
        event_timestamp=EVENT,
        processing_timestamp=EVENT,
        settlement_date=DAY,
        transaction_type=kind,
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("12.00"),
        store_id=store,
        channel_id="store",
        reconciliation_status="Matched",
        disposition="Closed",
        detail_status="Balanced",
    )


def line(line_id: str, transaction_id: str, *, quantity="1", value="12.00", attrs=None):
    return TransactionLine(
        id=line_id,
        transaction_id=transaction_id,
        line_no=1,
        item_code="SKU-1",
        quantity=Decimal(quantity),
        unit_price=Decimal("12.00"),
        gross_amount=Decimal(value),
        tax_code=(attrs or {}).get("tax_code", "VAT"),
        tax_rate=Decimal((attrs or {}).get("tax_rate", "0.05")),
        tax_amount=Decimal((attrs or {}).get("tax_amount", "0.60")),
        source_attributes={
            "item_type": "ITEM",
            "department": "0042",
            "class": "0012",
            "subclass": "0003",
            "selling_unit": "EA",
            "sales_type": "R",
            **(attrs or {}),
        },
    )


def test_posu_rolls_sales_by_item_price_sales_type_and_tax_and_keeps_return_keys():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="rms",
                    name="RMS Production",
                    kind="file",
                    format="flat",
                    config={"target_application": "RMS"},
                )
                day = StoreDay(id="day", store_id="42", business_date=DAY, status="Closed")
                sale1, sale2 = sale("sale-1"), sale("sale-2")
                return_tx = sale("return-1", kind="Return")
                db.add_all(
                    [
                        destination,
                        day,
                        sale1,
                        sale2,
                        return_tx,
                        line("line-1", "sale-1"),
                        line("line-2", "sale-2"),
                        line(
                            "line-r",
                            "return-1",
                            quantity="1",
                            attrs={
                                "no_inventory_return": "Y",
                                "return_disposition": "DAMAGED",
                                "return_warehouse": "0000000002",
                            },
                        ),
                    ]
                )
                await db.commit()

                records, items, _, _ = await build_rms_posu(db, destination)

                sales = next(record for record in records if record["transaction_type"] == "S")
                returns = next(record for record in records if record["transaction_type"] == "R")
                assert len(records) == 2
                assert sales["quantity"] == Decimal("2")
                assert sales["sales_value"] == Decimal("24.00")
                assert sales["taxes"] == [{"tax_code": "VAT", "rate": "0.0500", "amount": "1.20"}]
                assert returns["no_inventory_return"] == "Y"
                assert returns["return_disposition"] == "DAMAGED"
                assert returns["return_warehouse"] == "0000000002"
                assert "price_reason" not in sales
                assert {item[0] for item in items} == {"line-1", "line-2", "line-r"}

                batch = ExportBatch(
                    id="batch-rms",
                    destination_id="rms",
                    dataset="rms_posu",
                    status="Sent",
                    idempotency_key="rms-posu-key",
                    created_by="it",
                )
                db.add(batch)
                for index, (line_id, version, metadata) in enumerate(items):
                    db.add(
                        ExportItem(
                            id=f"export-item-{index}",
                            batch_id=batch.id,
                            destination_id="rms",
                            dataset="rms_posu",
                            object_id=line_id,
                            object_version=version,
                            state="Delivered",
                            store_id=metadata["store_id"],
                            business_date=metadata["business_date"],
                        )
                    )
                await db.commit()
                repeated, _, _, _ = await build_rms_posu(db, destination)
                assert repeated == []

                changed_line = await db.get(TransactionLine, "line-1")
                changed_line.gross_amount = Decimal("11.00")
                await db.commit()
                with pytest.raises(HTTPException) as stale_revision:
                    await build_rms_posu(db, destination)
                assert stale_revision.value.status_code == 409
                assert "reversal-capable" in stale_revision.value.detail
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_posu_holds_multiple_rms_tax_codes_until_one_applicable_code_is_selected():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="rms",
                    name="RMS",
                    kind="file",
                    format="flat",
                    config={"target_application": "RMS"},
                )
                db.add_all(
                    [
                        destination,
                        StoreDay(id="day", store_id="42", business_date=DAY, status="Closed"),
                        sale("sale-multi-tax"),
                        line(
                            "line-multi-tax",
                            "sale-multi-tax",
                            attrs={
                                "tax_code": "VAT1",
                                "tax_rate": "0.05",
                                "tax_amount": "0.60",
                            },
                        ),
                        line(
                            "line-multi-tax-2",
                            "sale-multi-tax",
                            value="12.00",
                            attrs={
                                "tax_code": "VAT2",
                                "tax_rate": "0.02",
                                "tax_amount": "0.24",
                            },
                        ),
                    ]
                )
                await db.flush()
                from models import TransactionTax

                db.add_all(
                    [
                        TransactionTax(
                            id="tax-1",
                            transaction_id="sale-multi-tax",
                            tax_code="VAT1",
                            tax_name="VAT 1",
                            rate=Decimal("0.05"),
                            taxable_amount=Decimal("12"),
                            tax_amount=Decimal("0.60"),
                        ),
                        TransactionTax(
                            id="tax-2",
                            transaction_id="sale-multi-tax",
                            tax_code="VAT2",
                            tax_name="VAT 2",
                            rate=Decimal("0.02"),
                            taxable_amount=Decimal("12"),
                            tax_amount=Decimal("0.24"),
                        ),
                    ]
                )
                await db.commit()

                with pytest.raises(HTTPException, match="one tax code per POSU item"):
                    await build_rms_posu(db, destination)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_posu_requires_rms_target_and_store_day_file_boundary(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from apps.exports import routes
                from apps.exports.schemas import RunIn

                monkeypatch.setattr(routes, "EXPORT_DIR", tmp_path)
                generic = ExportDestination(
                    id="generic", name="Generic", kind="file", format="flat", config={}
                )
                await db.merge(generic)
                await db.commit()
                with pytest.raises(HTTPException, match="targeted to Oracle RMS"):
                    await build_rms_posu(db, generic)

                rms = ExportDestination(
                    id="rms",
                    name="RMS",
                    kind="file",
                    format="flat",
                    config={"target_application": "RMS"},
                )
                db.add_all(
                    [
                        rms,
                        sale("open-day"),
                        line("line-open", "open-day"),
                        StoreDay(id="closed-42", store_id="42", business_date=DAY, status="Closed"),
                        StoreDay(id="closed-43", store_id="43", business_date=DAY, status="Closed"),
                        sale("closed-42-tx", store="42"),
                        sale("closed-43-tx", store="43"),
                        line("line-42", "closed-42-tx"),
                        line("line-43", "closed-43-tx"),
                        SystemOption(key=EXPORT_UNIT_KEY, value="Store Day", updated_at=EVENT),
                    ]
                )
                await db.commit()
                records, _, _, _ = await build_rms_posu(db, rms)
                assert len(records) == 1

                option = await db.get(SystemOption, EXPORT_UNIT_KEY)
                option.value = "Transaction"
                await db.commit()
                rms = await db.get(ExportDestination, "rms")
                records, _, _, _ = await build_rms_posu(db, rms)
                assert len(records) == 1

                result = await routes.run_export(
                    RunIn(destination_id="rms", dataset="rms_posu"),
                    db,
                    {"user": "it@example.test", "role": "it"},
                )
                assert result["status"] == "Sent"
                next_records, _, _, _ = await build_rms_posu(db, rms)
                assert result["batch_count"] == 1
                files = sorted(tmp_path.joinpath("RMS").glob("POSU_*.dat"))
                assert len(files) == 1
                assert all(path.read_text().startswith("FHEAD") for path in files)

                repeat = await routes.run_export(
                    RunIn(destination_id="rms", dataset="rms_posu"),
                    db,
                    {"user": "it@example.test", "role": "it"},
                )
                assert repeat["count"] == 0
                assert len(list(tmp_path.joinpath("RMS").glob("POSU_*.dat"))) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())
