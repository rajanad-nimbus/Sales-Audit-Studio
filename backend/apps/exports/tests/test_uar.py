"""Oracle IntCon000046 UAR selection and CSV contract scenarios."""

import asyncio
import csv
import io
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    AuditTotal,
    AuditTotalDefinition,
    Base,
    ExportBatch,
    ExportDestination,
    FoundationReference,
    StoreDay,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.delivery import render, write_file_delivery
from apps.exports.routes import validate_export_request
from apps.exports.schemas import RunIn
from apps.exports.uar import build_uar_totals


def test_uar_writer_emits_quoted_seventeen_column_rows_with_sign_and_cents():
    output = render(
        ExportDestination(
            id="uar",
            name="UAR credit cards",
            kind="file",
            format="csv",
            config={"target_application": "UAR", "uar_usage_type": "Credit Card"},
        ),
        "uar_totals",
        [
            {
                "store_id": "1000",
                "business_date": "2026-10-01",
                "amount": "-19.995",
                "total_code": "1",
                "reference_1": 'quote,"value',
                "total_sequence": 2,
                "reference_2": "REF2",
                "reference_3": "REF3",
                "state": "MN",
                "account": "CREDIT_CARD",
            }
        ],
        None,
        "batch-key",
    )
    rows = list(csv.reader(io.StringIO(output.decode())))
    assert len(rows) == 1 and len(rows[0]) == 17
    assert rows[0] == [
        "1",
        "1000",
        "2000",
        "20261001",
        "1",
        'quote,"value',
        "2",
        "REF2",
        "REF3",
        "",
        "",
        "",
        "",
        "",
        "",
        "MN",
        "CREDIT_CARD",
    ]
    assert output.startswith(b'"1","1000","2000"')


def test_uar_export_request_rejects_generic_destinations_and_accepts_configured_uar():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        ExportDestination(
                            id="generic", name="Generic", kind="file", format="csv", config={}
                        ),
                        ExportDestination(
                            id="uar",
                            name="UAR CC",
                            kind="file",
                            format="csv",
                            config={
                                "target_application": "UAR",
                                "uar_usage_type": "Credit Card",
                            },
                        ),
                    ]
                )
                await db.commit()
                with pytest.raises(HTTPException) as invalid:
                    await validate_export_request(
                        RunIn(destination_id="generic", dataset="uar_totals"), db
                    )
                assert invalid.value.status_code == 422
                destination = await validate_export_request(
                    RunIn(destination_id="uar", dataset="uar_totals"), db
                )
                assert destination.id == "uar"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_uar_file_name_contains_configured_usage_type_and_system_date(tmp_path):
    destination = ExportDestination(
        id="uar",
        name="UAR Credit Card",
        kind="file",
        format="csv",
        config={"target_application": "UAR", "uar_usage_type": "Credit Card"},
    )
    batch = ExportBatch(
        id="12345678-batch",
        destination_id="uar",
        dataset="uar_totals",
        status="Pending",
        idempotency_key="uar-file-name-key",
        created_by="it",
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        payload_hash="abc123",
    )
    path = write_file_delivery(destination, batch, b'"row"\n', tmp_path)
    assert path.endswith("UAR_CREDIT_CARD_20261130_12345678.csv")


def test_uar_selection_uses_current_closed_totals_and_configured_destination_usage():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="uar",
                    name="UAR Credit Card",
                    kind="file",
                    format="csv",
                    config={"target_application": "UAR", "uar_usage_type": "Credit Card"},
                )
                day = StoreDay(
                    id="day",
                    store_id="1000",
                    business_date="2026-10-01",
                    status="Closed",
                    audit_version=2,
                )
                definition = AuditTotalDefinition(
                    id="credit-card-total",
                    name="CREDIT_CARD",
                    revision=1,
                    status="Active",
                    active=True,
                    usages=[
                        {
                            "destination_id": "uar",
                            "uar_usage_type": "Credit Card",
                            "uar_reference_1": "CLEARING-1",
                            "uar_reference_2": "BATCH-9",
                            "uar_reference_3": "",
                        }
                    ],
                )
                lottery_definition = AuditTotalDefinition(
                    id="lottery-total",
                    name="LOTTERY",
                    revision=1,
                    status="Active",
                    active=True,
                    usages=[
                        {
                            "destination_id": "uar",
                            "uar_usage_type": "Lottery",
                        }
                    ],
                )
                unrestricted_definition = AuditTotalDefinition(
                    id="unrestricted-total",
                    name="OTHER",
                    revision=1,
                    status="Active",
                    active=True,
                    usages=[],
                )
                total = AuditTotal(
                    id="total-v2",
                    store_day_id="day",
                    audit_version=2,
                    total_name="CREDIT_CARD",
                    definition_id=definition.id,
                    calculated_amount=Decimal("125.25"),
                    currency="USD",
                )
                nonmatching_total = AuditTotal(
                    id="total-lottery",
                    store_day_id="day",
                    audit_version=2,
                    total_name="LOTTERY",
                    definition_id=lottery_definition.id,
                    calculated_amount=Decimal("10.00"),
                    currency="USD",
                )
                unrestricted_total = AuditTotal(
                    id="total-other",
                    store_day_id="day",
                    audit_version=2,
                    total_name="OTHER",
                    definition_id=unrestricted_definition.id,
                    calculated_amount=Decimal("20.00"),
                    currency="USD",
                )
                db.add_all(
                    [
                        destination,
                        day,
                        definition,
                        lottery_definition,
                        unrestricted_definition,
                        total,
                        nonmatching_total,
                        unrestricted_total,
                        FoundationReference(
                            id="store-ref",
                            category="Store",
                            code="1000",
                            name="Store 1000",
                            attributes={"province_code": "MN"},
                        ),
                    ]
                )
                await db.commit()

                records, items, start, end = await build_uar_totals(db, destination)
                assert start is None and end is None
                assert len(records) == 1 and len(items) == 1
                assert records[0] == {
                    "store_id": "1000",
                    "business_date": "2026-10-01",
                    "audit_version": 2,
                    "amount": "125.25",
                    "total_code": "2",
                    "reference_1": "CLEARING-1",
                    "total_sequence": 1,
                    "reference_2": "BATCH-9",
                    "reference_3": "",
                    "state": "MN",
                    "account": "CREDIT_CARD",
                    "currency": "USD",
                    "backpost": False,
                }
                assert items[0][0:2] == ("total-v2", "v2")
        finally:
            await engine.dispose()

    asyncio.run(run())
