"""The sales audit Manage Data catalog is explicit about Sales Audit Studio CSV boundaries."""

import asyncio

from apps.controls.foundation.models import FoundationImportRun
from apps.controls.foundation.routes import (
    MANAGE_DATA_TEMPLATES,
    FoundationImportBody,
    download_manage_data_template,
    list_manage_data_templates,
    parse_foundation_csv,
    preview_reference_import,
    validate_import_categories,
)
from fastapi import HTTPException
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_catalog_lists_all_guide_template_names_and_compatibility():
    catalog = asyncio.run(list_manage_data_templates(_={"role": "finance"}))

    assert [item["name"] for item in catalog["items"]] == [
        "Error Codes",
        "Reference Fields",
        "Currency Rounding Rules",
        "Store Data",
    ]
    assert catalog["items"][1]["supported"] is True
    assert sum(item["supported"] for item in catalog["items"]) == 1


def test_reference_field_template_download_is_a_valid_foundation_contract():
    response = asyncio.run(
        download_manage_data_template("Reference Fields", _={"role": "finance"})
    )
    assert response.media_type == "text/csv"
    rows, errors = parse_foundation_csv(
        "category,code,name,active,attr_level,attr_description\r\n"
        "ReferenceField,LOYALTY_ID,Loyalty number,true,Customer,Rewards identifier\r\n",
        {"ReferenceField"},
    )
    assert errors == []
    assert rows[0]["attributes"] == {
        "level": "Customer",
        "description": "Rewards identifier",
        "source": "ERP",
    }


def test_sagetref_mapping_categories_are_valid_and_import_their_oracle_attributes():
    examples = {
        "Partner": {"oracle_partner_type": "VENDOR", "oracle_partner_id": "1001"},
        "Supplier": {"oracle_supplier_id": "1001", "oracle_supplier_status": "A"},
        "Warehouse": {"oracle_warehouse_id": "1001"},
        "InventoryStatus": {"oracle_inventory_status": "SELLABLE"},
        "SalesAuditCode": {
            "oracle_code_type": "TEND",
            "oracle_code_id": "CASH",
            "oracle_code_sequence": "1",
        },
        "Currency": {"oracle_currency_code": "U"},
        "SalesAuditErrorSystem": {"oracle_error_code": "BAD_TENDER", "oracle_system_code": "POS"},
        "StoreDay": {
            "oracle_store_day_sequence": "123",
            "oracle_day": "334",
            "oracle_generated_transaction_number": "0",
            "oracle_pos_data_expected": "Y",
            "oracle_currency_decimal_places": "2",
            "oracle_currency_code": "USD",
            "oracle_country_id": "USA",
            "oracle_vat_include_indicator": "N",
        },
        "StorePOS": {
            "oracle_pos_type": "POS01",
            "oracle_start_transaction_number": "1",
            "oracle_end_transaction_number": "999999",
        },
        "StoreBanner": {"oracle_banner_id": "1001"},
        "SalesAuditVariableUPC": {
            "oracle_format_id": "W",
            "oracle_format_description": "Weight",
            "oracle_prefix_length": "1",
            "oracle_begin_item_digit": "2",
            "oracle_begin_variable_digit": "4",
            "oracle_check_digit": "1",
            "oracle_default_prefix": "0",
            "oracle_prefix": "2",
        },
        "SalesAuditPromotion": {"oracle_promotion_id": "123", "oracle_component_id": "456"},
    }
    for category, attributes in examples.items():
        assert validate_import_categories([category]) == {category}
        headers = ["category", "code", "name", "active", *[f"attr_{key}" for key in attributes]]
        values = [category, "source-key", "Example", "true", *attributes.values()]
        csv_text = ",".join(headers) + "\n" + ",".join(values) + "\n"
        rows, errors = parse_foundation_csv(csv_text, {category})
        assert errors == []
        assert rows[0]["attributes"] == {**attributes, "source": "ERP"}


def test_unsupported_template_starters_are_not_silently_mapped_to_import_contracts():
    for name, definition in MANAGE_DATA_TEMPLATES.items():
        response = asyncio.run(download_manage_data_template(name, _={"role": "it"}))
        assert response.headers["content-disposition"].endswith(
            f'filename="{definition["filename"]}"'
        )
        if name != "Reference Fields":
            assert definition["supported"] is False


def test_unknown_template_download_returns_not_found():
    try:
        asyncio.run(download_manage_data_template("Not a template", _={"role": "finance"}))
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Unknown templates must not produce a guessed CSV contract")


def test_reference_field_catalog_preview_persists_named_template_process():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                body = FoundationImportBody(
                    csv_text=(
                        "category,code,name,active,attr_level,attr_description\r\n"
                        "ReferenceField,LOYALTY_ID,Loyalty number,true,Customer,Rewards identifier\r\n"
                    ),
                    categories=["ReferenceField"],
                    file_name="reference-fields.csv",
                    process_name="Quarterly reference fields",
                    template_name="Reference Fields",
                )
                result = await preview_reference_import(
                    body, db, {"user": "finance@example.com", "role": "finance"}
                )
                run = await db.get(FoundationImportRun, result["run_id"])
                assert result["valid"] is True
                assert result["rows"][0]["level"] == "Customer"
                assert run is not None
                assert run.process_name == "Quarterly reference fields"
                assert run.template_name == "Reference Fields"
                assert run.status == "Previewed"
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_legacy_template_upload_is_recorded_as_validation_failure():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                body = FoundationImportBody(
                    csv_text="currency,rounding_rule,decimal_places,active\nUSD,HALF_UP,2,true\n",
                    categories=["TaxCode"],
                    file_name="rounding.csv",
                    process_name="Legacy rounding upload",
                    template_name="Currency Rounding Rules",
                )
                result = await preview_reference_import(
                    body, db, {"user": "finance@example.com", "role": "finance"}
                )
                run = await db.get(FoundationImportRun, result["run_id"])
                assert result["valid"] is False
                assert "reference-only" in result["errors"][0]["message"]
                assert run is not None
                assert run.template_name == "Currency Rounding Rules"
                assert run.status == "Validation failed"
        finally:
            await engine.dispose()

    asyncio.run(go())
