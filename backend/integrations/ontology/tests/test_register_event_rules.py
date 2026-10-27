import pytest

from integrations.ontology.audit_controls import AuditRulesUnavailable, parse_controls

LIMITS = [
    {
        "ruleType": "audit_control",
        "ruleCode": "NSA-LIMIT-AUTONOMY",
        "name": "Autonomy limit",
        "config": {
            "family": "policy_limit",
            "limit": "autonomy_limit",
            "amount": "1000",
        },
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


def test_parses_configured_register_event_count_rule_from_approved_release():
    rule = {
        "ruleType": "audit_control",
        "ruleCode": "NSA-NOSALE-OUTLET",
        "name": "Outlet No Sale review threshold",
        "owner": "Sales Audit",
        "config": {
            "family": "register_event_count",
            "event_type": "no_sale",
            "balance_level": "Register",
            "comparison": "GT",
            "threshold": 7,
            "start_date": "2026-01-01",
            "location_traits": ["Outlet"],
            "execution_order": 20,
        },
    }

    controls = parse_controls("release-12", [*LIMITS, rule])

    assert controls.register_event_rules[0].id == "NSA-NOSALE-OUTLET"
    assert controls.register_event_rules[0].threshold == 7
    assert controls.register_event_rules[0].error_code == "NOSALE_EXCESS"
    assert controls.register_event_rules[0].start_date == "2026-01-01"
    assert controls.register_event_rules[0].location_traits == ("Outlet",)


def test_parses_configured_post_void_count_rule_without_assuming_a_default_limit():
    rule = {
        "ruleType": "audit_control",
        "ruleCode": "POS-VOID-CASHIER",
        "name": "Cashier post-void threshold",
        "config": {
            "family": "register_event_count",
            "event_type": "post_void",
            "balance_level": "Cashier",
            "comparison": "GT",
            "threshold": 4,
            "start_date": "2026-11-01",
        },
    }

    controls = parse_controls("release-13", [*LIMITS, rule])

    assert controls.register_event_rules[0].event_type == "post_void"
    assert controls.register_event_rules[0].error_code == "EXCESSIVE_VOIDS"
    assert controls.register_event_rules[0].threshold == 4
    assert controls.register_event_rules[0].balance_level == "Cashier"


def test_parses_approved_refund_activity_count_without_a_default_threshold():
    rule = {
        "ruleType": "audit_control",
        "ruleCode": "POS-REFUND-COUNT",
        "name": "Cashier return count",
        "config": {
            "family": "transaction_count",
            "transaction_types": ["Return", "Refund"],
            "balance_level": "Cashier",
            "comparison": "GTE",
            "threshold": 4,
            "start_date": "2026-12-01",
        },
    }

    controls = parse_controls("release-14", [*LIMITS, rule])

    assert controls.transaction_count_rules[0].transaction_types == ("Return", "Refund")
    assert controls.transaction_count_rules[0].error_code == "EXCESSIVE_REFUNDS"
    assert controls.transaction_count_rules[0].balance_level == "Cashier"
    assert controls.transaction_count_rules[0].threshold == 4


@pytest.mark.parametrize(
    "config",
    [
        {"family": "register_event_count", "event_type": "paid_out", "threshold": 5},
        {"family": "register_event_count", "event_type": "post_void", "threshold": -1},
        {
            "family": "transaction_count",
            "transaction_types": ["Sale"],
            "threshold": 3,
        },
        {"family": "register_event_count", "event_type": "no_sale", "threshold": True},
        {"family": "register_event_count", "event_type": "no_sale", "threshold": -1},
        {"family": "register_event_count", "event_type": "no_sale", "threshold": 5.5},
        {
            "family": "register_event_count",
            "event_type": "no_sale",
            "threshold": 5,
            "comparison": "ABS_GT",
        },
    ],
)
def test_rejects_malformed_register_event_count_rule(config):
    control = {
        "ruleType": "audit_control",
        "ruleCode": "NSA-NOSALE",
        "name": "No Sale count",
        "config": config,
    }

    with pytest.raises(AuditRulesUnavailable, match="malformed"):
        parse_controls("release-12", [*LIMITS, control])
