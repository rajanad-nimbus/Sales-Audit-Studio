import pytest

from integrations.ontology.audit_controls import AuditRulesUnavailable, parse_controls


def _rule(condition, code="NSA-TXN-CONDITION", **config_overrides):
    return {
        "ruleType": "audit_control",
        "ruleCode": code,
        "name": code,
        "config": {
            "family": "transaction_field",
            "error_code": "RULE_CONDITION_INVALID",
            "conditions": [condition],
            **config_overrides,
        },
    }


LIMITS = [
    {
        "ruleType": "audit_control",
        "ruleCode": "NSA-LIMIT-AUTONOMY",
        "name": "Autonomy limit",
        "config": {"family": "policy_limit", "limit": "autonomy_limit", "amount": "1000"},
    },
    {
        "ruleType": "audit_control",
        "ruleCode": "NSA-LIMIT-TIMING",
        "name": "Timing autonomy limit",
        "config": {
            "family": "policy_limit",
            "limit": "timing_autonomy_limit",
            "amount": "250",
        },
    },
]


@pytest.mark.parametrize(
    ("condition", "config", "message"),
    [
        ({"field": "not_a_transaction_field", "operator": "eq", "value": "x"}, {}, "field"),
        (
            {"field": "currency", "operator": "eq", "value": "USD", "code": "x"},
            {},
            "unsupported fields",
        ),
        ({"field": "currency", "operator": "execute", "value": "USD"}, {}, "operator"),
        ({"field": "signed_amount", "operator": "gt", "value": "one hundred"}, {}, "number"),
        ({"field": "signed_amount", "operator": "gt", "value": "NaN"}, {}, "finite number"),
        ({"field": "currency", "operator": "eq", "value": 12}, {}, "text"),
        ({"field": "business_date", "operator": "eq", "value": "12/31/2026"}, {}, "YYYY-MM-DD"),
        (
            {
                "field": "settlement_date",
                "operator": "after_store_local_intake_date",
                "value": None,
            },
            {},
            "operator",
        ),
        (
            {
                "field": "business_date",
                "operator": "after_store_local_intake_date",
                "value": "2026-12-07",
            },
            {},
            "value must be empty",
        ),
        (
            {"field": "business_date", "operator": "after_store_local_intake_date", "value": None},
            {"match_mode": "No Match"},
            "require match_mode Match",
        ),
        (
            {"field": "currency", "operator": "in", "value": "USD,EUR"},
            {"evaluation_scope": "StoreDayAbsence"},
            "operator",
        ),
        ({"field": "currency", "operator": "eq"}, {"match_mode": "Maybe"}, "match_mode"),
        (
            {"field": "currency", "operator": "eq", "value": "USD"},
            {"evaluation_scope": "Everywhere"},
            "evaluation_scope",
        ),
        (
            {"field": "unit_price", "operator": "lt", "value": "0"},
            {"evaluation_scope": "TransactionLine", "record_type": "Return"},
            "record_type Sale",
        ),
        (
            {"field": "unit_price", "operator": "lt", "value": "0"},
            {
                "evaluation_scope": "TransactionLine",
                "record_type": "Sale",
                "match_mode": "No Match",
            },
            "Match",
        ),
        (
            {"field": "discount_total", "operator": "gt_transaction_amount", "value": None},
            {"record_type": "Return"},
            "record_type Sale",
        ),
        (
            {"field": "discount_total", "operator": "gt_transaction_amount", "value": None},
            {"evaluation_scope": "TransactionLine", "record_type": "Sale"},
            "Transaction scope",
        ),
        (
            {"field": "currency", "operator": "eq", "value": "USD"},
            {"start_date": "2026-12-08", "end_date": "2026-12-07"},
            "end_date must be on or after start_date",
        ),
    ],
)
def test_rejects_malformed_transaction_rule_conditions(condition, config, message):
    with pytest.raises(AuditRulesUnavailable, match=message):
        parse_controls("release-12", [*LIMITS, _rule(condition, **config)])


def test_accepts_supported_scalar_and_empty_value_conditions():
    rule = _rule(
        {"field": "signed_amount", "operator": "gt", "value": "100.00"},
        record_type="Sale",
        match_mode="Match",
    )
    empty_rule = _rule(
        {"field": "return_reason", "operator": "is_empty", "value": None},
        code="NSA-TXN-EMPTY",
        record_type="Return",
    )
    date_rule = _rule(
        {"field": "business_date", "operator": "eq", "value": "2026-12-07"},
        code="NSA-TXN-DATE",
    )

    controls = parse_controls("release-12", [*LIMITS, rule, empty_rule, date_rule])

    rules = {configured.id: configured for configured in controls.transaction_rules}
    assert rules["NSA-TXN-CONDITION"].conditions == (
        {"field": "signed_amount", "operator": "gt", "value": "100.00"},
    )
    assert rules["NSA-TXN-EMPTY"].conditions == (
        {"field": "return_reason", "operator": "is_empty", "value": None},
    )
    assert rules["NSA-TXN-DATE"].conditions == (
        {"field": "business_date", "operator": "eq", "value": "2026-12-07"},
    )


def test_accepts_sale_line_price_rule_scope():
    rule = _rule(
        {"field": "unit_price", "operator": "lt", "value": "0"},
        evaluation_scope="TransactionLine",
        record_type="Sale",
    )

    controls = parse_controls("release-12", [*LIMITS, rule])

    configured = controls.transaction_rules[0]
    assert configured.evaluation_scope == "TransactionLine"
    assert configured.record_type == "Sale"
    assert configured.conditions == ({"field": "unit_price", "operator": "lt", "value": "0"},)


def test_accepts_discount_total_comparison_only_for_sale_transactions():
    rule = _rule(
        {"field": "discount_total", "operator": "gt_transaction_amount", "value": None},
        record_type="Sale",
    )

    controls = parse_controls("release-12", [*LIMITS, rule])

    assert controls.transaction_rules[0].conditions == (
        {"field": "discount_total", "operator": "gt_transaction_amount", "value": None},
    )


def test_accepts_future_business_date_condition_without_a_fixed_date():
    rule = _rule(
        {"field": "business_date", "operator": "after_store_local_intake_date", "value": None},
        code="NSA-TXN-FUTURE-DATE",
    )

    controls = parse_controls("release-12", [*LIMITS, rule])

    assert controls.transaction_rules[0].conditions == (
        {"field": "business_date", "operator": "after_store_local_intake_date", "value": None},
    )


def test_rejects_a_non_object_condition():
    with pytest.raises(AuditRulesUnavailable, match="each transaction condition must be an object"):
        parse_controls(
            "release-12",
            [
                *LIMITS,
                {
                    "ruleType": "audit_control",
                    "ruleCode": "NSA-TXN-CONDITION",
                    "name": "Condition contract",
                    "config": {
                        "family": "transaction_field",
                        "error_code": "RULE_CONDITION_INVALID",
                        "conditions": ["currency = USD"],
                    },
                },
            ],
        )
