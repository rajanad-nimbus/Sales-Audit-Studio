from decimal import Decimal
from types import SimpleNamespace

from apps.totals.calculation import aggregate_parameter_definition


def definition(realm="Line"):
    return SimpleNamespace(
        parameters=[{"realm": realm, "field": "gross_amount" if realm == "Line" else "signed_amount"}],
        restrictions=[],
        aggregation="Sum",
        level="Store",
        rollups=[],
        measure="Amount",
    )


def test_configured_fuel_department_is_excluded_from_line_audit_totals():
    transaction = SimpleNamespace(id="sale-1", signed_amount=Decimal("100"))
    merchandise = SimpleNamespace(
        gross_amount=Decimal("60"), source_attributes={"department": "0001"}
    )
    fuel = SimpleNamespace(
        gross_amount=Decimal("40"), source_attributes={"department": "0042"}
    )

    values, count = aggregate_parameter_definition(
        definition(),
        [transaction],
        {"Line": {transaction.id: [merchandise, fuel]}},
        amounts=None,
        taxes={},
        fuel_items_included=False,
        fuel_department="0042",
    )

    assert values == {(None, None): Decimal("60")}
    assert count == 1


def test_fuel_department_is_included_by_default_and_transaction_totals_are_unchanged():
    transaction = SimpleNamespace(id="sale-1", signed_amount=Decimal("100"))
    fuel = SimpleNamespace(
        gross_amount=Decimal("40"), source_attributes={"department": "0042"}
    )
    line_values, line_count = aggregate_parameter_definition(
        definition(),
        [transaction],
        {"Line": {transaction.id: [fuel]}},
        amounts=None,
        taxes={},
    )
    transaction_values, transaction_count = aggregate_parameter_definition(
        definition("Transaction"),
        [transaction],
        {},
        amounts=None,
        taxes={},
        fuel_items_included=False,
        fuel_department="0042",
    )

    assert line_values == {(None, None): Decimal("40")}
    assert line_count == 1
    assert transaction_values == {(None, None): Decimal("100")}
    assert transaction_count == 1
