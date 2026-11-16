"""Oracle SAGETREF partner/supplier/warehouse/inventory reference scenarios."""

import asyncio

import pytest
from fastapi import HTTPException
from models import Base, ExportDestination, FoundationReference, SalesAuditErrorDefinition, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports.delivery import render
from apps.exports.formats import (
    render_sagetref_reference,
    render_sagetref_store_banners,
    render_sagetref_store_days,
    render_sagetref_store_pos,
)
from apps.exports.sagetref import (
    REFERENCE_FILES,
    build_sagetref_reference,
    build_sagetref_store_banners,
    build_sagetref_store_days,
    build_sagetref_store_pos,
)


@pytest.mark.parametrize(
    ("dataset", "record", "expected"),
    [
        (
            "sagetref_promotions",
            {"promotion_id": "123", "component_id": "45"},
            b"00000001230000000045\n",
        ),
        (
            "sagetref_codes",
            {"code_type": "TEND", "code": "CASH", "code_sequence": "3"},
            b"TENDCASH  0003\n",
        ),
        (
            "sagetref_variable_upcs",
            {
                "format_id": "W",
                "format_description": "Weight",
                "prefix_length": "1",
                "begin_item_digit": "2",
                "begin_variable_digit": "4",
                "check_digit": "1",
                "default_prefix": "0",
                "prefix": "2",
            },
            b"WWeight" + b" " * 14 + b"102040102\n",
        ),
        ("sagetref_currencies", {"currency_code": "U"}, b"U\n"),
        (
            "sagetref_partners",
            {"partner_type": "VENDOR", "partner_id": "PARTNER01"},
            b"VENDORPARTNER01 \n",
        ),
        (
            "sagetref_suppliers",
            {"supplier_id": "123", "supplier_status": "A"},
            b"0000000123A\n",
        ),
        ("sagetref_warehouses", {"warehouse_id": "7"}, b"0000000007\n"),
        (
            "sagetref_inventory_statuses",
            {"inventory_status": "SELLABLE"},
            b"SELLABLE  \n",
        ),
    ],
)
def test_sagetref_reference_renderer_uses_oracle_widths(dataset, record, expected):
    assert render_sagetref_reference([record], dataset) == expected
    destination = ExportDestination(
        id="sales-audit",
        name="SalesAudit",
        kind="file",
        format="flat",
        config={"target_application": "SalesAudit"},
    )
    assert render(destination, dataset, [record], None, "batch") == expected


def test_sagetref_store_day_renderer_uses_oracle_contract_widths():
    record = {
        "store": "12",
        "business_date": "20261130",
        "store_day_sequence": "123456",
        "day": "334",
        "generated_transaction_number": "0",
        "pos_data_expected": "Y",
        "currency_decimal_places": "2",
        "currency_code": "USD",
        "country_id": "USA",
        "vat_include_indicator": "N",
    }
    expected = b"0000000012" + b"20261130" + b"123456".rjust(20, b"0") + b"3340     Y2USDUSAN\n"
    assert render_sagetref_store_days([record]) == expected
    destination = ExportDestination(
        id="sales-audit", name="SalesAudit", kind="file", format="flat", config={"target_application": "SalesAudit"}
    )
    assert render(destination, "sagetref_store_days", [record], None, "batch") == expected


def test_sagetref_store_day_builder_requires_explicit_store_and_day_mappings():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        StoreDay(
                            id="day1", store_id="S1", business_date="2026-11-30", status="Open"
                        ),
                        FoundationReference(
                            id="store",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"oracle_store_number": "12"},
                        ),
                    ]
                )
                await db.commit()
                with pytest.raises(HTTPException, match="oracle_store_day_sequence"):
                    await build_sagetref_store_days(db, destination)
                db.add(
                    FoundationReference(
                        id="day-map",
                        category="StoreDay",
                        code="S1|2026-11-30",
                        name="Store 1 2026-11-30",
                        active=True,
                        attributes={
                            "oracle_store_day_sequence": "123456",
                            "oracle_day": "334",
                            "oracle_generated_transaction_number": "0",
                            "oracle_pos_data_expected": "Y",
                            "oracle_currency_decimal_places": "2",
                            "oracle_currency_code": "USD",
                            "oracle_country_id": "USA",
                            "oracle_vat_include_indicator": "N",
                        },
                    )
                )
                await db.commit()
                rows, items, _, _ = await build_sagetref_store_days(db, destination)
                assert rows[0]["business_date"] == "20261130"
                assert rows[0]["store_day_sequence"] == "123456"
                assert items[0][2]["record_ref"] == "SAGETREF/StoreDay"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_store_pos_renderer_uses_oracle_contract_widths():
    record = {
        "store": "12",
        "pos_type": "POS01",
        "start_transaction_number": "1",
        "end_transaction_number": "999",
    }
    expected = b"0000000012POS01 00000000010000000999\n"
    assert render_sagetref_store_pos([record]) == expected
    destination = ExportDestination(
        id="sales-audit", name="SalesAudit", kind="file", format="flat", config={"target_application": "SalesAudit"}
    )
    assert render(destination, "sagetref_store_pos", [record], None, "batch") == expected


def test_sagetref_store_pos_builder_requires_explicit_store_pos_mapping():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        FoundationReference(
                            id="store",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"oracle_store_number": "12"},
                        ),
                        FoundationReference(
                            id="mapping",
                            category="StorePOS",
                            code="S1|RetailPOS",
                            name="POS mapping",
                            active=True,
                            attributes={
                                "oracle_pos_type": "POS01",
                                "oracle_start_transaction_number": "1",
                                "oracle_end_transaction_number": "999",
                            },
                        ),
                    ]
                )
                await db.commit()
                rows, items, _, _ = await build_sagetref_store_pos(db, destination)
                assert rows == [
                    {
                        "store": "12",
                        "pos_type": "POS01",
                        "start_transaction_number": "1",
                        "end_transaction_number": "999",
                    }
                ]
                assert items[0][2]["record_ref"] == "SAGETREF/StorePOS"
                mapping = await db.get(FoundationReference, "mapping")
                mapping.attributes = {
                    "oracle_pos_type": "TOO-LONG",
                    "oracle_start_transaction_number": "1",
                    "oracle_end_transaction_number": "999",
                }
                await db.commit()
                with pytest.raises(HTTPException, match="at most 6"):
                    await build_sagetref_store_pos(db, destination)
                mapping.attributes = {"oracle_pos_type": "POS01"}
                await db.commit()
                with pytest.raises(HTTPException, match="start and end"):
                    await build_sagetref_store_pos(db, destination)
                mapping.attributes = {
                    "oracle_pos_type": "POS01",
                    "oracle_start_transaction_number": "1000",
                    "oracle_end_transaction_number": "999",
                }
                await db.commit()
                with pytest.raises(HTTPException, match="exceeds its end"):
                    await build_sagetref_store_pos(db, destination)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_store_banner_renderer_uses_oracle_contract_widths():
    record = {"store": "12", "banner_id": "7"}
    expected = b"00000000120007\n"
    assert render_sagetref_store_banners([record]) == expected
    destination = ExportDestination(
        id="sales-audit", name="SalesAudit", kind="file", format="flat", config={"target_application": "SalesAudit"}
    )
    assert render(destination, "sagetref_store_banners", [record], None, "batch") == expected


def test_sagetref_store_banner_builder_requires_explicit_numeric_mapping():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        FoundationReference(
                            id="store",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"oracle_store_number": "12"},
                        ),
                        FoundationReference(
                            id="mapping",
                            category="StoreBanner",
                            code="S1",
                            name="Banner",
                            active=True,
                            attributes={"oracle_banner_id": "7"},
                        ),
                    ]
                )
                await db.commit()
                rows, items, _, _ = await build_sagetref_store_banners(db, destination)
                assert rows == [{"store": "12", "banner_id": "7"}]
                assert items[0][2]["record_ref"] == "SAGETREF/StoreBanner"
                mapping = await db.get(FoundationReference, "mapping")
                mapping.attributes = {"oracle_banner_id": "BANNER"}
                await db.commit()
                with pytest.raises(HTTPException, match="up to 4 digits"):
                    await build_sagetref_store_banners(db, destination)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_reference_builder_requires_explicit_valid_mapping_and_tracks_snapshot():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        FoundationReference(
                            id="supplier",
                            category="Supplier",
                            code="Acme",
                            name="Acme",
                            active=True,
                            attributes={
                                "oracle_supplier_id": "42",
                                "oracle_supplier_status": "A",
                            },
                        ),
                        FoundationReference(
                            id="inactive",
                            category="Supplier",
                            code="Old",
                            name="Old supplier",
                            active=False,
                            attributes={},
                        ),
                    ]
                )
                await db.commit()
                records, items, _, _ = await build_sagetref_reference(
                    db, destination, "sagetref_suppliers"
                )
                assert records == [{"supplier_id": "42", "supplier_status": "A"}]
                assert items[0][2]["record_ref"] == "SAGETREF/supplier"

                supplier = await db.get(FoundationReference, "supplier")
                supplier.attributes = {"oracle_supplier_id": "1A", "oracle_supplier_status": "A"}
                await db.commit()
                with pytest.raises(HTTPException, match="digits only"):
                    await build_sagetref_reference(db, destination, "sagetref_suppliers")

                supplier.attributes = {"oracle_supplier_id": "43"}
                await db.commit()
                with pytest.raises(HTTPException, match="oracle_supplier_status"):
                    await build_sagetref_reference(db, destination, "sagetref_suppliers")

                supplier.attributes = {
                    "oracle_supplier_id": "43",
                    "oracle_supplier_status": "A",
                }
                await db.commit()
                revised, revised_items, _, _ = await build_sagetref_reference(
                    db, destination, "sagetref_suppliers"
                )
                assert revised == [{"supplier_id": "43", "supplier_status": "A"}]
                assert revised_items[0][1] != items[0][1]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_codes_allow_many_codes_per_type_and_reject_duplicate_pair():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        FoundationReference(
                            id="cash",
                            category="SalesAuditCode",
                            code="TenderCash",
                            name="Cash tender code",
                            active=True,
                            attributes={
                                "oracle_code_type": "TEND",
                                "oracle_code_id": "CASH",
                                "oracle_code_sequence": "1",
                            },
                        ),
                        FoundationReference(
                            id="visa",
                            category="SalesAuditCode",
                            code="TenderVisa",
                            name="Visa tender code",
                            active=True,
                            attributes={
                                "oracle_code_type": "TEND",
                                "oracle_code_id": "VISA",
                                "oracle_code_sequence": "2",
                            },
                        ),
                    ]
                )
                await db.commit()
                rows, _, _, _ = await build_sagetref_reference(db, destination, "sagetref_codes")
                assert rows == [
                    {"code_type": "TEND", "code": "CASH", "code_sequence": "1"},
                    {"code_type": "TEND", "code": "VISA", "code_sequence": "2"},
                ]
                db.add(
                    FoundationReference(
                        id="cash-again",
                        category="SalesAuditCode",
                        code="TenderCashDuplicate",
                        name="Duplicate cash tender code",
                        active=True,
                        attributes={
                            "oracle_code_type": "TEND",
                            "oracle_code_id": "CASH",
                            "oracle_code_sequence": "3",
                        },
                    )
                )
                await db.commit()
                with pytest.raises(HTTPException, match="Duplicate"):
                    await build_sagetref_reference(db, destination, "sagetref_codes")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_error_export_requires_full_mapping_and_emits_each_system_pair():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                error_one = SalesAuditErrorDefinition(
                    code="POS_AMOUNT",
                    description="POS amount is invalid",
                    short_description="Invalid amount",
                    recommended_solution="Review source amount",
                    active=True,
                )
                error_two = SalesAuditErrorDefinition(
                    code="TENDER_UNKNOWN",
                    description="Tender code is unknown",
                    short_description="Unknown tender",
                    recommended_solution="Map the tender",
                    active=True,
                )
                db.add_all(
                    [
                        destination,
                        error_one,
                        error_two,
                        FoundationReference(
                            id="pos-system",
                            category="SalesAuditErrorSystem",
                            code="pos-amount-pos",
                            name="POS amount error in POS",
                            active=True,
                            attributes={
                                "oracle_error_code": "POS_AMOUNT",
                                "oracle_system_code": "POS",
                            },
                        ),
                        FoundationReference(
                            id="pos-system-rms",
                            category="SalesAuditErrorSystem",
                            code="pos-amount-rms",
                            name="POS amount error in RMS",
                            active=True,
                            attributes={
                                "oracle_error_code": "POS_AMOUNT",
                                "oracle_system_code": "RMS",
                            },
                        ),
                    ]
                )
                await db.commit()
                with pytest.raises(HTTPException, match="TENDER_UNKNOWN"):
                    await build_sagetref_reference(db, destination, "sagetref_errors")

                db.add(
                    FoundationReference(
                        id="unknown-tender-pos",
                        category="SalesAuditErrorSystem",
                        code="unknown-tender-pos",
                        name="Unknown tender error in POS",
                        active=True,
                        attributes={
                            "oracle_error_code": "TENDER_UNKNOWN",
                            "oracle_system_code": "POS",
                        },
                    )
                )
                await db.commit()
                records, items, _, _ = await build_sagetref_reference(
                    db, destination, "sagetref_errors"
                )
                assert records == [
                    {
                        "error_code": "POS_AMOUNT",
                        "system_code": "POS",
                        "error_description": "POS amount is invalid",
                        "recommended_solution": "Review source amount",
                    },
                    {
                        "error_code": "POS_AMOUNT",
                        "system_code": "RMS",
                        "error_description": "POS amount is invalid",
                        "recommended_solution": "Review source amount",
                    },
                    {
                        "error_code": "TENDER_UNKNOWN",
                        "system_code": "POS",
                        "error_description": "Tender code is unknown",
                        "recommended_solution": "Map the tender",
                    },
                ]
                payload = render(destination, "sagetref_errors", records, None, "batch")
                assert payload.splitlines()[0] == (
                    b"POS_AMOUNT".ljust(25)
                    + b"POS".ljust(6)
                    + b"POS amount is invalid".ljust(255)
                    + b"Review source amount".ljust(255)
                )
                assert items[0][2]["record_ref"] == "SAGETREF/ErrorCodes"
                error_one.description = "Invalid café"
                with pytest.raises(HTTPException, match="non-printable"):
                    await build_sagetref_reference(db, destination, "sagetref_errors")
                error_one.description = "x" * 256
                with pytest.raises(HTTPException, match="field width"):
                    await build_sagetref_reference(db, destination, "sagetref_errors")
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("category", "dataset", "attributes", "message"),
    [
        ("Partner", "sagetref_partners", {"oracle_partner_type": "VENDOR"}, "oracle_partner_id"),
        (
            "Warehouse",
            "sagetref_warehouses",
            {"oracle_warehouse_id": "12345678901"},
            "at most 10",
        ),
        (
            "InventoryStatus",
            "sagetref_inventory_statuses",
            {"oracle_inventory_status": "SELLABLE"},
            "Duplicate",
        ),
        (
            "Supplier",
            "sagetref_suppliers",
            {"oracle_supplier_id": "43", "oracle_supplier_status": "A"},
            "Duplicate",
        ),
        (
            "SalesAuditCode",
            "sagetref_codes",
            {
                "oracle_code_type": "TYPE",
                "oracle_code_id": "CODE",
                "oracle_code_sequence": "10000",
            },
            "at most 4",
        ),
        (
            "SalesAuditVariableUPC",
            "sagetref_variable_upcs",
            {
                "oracle_format_id": "W",
                "oracle_format_description": "Weight",
                "oracle_prefix_length": "1",
                "oracle_begin_item_digit": "XX",
                "oracle_begin_variable_digit": "4",
                "oracle_check_digit": "1",
                "oracle_default_prefix": "0",
                "oracle_prefix": "2",
            },
            "digits only",
        ),
        (
            "SalesAuditPromotion",
            "sagetref_promotions",
            {"oracle_promotion_id": "123", "oracle_component_id": "X"},
            "digits only",
        ),
    ],
)
def test_sagetref_reference_builder_rejects_missing_invalid_or_duplicate_mappings(
    category, dataset, attributes, message
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add(destination)
                db.add(
                    FoundationReference(
                        id="one",
                        category=category,
                        code="One",
                        name="One",
                        active=True,
                        attributes=attributes,
                    )
                )
                if message == "Duplicate":
                    duplicate_attributes = (
                        {**attributes, "oracle_supplier_status": "I"}
                        if category == "Supplier"
                        else attributes
                    )
                    db.add(
                        FoundationReference(
                            id="two",
                            category=category,
                            code="Two",
                            name="Two",
                            active=True,
                            attributes=duplicate_attributes,
                        )
                    )
                await db.commit()
                with pytest.raises(HTTPException, match=message):
                    await build_sagetref_reference(db, destination, dataset)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_reference_file_field_widths_match_the_documented_contracts():
    expected = {
        "sagetref_promotions": [("promotion_id", 10), ("component_id", 10)],
        "sagetref_variable_upcs": [
            ("format_id", 1),
            ("format_description", 20),
            ("prefix_length", 1),
            ("begin_item_digit", 2),
            ("begin_variable_digit", 2),
            ("check_digit", 2),
            ("default_prefix", 1),
            ("prefix", 1),
        ],
        "sagetref_errors": [
            ("error_code", 25),
            ("system_code", 6),
            ("error_description", 255),
            ("recommended_solution", 255),
        ],
        "sagetref_codes": [("code_type", 4), ("code", 6), ("code_sequence", 4)],
        "sagetref_currencies": [("currency_code", 1)],
        "sagetref_partners": [("partner_type", 6), ("partner_id", 10)],
        "sagetref_suppliers": [("supplier_id", 10), ("supplier_status", 1)],
        "sagetref_warehouses": [("warehouse_id", 10)],
        "sagetref_inventory_statuses": [("inventory_status", 10)],
    }
    assert {
        dataset: [(field, width) for field, _attribute, width, _numeric in spec[2]]
        for dataset, spec in REFERENCE_FILES.items()
    } == expected
