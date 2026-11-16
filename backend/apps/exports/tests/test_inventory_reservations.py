"""Oracle ORIN exports retain only in-store order and layaway status events."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.delivery import render
from apps.exports.inventory_reservations import build_inventory_reservations
from apps.exports.routes import run_export
from apps.exports.schemas import RunIn
from apps.system.options import (
    EXPORT_UNIT_KEY,
    INVENTORY_RESERVATION_FROM_SIM_KEY,
    INVENTORY_RESERVATION_LAYAWAY_KEY,
)

DAY = "2026-11-01"
EVENT = datetime(2026, 11, 1, 9, 30, 0, tzinfo=UTC)


def transaction(transaction_id, store="0000000123", *, status="Closed", date=DAY):
    return CanonicalTransaction(
        id=transaction_id,
        business_date=date,
        transaction_date=EVENT,
        event_timestamp=EVENT,
        processing_timestamp=EVENT,
        settlement_date=date,
        transaction_type="Sale",
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10.00"),
        store_id=store,
        channel_id="store",
        reconciliation_status="Matched",
        disposition="Open",
        detail_status="Balanced",
    )


def line(line_id, transaction_id, line_no, code, *, sales_type="I"):
    return TransactionLine(
        id=line_id,
        transaction_id=transaction_id,
        line_no=line_no,
        item_code=f"SKU-{line_no}",
        description="Order item",
        quantity=Decimal("1.2500"),
        unit_price=Decimal("8.00"),
        gross_amount=Decimal("10.00"),
        source_attributes={
            "item_status_code": code,
            "item_type": "ITEM",
            "sales_type": sales_type,
            "department": "0042",
            "selling_unit": "EA",
            "customer_order_no": "ORDER-1",
        },
    )


def test_orin_selects_in_store_statuses_skips_external_and_respects_system_options():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="inventory",
                    name="RMS Inventory",
                    kind="file",
                    format="flat",
                    config={},
                )
                day = StoreDay(id="day", store_id="0000000123", business_date=DAY, status="Closed")
                tx = transaction("tx-1")
                db.add_all(
                    [
                        destination,
                        day,
                        tx,
                        line("line-lin", "tx-1", 1, "LIN"),
                        line("line-lco", "tx-1", 2, "LCO"),
                        line("line-ori", "tx-1", 3, "ORI"),
                        line("line-ext", "tx-1", 4, "ORI", sales_type="E"),
                        line("line-sale", "tx-1", 5, "S"),
                    ]
                )
                await db.commit()

                records, items, _, _ = await build_inventory_reservations(db, destination)
                assert [row["item_status"] for row in records] == ["LIN", "LCO", "ORI"]
                assert [item[0] for item in items] == ["line-lin", "line-lco", "line-ori"]
                assert records[0]["customer_order_number"] == "ORDER-1"
                assert records[0]["department"] == "0042"

                wrong_unit = ExportDestination(
                    id="webhook",
                    name="Webhook RMS",
                    kind="webhook",
                    format="flat",
                    config={},
                )
                with pytest.raises(HTTPException) as unsupported_destination:
                    await build_inventory_reservations(db, wrong_unit)
                assert unsupported_destination.value.status_code == 422

                db.add(
                    SystemOption(
                        key=INVENTORY_RESERVATION_LAYAWAY_KEY,
                        value="false",
                        updated_at=EVENT,
                    )
                )
                await db.commit()
                records, _, _, _ = await build_inventory_reservations(db, destination)
                assert [row["item_status"] for row in records] == ["ORI"]

                db.add_all(
                    [
                        SystemOption(
                            key=INVENTORY_RESERVATION_FROM_SIM_KEY,
                            value="true",
                            updated_at=EVENT,
                        ),
                    ]
                )
                await db.commit()
                records, _, _, _ = await build_inventory_reservations(db, destination)
                assert records == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_orin_uses_closed_store_day_gate_and_numeric_location_contract():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="inventory", name="RMS Inventory", kind="file", format="flat", config={}
                )
                db.add(SystemOption(key=EXPORT_UNIT_KEY, value="Transaction", updated_at=EVENT))
                tx = transaction("tx", "12")
                db.add_all(
                    [
                        destination,
                        StoreDay(id="day", store_id="12", business_date=DAY, status="Open"),
                        tx,
                        line("line", "tx", 1, "ORI"),
                    ]
                )
                await db.commit()
                records, _, _, _ = await build_inventory_reservations(db, destination)
                assert len(records) == 1  # Transaction unit is eligible while the day is open.
                day = await db.get(StoreDay, "day")
                day.status = "Closed"
                await db.commit()
                records, _, _, _ = await build_inventory_reservations(db, destination)
                assert len(records) == 1  # Transaction unit does not require a closed store day.
                tx.store_id = "12345678901"
                day.store_id = "12345678901"
                await db.commit()
                with pytest.raises(HTTPException) as invalid_location:
                    await build_inventory_reservations(db, destination)
                assert invalid_location.value.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_orin_renderer_emits_documented_fixed_width_record_sequence():
    record = {
        "store_id": "0000000123",
        "business_date": DAY,
        "transaction_id": "tx-1",
        "transaction_number": "100",
        "event_timestamp": EVENT.isoformat(),
        "transaction_type": "SALE",
        "item_type": "ITM",
        "item": "SKU-1",
        "item_status": "LIN",
        "department": "0042",
        "class": None,
        "subclass": None,
        "pack_indicator": "",
        "quantity_sign": "P",
        "quantity": "1.2500",
        "selling_uom": "EA",
        "catchweight": "",
        "customer_order_number": "ORDER-1",
        "backpost": False,
    }
    payload = render(
        ExportDestination(id="d", name="RMS", kind="file", format="flat", config={}),
        "inventory_reservations",
        [record],
        None,
        "batch-key",
    ).decode()
    rows = payload.splitlines()
    assert [row[:5] for row in rows] == ["FHEAD", "THEAD", "TDETL", "TTAIL", "FTAIL"]
    assert rows[0][15:19] == "ORIN"
    assert rows[0][33:43] == "0000000123"
    assert rows[1][15:29] == "20261101093000"
    assert rows[2][15:18] == "ITM"
    assert rows[2][43:49] == "LIN   "
    assert rows[2][62:63] == "P"
    assert rows[2][63:75] == "000000012500"
    assert rows[2][75:79] == "EA  "
    assert rows[2][80:128] == "ORDER-1" + " " * 41
    assert rows[3][15:21] == "000001"


def test_export_run_delivers_each_store_day_as_an_idempotent_orin_file(tmp_path, monkeypatch):
    async def run():
        from apps.exports import routes

        monkeypatch.setattr(routes, "EXPORT_DIR", Path(tmp_path))
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="inventory", name="RMS Inventory", kind="file", format="flat", config={}
                )
                rows = [destination]
                for suffix, store in (("1", "0000000001"), ("2", "0000000002")):
                    tx_id = f"tx-{suffix}"
                    day = f"2026-11-0{suffix}"
                    rows.extend(
                        [
                            StoreDay(
                                id=f"day-{suffix}",
                                store_id=store,
                                business_date=day,
                                status="Closed",
                            ),
                            transaction(tx_id, store, date=day),
                            line(f"line-{suffix}", tx_id, 1, "ORI"),
                        ]
                    )
                db.add_all(rows)
                await db.commit()
                body = RunIn(destination_id="inventory", dataset="inventory_reservations")
                body.dry_run = True
                preview = await run_export(body, db, {"user": "it@example.test", "role": "it"})
                assert preview["dry_run"] is True
                assert preview["count"] == 1
                assert preview["file_unit"] == {
                    "store_id": "0000000001",
                    "business_date": "2026-11-01",
                }
                assert "next eligible store/day" in preview["preview_note"]
                body.dry_run = False
                result = await run_export(body, db, {"user": "it@example.test", "role": "it"})
                assert result["status"] == "Sent"
                assert result["record_count"] == 2
                assert result["batch_count"] == 2
                files = sorted((tmp_path / "RMS_Inventory").glob("ORIN_*.dat"))
                assert len(files) == 2
                assert all(path.read_bytes().startswith(b"FHEAD") for path in files)
                exported = (await db.execute(select(ExportBatch))).scalars().all()
                items = (await db.execute(select(ExportItem))).scalars().all()
                assert len(exported) == len(items) == 2
                assert {row.status for row in exported} == {"Sent"}
                again = await run_export(body, db, {"user": "it@example.test", "role": "it"})
                assert again["count"] == 0
                assert len(list((tmp_path / "RMS_Inventory").glob("ORIN_*.dat"))) == 2

                body.dry_run = True
                preview = await run_export(body, db, {"user": "it@example.test", "role": "it"})
                assert preview["dry_run"] is True
                assert preview["count"] == 0
        finally:
            await engine.dispose()

    asyncio.run(run())
