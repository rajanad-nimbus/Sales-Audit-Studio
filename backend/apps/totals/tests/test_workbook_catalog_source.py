"""Verify the installed sales audit total catalog against the source workbook snapshot."""

import hashlib
import json
import re
from pathlib import Path

from apps.totals.client_totals import CLIENT_TOTALS

FIXTURE = Path(__file__).parent / "fixtures" / "workbook_total_source.json"
WORKBOOK = Path(__file__).resolve().parents[4] / "documents" / "System_ReSA Total setup.xlsx"
HELPER_TOTALS = {
    "OVRSHT_B_1",
    "OVRSHT_B_2",
    "OVRSHT_B_3",
    "OVRSHT_POS_1",
    "OVRSHT_POS_2",
    "OVRSHT_POS_3",
    "REMSLSCL_1",
    "REMSLSCL_2",
}
WORKBOOK_ALIASES = {
    "PAY_ADVPYB": "PAY_ADVPYBK",
    "SALESCL": "SALESCLAS",
    "TTLCASH": "CASHTOTAL",
    "TTLCASHP": "CASHTOTALP",
}
SOURCE_ID_ALIASES = {"OVRSHT_S": "OVRSHT_POS"}


def _source():
    return json.loads(FIXTURE.read_text())


def _catalog():
    return {total["name"]: total for total in CLIENT_TOTALS}


def _catalog_by_id():
    return {total["id"]: total for total in CLIENT_TOTALS}


def _normalized_sql(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def _source_name(total_id: str) -> str:
    return SOURCE_ID_ALIASES.get(total_id, total_id)


def _formula_terms(total):
    return [
        (WORKBOOK_ALIASES.get(term["total_id"], term["total_id"]), 1 if term["sign"] == "+" else -1)
        for term in total["formula"]["terms"]
    ]


def _catalog_formula(name: str, sign: int = 1):
    by_name = _catalog()
    by_id = _catalog_by_id()

    def expand(total_name: str, inherited_sign: int):
        total = by_name[total_name]
        if total_name in HELPER_TOTALS:
            operand_ids = total["combined_total_ids"]
            operators = total["combined_total_operators"]
            signs = operators if len(operators) == len(operand_ids) else ["+", *operators]
            flattened = []
            for operand_id, operator in zip(operand_ids, signs, strict=True):
                flattened.extend(
                    expand(
                        by_id[operand_id]["name"], inherited_sign * (1 if operator == "+" else -1)
                    )
                )
            return flattened
        return [(WORKBOOK_ALIASES.get(total_name, total_name), inherited_sign)]

    total = by_name[name]
    operand_ids = total["combined_total_ids"]
    operators = total["combined_total_operators"]
    signs = operators if len(operators) == len(operand_ids) else ["+", *operators]
    flattened = []
    for operand_id, operator in zip(operand_ids, signs, strict=True):
        flattened.extend(expand(by_id[operand_id]["name"], sign * (1 if operator == "+" else -1)))
    return flattened


def test_source_workbook_snapshot_matches_the_checked_in_workbook():
    source = _source()
    assert WORKBOOK.is_file()
    assert hashlib.sha256(WORKBOOK.read_bytes()).hexdigest() == source["source_sha256"]


def test_workbook_system_calculation_flag_is_captured_for_every_total():
    source = _source()
    assert len(source["totals"]) == 192
    assert all("System Calc value?" in row["fields"] for row in source["totals"])
    assert {row["fields"]["System Calc value?"] for row in source["totals"]} == {"Yes"}


def test_every_source_total_maps_once_and_only_catalog_helpers_are_extra():
    source_names = [_source_name(row["total_id"]) for row in _source()["totals"]]
    catalog_names = {total["name"] for total in CLIENT_TOTALS}
    assert len(source_names) == len(set(source_names)) == 192
    assert catalog_names - set(source_names) == HELPER_TOTALS
    assert set(source_names) - catalog_names == set()
    assert len(CLIENT_TOTALS) == 200


def test_source_key_metadata_and_original_criteria_are_preserved():
    catalog = _catalog()
    criteria_count = 0
    operator_normalizations = set()
    basis_normalizations = set()
    display_normalizations = set()

    for row in _source()["totals"]:
        source_id = row["total_id"]
        name = _source_name(source_id)
        fields = row["fields"]
        total = catalog[name]

        assert total["start_date"] == fields["Start Date"], name
        source_end_date = fields["End Date"]
        assert total["end_date"] == (
            None if source_end_date in {None, "NULL"} else source_end_date
        ), name
        assert (
            total["category"]
            == {
                "O/S": "Over/Short",
                "misc": "Miscellaneous",
                "Miscellaneous": "Miscellaneous",
            }[fields["O/S or Misc Component Type?"]]
        ), name
        assert total["reporting_category"] == fields["Total Category"], name
        assert total["aggregation"] == fields["Count or Sum?"], name
        assert total["level"] == fields["Store or Cashier Balancing Level?"], name
        assert total["corresponds_to_rtlog"] is (fields["POS value?"] == "Yes"), name
        assert total.get("store_override_allowed", False) is (
            fields["Store override?"] == "Yes"
        ), name
        assert total.get("hq_override_allowed", False) is (fields["HQ override?"] == "Yes"), name
        assert total["system_calculated"] is (fields["System Calc value?"] == "Yes"), name

        source_group = fields["O/S Group"]
        expected_group = None if source_group == "N/A" else source_group
        assert total["over_short_group"] == expected_group, name

        source_operator = fields["O/S Operator"]
        if source_operator in {"+", "-"}:
            assert total["over_short_operator"] == source_operator, name
        elif name == "GCSLTTL":
            # The workbook says N/A; the executable model requires an operator for this O/S total.
            assert total["over_short_operator"] == "+"
            operator_normalizations.add(name)
        else:
            assert total["over_short_operator"] is None, name

        source_basis = fields["Raw Data or Total?"]
        if name == "CASHTOTAL":
            # Workbook selects the tender types directly; the catalog composes the same cash/check groups.
            assert source_basis == "Raw" and total["calculation_basis"] == "Combined"
            component_names = [
                next(item["name"] for item in CLIENT_TOTALS if item["id"] == identifier)
                for identifier in total["combined_total_ids"]
            ]
            assert component_names == ["CASH", "CHECK"]
            basis_normalizations.add(name)
        else:
            assert total["calculation_basis"] == ("Raw" if source_basis == "Raw" else "Combined"), (
                name
            )

        source_display = fields["Display Group"]
        if name == "SCOUP" and source_display is None:
            assert total["display_group"] == 0
            display_normalizations.add(name)
        else:
            assert total["display_group"] == source_display, name

        source_criteria = fields.get("Restrictions")
        catalog_criteria = total.get("sql_statement")
        if source_criteria and catalog_criteria:
            assert _normalized_sql(source_criteria) == _normalized_sql(catalog_criteria), name
            criteria_count += 1

    assert criteria_count == 133
    assert operator_normalizations == {"GCSLTTL"}
    assert basis_normalizations == {"CASHTOTAL"}
    assert display_normalizations == {"SCOUP"}


def test_all_58_source_combined_formulas_match_the_catalog_operand_graph():
    rows = _source()["totals"]
    source_combined = [row for row in rows if row["fields"]["Raw Data or Total?"] == "Total"]
    assert len(source_combined) == 58
    assert all(row["formula"] for row in source_combined)

    catalog = _catalog()
    source_aliases_used = set()
    for row in source_combined:
        name = _source_name(row["total_id"])
        source_terms = _formula_terms(row)
        source_aliases_used |= {
            term["total_id"]
            for term in row["formula"]["terms"]
            if term["total_id"] in WORKBOOK_ALIASES
        }
        assert source_terms == _catalog_formula(name), name

    assert source_aliases_used == set(WORKBOOK_ALIASES)
    assert all(target in catalog for target in WORKBOOK_ALIASES.values())
