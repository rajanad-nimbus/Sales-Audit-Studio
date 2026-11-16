"""ReIM only receives Finance-escheated vouchers with a saved payable routing decision."""

import asyncio
import hashlib
import json
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import Base, ExportBatch, ExportDestination, ExportItem, Voucher
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.selection import build


def test_reim_escheatment_exports_saved_routing_and_reserves_content_versions():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="reim",
                    name="ReIM",
                    kind="file",
                    format="json",
                    config={"target_application": "ReIM"},
                )
                retailer = Voucher(
                    id="v-retailer",
                    voucher_number="V-100",
                    issued_store_id="S1",
                    issued_on="2024-01-01",
                    amount=Decimal("25.50"),
                    currency="USD",
                    tender_type="Gift Card",
                    status="Escheated",
                    issued_by="finance",
                    escheated_on="2026-11-01",
                    escheated_by="finance",
                    escheat_sequence="501",
                    escheat_routing_snapshot={
                        "destination_type": "RetailerIncome",
                        "income_partner": "INCOME-001",
                        "income_partner_type": "S2",
                        "label": "Retailer income",
                    },
                )
                government = Voucher(
                    id="v-government",
                    voucher_number="V-200",
                    issued_store_id="S2",
                    issued_on="2024-01-02",
                    amount=Decimal("10.00"),
                    currency="CAD",
                    tender_type="Gift Card",
                    status="Escheated",
                    issued_by="finance",
                    escheated_on="2026-11-02",
                    escheated_by="finance",
                    escheat_sequence="502",
                    escheat_routing_snapshot={
                        "destination_type": "Government",
                        "country": "CA",
                        "state": "ON",
                        "location_of": "Recipient",
                        "label": "CA / ON",
                    },
                )
                db.add_all(
                    [
                        destination,
                        retailer,
                        government,
                        Voucher(
                            id="v-issued",
                            voucher_number="V-300",
                            issued_store_id="S1",
                            issued_on="2024-01-01",
                            amount=Decimal("12.00"),
                            currency="USD",
                            status="Issued",
                            issued_by="finance",
                        ),
                        Voucher(
                            id="v-manual",
                            voucher_number="V-400",
                            issued_store_id="S1",
                            issued_on="2024-01-01",
                            amount=Decimal("12.00"),
                            currency="USD",
                            status="Escheated",
                            issued_by="finance",
                            escheated_on="2026-11-03",
                            escheated_by="finance",
                            escheat_routing_snapshot={"destination_type": "Manual"},
                        ),
                        Voucher(
                            id="v-unmapped-income",
                            voucher_number="V-500",
                            issued_store_id="S1",
                            issued_on="2024-01-01",
                            amount=Decimal("12.00"),
                            currency="USD",
                            status="Escheated",
                            issued_by="finance",
                            escheated_on="2026-11-04",
                            escheated_by="finance",
                            escheat_routing_snapshot={
                                "destination_type": "RetailerIncome",
                                "income_partner": "INCOME-UNMAPPED",
                            },
                        ),
                        Voucher(
                            id="v-unmapped-government",
                            voucher_number="V-600",
                            issued_store_id="S1",
                            issued_on="2024-01-01",
                            amount=Decimal("12.00"),
                            currency="USD",
                            status="Escheated",
                            issued_by="finance",
                            escheated_on="2026-11-05",
                            escheated_by="finance",
                            escheat_routing_snapshot={
                                "destination_type": "Government",
                                "country": "US",
                            },
                        ),
                    ]
                )
                await db.commit()

                records, items, _, _ = await build(db, destination, "reim_escheatment_invoices")
                assert [row["voucher_number"] for row in records] == ["V-100", "V-200"]
                assert records[0]["recipient"]["income_partner_type"] == "S2"
                assert records[1]["recipient"]["country"] == "CA"
                assert records[0]["invoice_category"] == "Escheatment"
                assert [row["escheat_sequence"] for row in records] == ["501", "502"]
                assert all(item[2]["business_date"] for item in items)

                first_id, first_version, _metadata = items[0]
                digest_version = "v" + hashlib.sha256(
                    json.dumps(records[0], sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()[:39]
                assert first_version == digest_version

                batch = ExportBatch(
                    id="pending-batch",
                    destination_id="reim",
                    dataset="reim_escheatment_invoices",
                    idempotency_key="pending-escheatment",
                    created_by="finance",
                )
                db.add(batch)
                db.add(
                    ExportItem(
                        id="reserved-voucher",
                        batch_id=batch.id,
                        destination_id="reim",
                        dataset="reim_escheatment_invoices",
                        object_id=first_id,
                        object_version=first_version,
                        state="Pending",
                    )
                )
                await db.commit()
                repeated, _, _, _ = await build(db, destination, "reim_escheatment_invoices")
                assert [row["voucher_number"] for row in repeated] == ["V-200"]

                changed = await db.get(Voucher, first_id)
                changed.escheat_note = "Corrected government notice reference"
                await db.commit()
                corrected, corrected_items, _, _ = await build(
                    db, destination, "reim_escheatment_invoices"
                )
                assert corrected[0]["note"] == "Corrected government notice reference"
                assert corrected_items[0][1] != first_version
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_reim_escheatment_rejects_a_generic_destination():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="generic", name="Generic", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.commit()
                with pytest.raises(HTTPException, match="configured for ReIM"):
                    await build(db, destination, "reim_escheatment_invoices")
        finally:
            await engine.dispose()

    asyncio.run(run())
