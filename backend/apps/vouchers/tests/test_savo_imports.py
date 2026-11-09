"""SAVO import idempotence, lifecycle, mapping, and conflict handling."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    Base,
    CanonicalTransaction,
    FoundationReference,
    StoreDay,
    Voucher,
    VoucherIdentity,
    VoucherSavoImport,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.vouchers.savo import parse_savo
from apps.vouchers.savo_imports import apply_savo_import, render_savo_rejects

from .test_savo_format import file


def test_savo_import_applies_issue_and_redemption_and_blocks_replay():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(id="store", category="Store", code="1", name="One", active=True, attributes={"currency": "USD"}),
                        FoundationReference(id="tender", category="Tender", code="42", name="Gift Voucher", active=True, attributes={"tender_group": "Voucher"}),
                        StoreDay(id="day-issue", store_id="1", business_date="2026-10-01", status="Open"),
                        StoreDay(id="day-redemption", store_id="1", business_date="2026-10-02", status="Open"),
                        CanonicalTransaction(
                        id="txn-1",
                        business_date="2026-10-01",
                        transaction_date=datetime(2026, 10, 1, tzinfo=UTC),
                        event_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        processing_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="test",
                        signed_amount=Decimal("25.00"),
                        store_id="1",
                        register_id="R1",
                        channel_id="Store",
                        transaction_number="10",
                        ),
                    ]
                )
                await db.commit()
                issued = await apply_savo_import(
                    db,
                    file({
                        "issued_register": ("R1", 5),
                        "issued_transaction": ("00000000000000000010", 20),
                    }),
                    "it@example.test",
                )
                assert issued["status"] == "Applied"
                voucher = await db.scalar(select(Voucher).where(Voucher.voucher_number == "GIFT-100"))
                identity = await db.get(VoucherIdentity, "GIFT-100")
                assert voucher.amount == Decimal("25.0000")
                assert voucher.savo_sequence == "1"
                assert voucher.issued_transaction_id == "txn-1"
                assert identity.amount == Decimal("25.0000")
                with pytest.raises(HTTPException) as replay:
                    await apply_savo_import(
                        db,
                        file({
                            "issued_register": ("R1", 5),
                            "issued_transaction": ("00000000000000000010", 20),
                        }),
                        "it@example.test",
                    )
                assert replay.value.status_code == 409

                redeemed_file = file({
                    "status": ("R", 1),
                    "redeemed_on": ("20261002", 8),
                    "redeemed_store": ("0000000001", 10),
                    "redeemed_amount": ("00000000000000012500", 20),
                })
                redeemed = await apply_savo_import(db, redeemed_file, "it@example.test")
                assert redeemed["applied_count"] == 1
                await db.refresh(voucher)
                await db.refresh(identity)
                assert voucher.status == "Redeemed"
                assert voucher.redeemed_amount == Decimal("1.2500")
                assert identity.retired_at is None
                assert identity.final_status is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_savo_unconfigured_currency_is_rejected_and_reject_file_is_framed():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all([
                    FoundationReference(id="store", category="Store", code="1", name="One", active=True, attributes={}),
                    FoundationReference(id="tender", category="Tender", code="42", name="Gift", active=True, attributes={"tender_group": "Voucher"}),
                    StoreDay(id="day-issue", store_id="1", business_date="2026-10-01", status="Open"),
                ])
                await db.commit()
                result = await apply_savo_import(db, file({}), "it@example.test")
                assert result["status"] == "Rejected"
                assert "currency" in result["rejects"][0]["reason"]
                assert await db.scalar(select(Voucher)) is None
                stored = await db.get(VoucherSavoImport, result["import_id"])
                output = render_savo_rejects(
                    stored.header_timestamp, stored.business_date, stored.rejects
                )
                lines = output.splitlines()
                assert lines[0].startswith(b"FHEAD0000000001SAVO")
                assert len(lines[1]) == 3124
                assert lines[-1].endswith(b"0000000001")
                assert len(parse_savo(output).rejects) == 0
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_savo_rejects_ambiguous_transaction_and_returns_working_reject_url():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                transactions = [
                    CanonicalTransaction(
                        id=identifier,
                        business_date="2026-10-01",
                        transaction_date=datetime(2026, 10, 1, tzinfo=UTC),
                        event_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        processing_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="test",
                        signed_amount=Decimal("25.00"),
                        store_id="1",
                        channel_id="Store",
                        transaction_number="10",
                    )
                    for identifier in ("txn-1", "txn-2")
                ]
                db.add_all(
                    [
                        FoundationReference(id="store", category="Store", code="1", name="One", active=True, attributes={"currency": "USD"}),
                        FoundationReference(id="tender", category="Tender", code="42", name="Gift Voucher", active=True, attributes={"tender_group": "Voucher"}),
                        StoreDay(id="day-issue", store_id="1", business_date="2026-10-01", status="Open"),
                        *transactions,
                    ]
                )
                await db.commit()
                result = await apply_savo_import(
                    db,
                    file({"issued_transaction": ("00000000000000000010", 20)}),
                    "it@example.test",
                )
                assert result["status"] == "Rejected"
                assert "more than one" in result["rejects"][0]["reason"]
                assert result["reject_download_url"] == (
                    f"/api/voucher-imports/savo/{result['import_id']}/rejects"
                )
                assert await db.scalar(select(Voucher)) is None
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("store_day_status", [None, "Closed"])
def test_savo_rejects_missing_or_closed_store_day(store_day_status):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all([
                    FoundationReference(id="store", category="Store", code="1", name="One", active=True, attributes={"currency": "USD"}),
                    FoundationReference(id="tender", category="Tender", code="42", name="Gift Voucher", active=True, attributes={"tender_group": "Voucher"}),
                ])
                if store_day_status is not None:
                    db.add(StoreDay(id="day", store_id="1", business_date="2026-10-01", status=store_day_status))
                await db.commit()
                result = await apply_savo_import(db, file({}), "it@example.test")
                assert result["status"] == "Rejected"
                assert "Store Day" in result["rejects"][0]["reason"]
                assert await db.scalar(select(Voucher)) is None
        finally:
            await engine.dispose()

    asyncio.run(run())
