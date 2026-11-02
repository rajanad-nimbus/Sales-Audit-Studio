from types import SimpleNamespace

import pytest

from apps.totals.domain import serialize_definition, validate_definition
from apps.totals.schemas import TotalDefinitionBody


def definition(**overrides):
    values = {
        "aggregation": "Sum",
        "measure": "Amount",
        "level": "Store",
        "status": "Worksheet",
        "calculation_basis": "Raw",
        "category": "Miscellaneous",
        "over_short_group": None,
        "over_short_operator": None,
        "combined_total_ids": [],
        "combined_operator": None,
        "start_date": None,
        "end_date": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_combined_total_requires_existing_total_references():
    with pytest.raises(ValueError, match="existing total"):
        validate_definition(definition(calculation_basis="Combined"))


def test_over_short_requires_group_and_operator():
    with pytest.raises(ValueError, match="group and operator"):
        validate_definition(definition(category="Over/Short"))


def test_valid_definition_is_accepted():
    validate_definition(
        definition(category="Over/Short", over_short_group="Accounted For", over_short_operator="+")
    )


def test_total_definition_output_omits_legacy_ledger_account_mappings():
    columns = [SimpleNamespace(name="id"), SimpleNamespace(name="usages")]
    row = SimpleNamespace(
        __table__=SimpleNamespace(columns=columns),
        id="total-1",
        usages=[
            {
                "destination_id": "finance",
                "gl_debit_account": "4000",
                "gl_credit_account": "1000",
            }
        ],
    )

    assert serialize_definition(row) == {
        "id": "total-1",
        "usages": [{"destination_id": "finance"}],
    }


def test_total_definition_has_a_stable_retail_total_id():
    assert TotalDefinitionBody(name="Net Sales").total_id == "NETSALES"
    assert TotalDefinitionBody(name="Custom sales", total_id="deccash").total_id == "DECCASH"


def test_total_definition_rejects_total_ids_outside_oracle_field_shape():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        TotalDefinitionBody(name="Sales", total_id="TOO-LONG-CODE")
    with pytest.raises(ValidationError):
        TotalDefinitionBody(name="Sales", total_id="SALES 01")


@pytest.mark.parametrize(
    "dates",
    [
        {"start_date": "2026-02-30"},
        {"end_date": "20261001"},
        {"start_date": "2026-10-02", "end_date": "2026-10-01"},
    ],
)
def test_invalid_effective_dates_are_rejected(dates):
    with pytest.raises(ValueError):
        validate_definition(definition(**dates))


def test_combined_total_requires_distinct_inputs():
    with pytest.raises(ValueError, match="two distinct"):
        validate_definition(definition(calculation_basis="Combined", combined_total_ids=["a", "a"]))
