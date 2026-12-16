"""What a person sees about an approved rule: its words and which release it came from."""

from apps.controls.rules.ontology_view import total_rule_view, transaction_rule_view

from integrations.ontology.audit_controls import parse_controls
from integrations.ontology.tests.test_register_event_rules import LIMITS

TOTAL = {
    "ruleType": "audit_control",
    "ruleCode": "NSA-OVRSHT",
    "name": "Over/short too large",
    "owner": "Sales Audit",
    "description": "  Flags a store day whose over/short is above the limit. ",
    "statement": "Ignored while a description exists",
    "config": {"family": "store_day_total", "total_name": "OVRSHT_S", "threshold": "25.00"},
}
TRANSACTION = {
    "ruleType": "audit_control",
    "ruleCode": "NSA-NOSKU",
    "name": "Sale without item",
    "statement": "Every sale line must name an item.",
    "config": {
        "family": "transaction_field",
        "error_code": "SKU_NOT_FOUND",
        "record_type": "Sale",
        "conditions": [{"field": "transaction_type", "operator": "eq", "value": "Sale"}],
    },
}


def test_the_rule_text_is_the_description_else_the_statement():
    controls = parse_controls("release-9", [*LIMITS, TOTAL, TRANSACTION], 4)

    assert controls.total_rules[0].description == (
        "Flags a store day whose over/short is above the limit."
    )
    assert controls.transaction_rules[0].description == "Every sale line must name an item."


def test_a_rule_with_no_text_has_no_description():
    bare = {**TOTAL, "description": " ", "statement": None}
    assert parse_controls("r", [*LIMITS, bare]).total_rules[0].description is None


def test_the_view_shows_the_release_version_as_the_revision_and_does_not_invent_an_approver():
    controls = parse_controls("release-9", [*LIMITS, TOTAL, TRANSACTION], 4)

    total = total_rule_view(controls.total_rules[0], controls.release_id, controls.release_version)
    transaction = transaction_rule_view(
        controls.transaction_rules[0], controls.release_id, controls.release_version
    )

    for view in (total, transaction):
        assert view["revision"] == 4 and view["ontology_release_version"] == 4
        assert view["ontology_release"] == "release-9"
        assert view["approved_by"] is None and view["approved_at"] is None
    assert total["description"].startswith("Flags a store day")


def test_a_release_without_a_numeric_version_still_lists_its_rules():
    controls = parse_controls("release-9", [*LIMITS, TOTAL], "v4")
    view = total_rule_view(controls.total_rules[0], controls.release_id, controls.release_version)
    assert controls.release_version is None and view["revision"] == 1


def test_definition_lookup_prefers_the_exception_error_code():
    from types import SimpleNamespace

    from integrations.ontology import ontology

    known = next(iter(ontology.EXCEPTION_TYPES))
    exception = SimpleNamespace(error_code=known, exception_type="CONFIGURED_RULE_VARIANCE")
    assert ontology.definition_for(exception) is ontology.get(known)
    unknown = SimpleNamespace(error_code="NOT_A_CODE", exception_type=known)
    assert ontology.definition_for(unknown) is ontology.get(known)
    assert ontology.definition_for(SimpleNamespace(exception_type=known)) is ontology.get(known)


def test_a_total_rule_may_name_the_error_it_raises():
    named = {**TOTAL, "config": {**TOTAL["config"], "error_code": "CASH_OVER_SHORT"}}

    assert parse_controls("r", [*LIMITS, named]).total_rules[0].error_code == "CASH_OVER_SHORT"
    assert parse_controls("r", [*LIMITS, TOTAL]).total_rules[0].error_code is None
    assert (
        total_rule_view(parse_controls("r", [*LIMITS, named]).total_rules[0], "r")["error_code"]
        == "CASH_OVER_SHORT"
    )
