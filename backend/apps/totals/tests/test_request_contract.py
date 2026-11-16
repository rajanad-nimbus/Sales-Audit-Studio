import pytest
from models import AuditTotalDefinition, Base, ExportDestination
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.totals.routes import (
    TotalDefinitionPackageBody,
    export_definition_package,
    prepare_total_definition_package,
)
from apps.totals.schemas import TotalDefinitionBody


def test_total_name_is_trimmed_before_persistence():
    assert TotalDefinitionBody(name="  POS Net  ").name == "POS Net"
    assert TotalDefinitionBody(name="Net", source_system=" pos ").source_system == "POS"


def test_legacy_ledger_account_keys_do_not_enter_total_configuration():
    body = TotalDefinitionBody(
        name="Net Sales",
        usages=[
            {
                "destination_id": "finance",
                "gl_debit_account": " 4000 ",
                "gl_credit_account": " 1000 ",
            }
        ],
    )
    assert body.model_dump(mode="json", exclude_none=True)["usages"] == [
        {"destination_id": "finance"}
    ]


def test_total_uar_references_are_trimmed_and_remain_optional():
    body = TotalDefinitionBody(
        name="Credit Card Total",
        usages=[
            {
                "destination_id": "uar",
                "uar_usage_type": "Credit Card",
                "uar_reference_1": "  SETTLEMENT  ",
                "uar_reference_2": "  ",
                "uar_reference_3": "TRACE",
            }
        ],
    )
    assert (
        body.usages[0].uar_reference_1,
        body.usages[0].uar_reference_2,
        body.usages[0].uar_reference_3,
        body.usages[0].uar_usage_type,
    ) == ("SETTLEMENT", None, "TRACE", "Credit Card")


def test_total_uar_usage_must_match_destination_configuration():
    async def run():
        from fastapi import HTTPException
        from models import Base, ExportDestination
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from apps.totals.routes import validate_total_usages

        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ExportDestination(
                        id="uar",
                        name="UAR Credit Card",
                        kind="file",
                        format="csv",
                        config={
                            "target_application": "UAR",
                            "uar_usage_type": "Credit Card",
                        },
                    )
                )
                await db.commit()
                mismatch = TotalDefinitionBody(
                    name="Money Order Total",
                    usages=[
                        {"destination_id": "uar", "uar_usage_type": "Lottery"}
                    ],
                )
                with pytest.raises(HTTPException) as invalid:
                    await validate_total_usages(mismatch, db)
                assert invalid.value.status_code == 422
                matching = TotalDefinitionBody(
                    name="Credit Card Total",
                    usages=[
                        {"destination_id": "uar", "uar_usage_type": "Credit Card"}
                    ],
                )
                await validate_total_usages(matching, db)
        finally:
            await engine.dispose()

    import asyncio

    asyncio.run(run())


@pytest.mark.parametrize(
    "payload",
    [
        {"name": " "},
        {"name": "x" * 101},
        {"name": "Total", "category": "x" * 51},
        {"name": "Total", "source_system": "x" * 51},
        {"name": "Total", "source_system": "P"},
        {"name": "Total", "description": "x" * 5001},
        {"name": "Total", "transaction_types": ["Sale"] * 101},
        {"name": "Total", "realms": [{}] * 101},
        {"name": "Total", "combined_operator": "++"},
        {"name": "Total", "display_group": 2**31},
        {"name": "Total", "display_group": -1},
    ],
)
def test_total_definition_rejects_fields_outside_storage_contract(payload):
    with pytest.raises(ValidationError):
        TotalDefinitionBody(**payload)


def test_total_definition_rejects_oversized_nested_metadata():
    # Each restriction is individually valid, but UTF-8 encoding takes four bytes per character.
    restriction = {"realm": "Line", "field": "item_code", "operator": "eq", "value": "😀" * 2000}
    with pytest.raises(ValidationError, match="256 KiB"):
        TotalDefinitionBody(name="Total", realms=["Transaction", "Line"], restrictions=[restriction] * 40)


def test_configuration_package_round_trip_keeps_generic_and_uar_usages_only():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", connect_args={"check_same_thread": False})
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        ExportDestination(
                            id="finance", name="Finance totals", kind="file", format="json", config={}
                        ),
                        ExportDestination(
                            id="uar",
                            name="UAR Credit Card",
                            kind="file",
                            format="csv",
                            config={"target_application": "UAR", "uar_usage_type": "Credit Card"},
                        ),
                        AuditTotalDefinition(
                            id="sales",
                            name="Net Sales",
                            revision=1,
                            status="Active",
                            active=True,
                            usages=[
                                {
                                    "destination_id": "finance",
                                    "gl_debit_account": "4000",
                                    "gl_credit_account": "1000",
                                },
                                {
                                    "destination_id": "uar",
                                    "uar_usage_type": "Credit Card",
                                    "uar_reference_1": "REF-1",
                                }
                            ],
                        ),
                    ]
                )
                await db.commit()
                exported = await export_definition_package(db, {"role": "finance"})
                package = TotalDefinitionPackageBody.model_validate(exported)
                imported, errors, _token, _skipped = await prepare_total_definition_package(
                    db, package
                )
                assert errors == []
                finance_usage, uar_usage = imported[0]["body"].usages
                assert finance_usage.model_dump(mode="json", exclude_none=True) == {
                    "destination_id": "finance"
                }
                assert uar_usage.uar_reference_1 == "REF-1"
                assert uar_usage.uar_usage_type == "Credit Card"
        finally:
            await engine.dispose()

    import asyncio

    asyncio.run(run())
