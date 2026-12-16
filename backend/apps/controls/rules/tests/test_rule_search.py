"""Searching the approved audit rules."""

import asyncio

from apps.controls.rules.routes import list_rules
from apps.controls.rules.transaction_routes import list_transaction_rules
from integrations.ontology.audit_controls import TotalRule, TransactionRule

USER = {"role": "finance"}


def transaction(code, name, error, record="Sale", traits=(), description=None):
    return TransactionRule(
        id=code,
        name=name,
        error_code=error,
        conditions=({"field": "transaction_type", "operator": "eq", "value": "Sale"},),
        record_type=record,
        location_traits=traits,
        description=description,
    )


def total(code, name, total_name, traits=()):
    from decimal import Decimal

    return TotalRule(
        id=code,
        name=name,
        total_name=total_name,
        balance_level="Store",
        comparison="ABS_GT",
        threshold=Decimal("10.00"),
        threshold_currency="USD",
        severity="Medium",
        location_traits=traits,
    )


def search(call, **criteria):
    arguments = dict(q=None, record_type=None, error_code=None, location_trait=None, status=None)
    arguments.update(criteria)
    return [row["id"] for row in asyncio.run(call(**arguments, _=USER))]


def test_transaction_rules_are_found_by_words_error_record_and_location(install_controls):
    install_controls(
        transaction_rules=[
            transaction("R1", "Sale without item", "SKU_NOT_FOUND", description="Needs an item"),
            transaction(
                "R2", "Return over limit", "RETURN_LIMIT", record="Return", traits=("East",)
            ),
        ]
    )

    assert search(list_transaction_rules) == ["R1", "R2"]
    assert search(list_transaction_rules, q=" WITHOUT ") == ["R1"]
    assert search(list_transaction_rules, q="needs an item") == ["R1"]
    assert search(list_transaction_rules, q="return_limit") == ["R2"]
    assert search(list_transaction_rules, record_type="Return") == ["R2"]
    assert search(list_transaction_rules, error_code="SKU_NOT_FOUND") == ["R1"]
    assert search(list_transaction_rules, location_trait="East") == ["R2"]
    assert search(list_transaction_rules, status="Disabled") == []
    assert search(list_transaction_rules, q="sale", location_trait="East") == []


def test_total_rules_are_found_by_name_and_total(install_controls):
    install_controls(
        total_rules=[
            total("T1", "Over/short large", "OVRSHT_S"),
            total("T2", "Cash high", "CASH", traits=("West",)),
        ]
    )

    def find(**criteria):
        arguments = dict(q=None, total_name=None, location_trait=None, status=None)
        arguments.update(criteria)
        return [row["id"] for row in asyncio.run(list_rules(**arguments, _=USER))]

    assert find() == ["T1", "T2"]
    assert find(q="cash") == ["T2"]
    assert find(total_name="OVRSHT_S") == ["T1"]
    assert find(location_trait="West") == ["T2"]
