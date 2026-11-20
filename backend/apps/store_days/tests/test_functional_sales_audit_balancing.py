"""Oracle balancing scenarios, FT-041 onward (documents/FUNCTIONAL_TESTS.md).

sales audit balances each register (or cashier) against what that till declared, so a short till is not hidden by an
over till elsewhere in the store.
"""

from decimal import Decimal

import pytest
from apps.store_days.tests.test_functional_ft002 import DAY, STORE, setup
from apps.store_days.tests.test_functional_sales_audit_import import blocks, load, rtlog
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.totals.calculation import calculate_store_day, effective_definitions


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    async def refresh_synthetic_release():
        return set()

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)


def on_register(transaction: list[str], register: str) -> list[str]:
    return [transaction[0][:15] + register + transaction[0][18:], *transaction[1:]]


def two_register_day(declared_001: int, declared_002: int) -> str:
    """Register 001 takes sale 1 ($40.00) and the return ($10.00); register 002 takes sale 2 ($50.00)."""
    _, transactions, _ = blocks()
    sale_one, sale_two, refund, total, close = transactions
    total_two = on_register(total, "002")

    def declare(block, dollars):
        return [line.replace(f"{800000:020d}", f"{dollars * 10000:020d}") for line in block]

    return rtlog(
        [
            sale_one,
            on_register(sale_two, "002"),
            refund,
            declare(total, declared_001),
            declare(total_two, declared_002),
            close,
        ]
    )


async def by_register(db, name: str) -> dict:
    definitions = await effective_definitions(db, DAY, STORE)
    result = await calculate_store_day(db, STORE, DAY, definitions)
    definition = next(d for d in definitions if d.name == name)
    return {str(key): value for key, value in result.configured_totals.get(definition.id, {}).items()}


async def balance_by(db, level: str):
    from datetime import UTC, datetime

    from apps.system.models import SystemOption
    from apps.system.options import BALANCING_LEVEL_KEY

    db.add(
        SystemOption(
            key=BALANCING_LEVEL_KEY, value=level, updated_by="it", updated_at=datetime.now(UTC)
        )
    )
    await db.commit()


def test_ft041_store_level_balancing_reports_the_net_shortage():
    async def scenario(db):
        await setup(db)
        # Register 001 declares $30.00 and is right; register 002 declares $45.00 of its $50.00.
        await load(db, two_register_day(30, 45))
        assert (await by_register(db, "CASH")) == {"None": Decimal("80.00")}
        assert (await by_register(db, "CASHO")) == {"None": Decimal("5.00")}  # short

    run_with_db(scenario)


def test_ft042_store_level_balancing_hides_offsetting_registers():
    async def scenario(db):
        await setup(db)
        # Register 001 is $5.00 over and register 002 is $5.00 short: the store nets to zero.
        await load(db, two_register_day(35, 45))
        assert (await by_register(db, "CASHO")) == {"None": Decimal("0.00")}

    run_with_db(scenario)


def test_ft041_register_level_balancing_reports_each_register_against_its_own_declaration():
    async def scenario(db):
        await setup(db)
        await load(db, two_register_day(30, 45))
        await balance_by(db, "Register")
        assert (await by_register(db, "OVRSHT_B")) == {"001": Decimal("0.00"), "002": Decimal("5.00")}

    run_with_db(scenario)


def test_ft042_register_level_balancing_shows_offsetting_registers():
    async def scenario(db):
        await setup(db)
        await load(db, two_register_day(35, 45))
        await balance_by(db, "Register")
        assert (await by_register(db, "OVRSHT_B")) == {
            "001": Decimal("-5.00"),
            "002": Decimal("5.00"),
        }

    run_with_db(scenario)
