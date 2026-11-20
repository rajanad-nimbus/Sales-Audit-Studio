"""A total defined at sales audit's system balancing level follows the configured option."""

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from integrations.ontology.audit_controls import TotalRule
from model_base import utcnow
from models import AuditTotal, AuditTotalDefinition, Base, Case, FoundationReference, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest.pos_formats.standard import StandardLog
from apps.ingest.register_events import ingest_register_events
from apps.ingest.service import ingest
from apps.store_days.closures import close_blocker
from apps.store_days.readiness import readiness
from apps.store_days.routes import retotal_store_day
from apps.system.models import SystemOption
from apps.system.options import BALANCING_LEVEL_KEY
from apps.totals.calculation import (
    aggregate_definition,
    calculate_store_day,
    effective_definitions,
    effective_level,
    validate_definition_transactions,
)
from apps.totals.client_totals import CLIENT_TOTALS


def test_system_level_resolves_for_calculation_and_cashier_validation():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                definition = AuditTotalDefinition(
                    id="balance-total",
                    name="Declared Cash",
                    level="Balancing",
                    status="Active",
                    active=True,
                    rollups=[],
                    location_traits=[],
                )
                db.add_all(
                    [
                        definition,
                        SystemOption(
                            key=BALANCING_LEVEL_KEY, value="Register", updated_at=utcnow()
                        ),
                    ]
                )
                await db.commit()

                effective = await effective_definitions(db, "2026-10-01", "S1")
                resolved = effective[0]
                assert resolved.level == "Balancing"
                assert effective_level(resolved) == "Register"
                rows = [
                    SimpleNamespace(id="t1", register_id="R1", cashier_id="C1"),
                    SimpleNamespace(id="t2", register_id="R2", cashier_id="C2"),
                ]
                assert aggregate_definition(
                    resolved,
                    rows,
                    {},
                    {"t1": 10, "t2": 20},
                ) == {"R1": 10, "R2": 20}

                option = await db.get(SystemOption, BALANCING_LEVEL_KEY)
                option.value = "Cashier"
                await db.commit()
                cashier_total = (await effective_definitions(db, "2026-10-01", "S1"))[0]
                assert effective_level(cashier_total) == "Cashier"
                with pytest.raises(ValueError, match="requires cashier IDs"):
                    validate_definition_transactions(
                        cashier_total,
                        [SimpleNamespace(cashier_id=None)],
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_configured_balance_total_uses_system_level_and_requires_dimension_ids():
    from decimal import Decimal

    definition = AuditTotalDefinition(
        id="ovrsht-b",
        name="Balance Total",
        level="Balancing",
        status="Active",
        active=True,
        rollups=[],
    )
    definition.effective_level = "Register"
    row = SimpleNamespace(id="txn", register_id="R1", cashier_id="C1", signed_amount=Decimal("6"))
    rows = [row]
    assert effective_level(definition) == "Register"
    assert aggregate_definition(definition, rows, {}, {"txn": Decimal("6")}) == {"R1": Decimal("6")}


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("Store", {("Store", None): Decimal("33")}),
        (
            "Register",
            {("Register", "R1"): Decimal("11"), ("Register", "R2"): Decimal("22")},
        ),
        (
            "Cashier",
            {("Cashier", "C1"): Decimal("11"), ("Cashier", "C2"): Decimal("22")},
        ),
    ],
)
def test_seeded_ovrsht_b_calculates_at_the_configured_system_balancing_level(level, expected):
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(id="day", store_id="S1", business_date="2026-10-01"),
                        SystemOption(key=BALANCING_LEVEL_KEY, value=level, updated_at=utcnow()),
                        *(AuditTotalDefinition(**total, revision=1) for total in CLIENT_TOTALS),
                    ]
                )
                records = []
                for index, (register, cashier, amount) in enumerate(
                    (("R1", "C1", "11"), ("R2", "C2", "22")), start=1
                ):
                    records.append(
                        {
                            "source_record_id": f"sale-{index}",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "register_id": register,
                            "cashier_id": cashier,
                            "amount": amount,
                            "tenders": [
                                {
                                    "tender_type": "Other",
                                    "client_tender_code": "VIRTGC",
                                    "amount": amount,
                                }
                            ],
                        }
                    )
                await ingest(db, "POS", "d", records)
                await db.commit()

                definitions = await effective_definitions(db, "2026-10-01", "S1")
                result = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                by_name = {definition.name: definition for definition in definitions}

                assert {
                    (effective_level(by_name["OVRSHT_B"]), dimension): amount
                    for dimension, amount in result.configured_totals[
                        by_name["OVRSHT_B"].id
                    ].items()
                } == expected

                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                persisted = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.total_name == "Configured: OVRSHT_B"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {
                    (row.level, row.dimension_key): row.calculated_amount for row in persisted
                } == expected
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("level", "dimension_one", "dimension_two"),
    [("Register", "R1", "R2"), ("Cashier", "C1", "C2")],
)
def test_pos_declared_totals_reconcile_at_system_level_without_blocking_day_close(
    install_controls, level, dimension_one, dimension_two
):
    from decimal import Decimal

    install_controls(
        total_rules=[
            TotalRule(
                id=f"{level.lower()}-declared-total-difference",
                name=f"{level} declared total difference",
                total_name="Configured: POS_TOTAL_DIFFERENCE",
                balance_level=level,
                comparison="ABS_GT",
                threshold=Decimal("0"),
                threshold_currency="USD",
                severity="High",
            )
        ]
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(id="day", store_id="S1", business_date="2026-10-01"),
                        FoundationReference(
                            id="store",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={},
                        ),
                        SystemOption(key=BALANCING_LEVEL_KEY, value=level, updated_at=utcnow()),
                        AuditTotalDefinition(
                            id="ovrsht-b",
                            name="OVRSHT_B",
                            revision=1,
                            status="Active",
                            active=True,
                            required_by_system=True,
                        ),
                        AuditTotalDefinition(
                            id="calculated-total",
                            name="CALCULATED_TOTAL",
                            revision=1,
                            status="Active",
                            active=True,
                            level="Balancing",
                            source_system="POS",
                            transaction_types=["Sale"],
                            calculation_basis="Raw",
                            aggregation="Sum",
                        ),
                        AuditTotalDefinition(
                            id="declared-total",
                            name="DECLARED_TOTAL",
                            revision=1,
                            status="Active",
                            active=True,
                            level="Balancing",
                            source_system="POS",
                            transaction_types=["Total"],
                            calculation_basis="Raw",
                            aggregation="Sum",
                            restrictions=[
                                {
                                    "realm": "Transaction",
                                    "field": "transaction_subtype",
                                    "operator": "eq",
                                    "value": "CASH",
                                }
                            ],
                        ),
                        AuditTotalDefinition(
                            id="difference-total",
                            name="POS_TOTAL_DIFFERENCE",
                            revision=1,
                            status="Active",
                            active=True,
                            level="Balancing",
                            calculation_basis="Combined",
                            aggregation="Sum",
                            combined_total_ids=["calculated-total", "declared-total"],
                            combined_total_operators=["-"],
                        ),
                    ]
                )
                for register, cashier, amount in (("R1", "C1", "10"), ("R2", "C2", "20")):
                    result = await ingest(
                        db,
                        "POS",
                        f"sale-{register}",
                        [
                            {
                                "source_record_id": f"sale-{register}",
                                "record_type": "Sale",
                                "event_time": "2026-10-01T10:00:00Z",
                                "store_id": "S1",
                                "register_id": register,
                                "cashier_id": cashier,
                                "amount": amount,
                            }
                        ],
                    )
                    assert result["canonical_created"] == 1

                declarations = []
                for register, cashier, amount in (("R1", "C1", "9"), ("R2", "C2", "20")):
                    declarations.append(
                        {
                            "source_record_id": f"total-{register}",
                            "store_id": "S1",
                            "business_date": "2026-10-01",
                            "register_id": register,
                            "transaction_number": "1",
                            "event_time": "2026-10-01T11:00:00Z",
                            "cashier_id": cashier,
                            "salesperson_id": "",
                            "type": "total",
                            "rtlog_type": "TOTAL",
                            "sub_type": "",
                            "original_transaction_number": None,
                            "original_register_id": None,
                            "reason_code": None,
                            "vendor": None,
                            "value": amount,
                            "lines": [],
                            "discounts": [],
                            "taxes": [],
                            "tenders": [],
                            "details": {"user_references": [{"field": 1, "value": "CASH"}]},
                        }
                    )
                log = StandardLog(
                    "rtlog", "S1", "2026-10-01", "2026-10-01T00:00:00Z", "POS", declarations
                )
                assert (await ingest_register_events(db, log))["created"] == 2
                await db.commit()

                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )

                totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.total_name.in_(
                                    [
                                        "Configured: CALCULATED_TOTAL",
                                        "Configured: DECLARED_TOTAL",
                                        "Configured: POS_TOTAL_DIFFERENCE",
                                    ]
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                observed = {
                    (row.total_name, row.dimension_key): row.calculated_amount for row in totals
                }
                assert observed[("Configured: CALCULATED_TOTAL", dimension_one)] == Decimal("10")
                assert observed[("Configured: CALCULATED_TOTAL", dimension_two)] == Decimal("20")
                assert observed[("Configured: DECLARED_TOTAL", dimension_one)] == Decimal("9")
                assert observed[("Configured: DECLARED_TOTAL", dimension_two)] == Decimal("20")
                assert observed[("Configured: POS_TOTAL_DIFFERENCE", dimension_one)] == Decimal("1")
                assert observed[("Configured: POS_TOTAL_DIFFERENCE", dimension_two)] == Decimal("0")

                cases = (
                    (
                        await db.execute(
                            select(Case).where(
                                Case.case_type == f"Rule breach: {level} declared total difference"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(cases) == 1
                assert cases[0].total_exception_amount == Decimal("1")
                day = await db.get(StoreDay, "day")
                assert await close_blocker(db, day) is None
                assert (await readiness(db, [day]))[day.id]["ready_to_close"] is True
        finally:
            await engine.dispose()

    asyncio.run(run())
