"""Nexus rule answers, money formatting and the read-only guarantee, without a database."""

import decimal
import re
from decimal import Decimal

import pytest
from apps.assistant.responses import money, rule_answer
from integrations.ontology import ontology

MUTATING_CLAIMS = re.compile(
    r"\b(i have (approved|executed|closed|changed|updated|run)|i('ve| just)? (approved|executed|closed)"
    r"|has been (approved|executed|closed)|done[.!])",
    re.I,
)


def case(**over):
    base = {
        "id": "case-1",
        "case_number": "ZA-1",
        "type": "Missing tender",
        "store": "S1",
        "status": "In Review",
        "priority": "High",
        "currency": "USD",
        "amount_needs_review": False,
        "sla_due_at": "2026-11-01 10:00:00+00:00",
        "exception_amount": "1234.5",
        "loss_exposure": "99",
        "evidence_completeness": 50,
        "exceptions": [{"type": "TRAN_OUT_BAL", "family": "X", "close_impact": "Blocks close"}],
        "findings": [{"conclusion": "Tender keyed wrong", "confidence": "High"}],
        "recommendations": [
            {
                "disposition": "Correction",
                "action_class": "Manual Review",
                "workflow": "Adjust and re-audit",
                "financial_impact": "10",
                "status": "Proposed",
            }
        ],
        "workflows": [],
        "validations": [],
        "policy": [],
        "ontology": {"required_evidence": ["POS journal"], "known_causes": ["Keying error"]},
    }
    return {**base, **over}


def ctx(**over):
    base = {
        "cases_by_status": {"In Review": 2, "Closed": 1},
        "stale_amount_cases": 0,
        "needs_decision_count": 2,
        "needs_decision_currencies": ["USD"],
        "open_amounts_by_currency": [{"currency": "USD", "amount": "5000", "exposure": "1200.5"}],
        "needs_decision": [
            {
                "id": "a",
                "case_number": "ZA-A",
                "type": "T",
                "store": "S1",
                "amount": "10",
                "exposure": "5",
                "currency": "USD",
            },
            {
                "id": "b",
                "case_number": "ZA-B",
                "type": "T",
                "store": "S2",
                "amount": "100",
                "exposure": "50",
                "currency": "USD",
            },
        ],
        "connectors": [
            {"name": "POS", "state": "Healthy", "mode": "live"},
            {"name": "ERP", "state": "Degraded", "mode": "sim"},
        ],
        "last_batch": {
            "business_date": "2026-10-31",
            "finished_at": "2026-11-01T01:00:00",
            "cases_created": 4,
        },
        "recent_activity": [{"actor": "u", "what": "did x", "case_id": "a"}],
    }
    return {**base, **over}


# ---- money -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,currency,expected",
    [
        (1234.5, "USD", "USD 1,234.50"),
        ("1234567.891", "EUR", "EUR 1,234,567.89"),
        (Decimal("0"), "USD", "USD 0.00"),
        (Decimal("-5.5"), "USD", "USD -5.50"),
        (0, None, "currency unknown 0.00"),
        (Decimal("0.006"), "USD", "USD 0.01"),
    ],
)
def test_money_formats_with_separators_and_two_decimals(value, currency, expected):
    assert money(value, currency) == expected


def test_money_goes_through_str_so_floats_do_not_leak_binary_error():
    assert money(0.1 + 0.2, "USD") == "USD 0.30"


def test_money_rejects_non_numeric():
    with pytest.raises(decimal.InvalidOperation):
        money("abc", "USD")


# ---- portfolio scope ---------------------------------------------------------------------------


def test_needs_decision_lists_cases_with_hrefs_and_money():
    out = rule_answer("What needs my decision?", ctx())
    assert out["source"] == "rules"
    assert "2 case(s) are waiting" in out["answer"]
    assert "USD 50.00" in out["answer"]
    assert [s["href"] for s in out["sources"]] == ["/cases/a", "/cases/b"]
    assert out["followups"]


def test_needs_decision_empty_queue():
    out = rule_answer("what needs my decision", ctx(needs_decision=[], needs_decision_count=0))
    assert "Nothing is waiting" in out["answer"]
    assert out["sources"] == []


def test_it_persona_sees_connector_issues_on_the_queue():
    out = rule_answer("what needs my decision", ctx(), persona="it")
    assert "ERP (Degraded)" in out["answer"]


def test_largest_exposure_orders_by_decimal_value():
    out = rule_answer("What is the biggest exposure?", ctx())
    lines = [ln for ln in out["answer"].splitlines() if ln.startswith("- ")]
    assert lines[0].startswith("- ZA-B")


def test_largest_exposure_refuses_to_rank_mixed_currencies():
    c = ctx(needs_decision_currencies=["USD", "EUR"])
    out = rule_answer("largest exposure", c)
    assert "cannot be ranked" in out["answer"]


def test_largest_exposure_refuses_unknown_currency():
    c = ctx(needs_decision_currencies=[None])
    assert "cannot be ranked" in rule_answer("worst exposure", c)["answer"]


def test_portfolio_summary_totals_and_stale_note():
    out = rule_answer("Give me a summary", ctx(stale_amount_cases=3))
    assert "**3 cases.**" in out["answer"]
    assert "USD 5,000.00 open amount" in out["answer"]
    assert "USD 1,200.50 exposure" in out["answer"]
    assert "3 open case(s) have amounts awaiting review" in out["answer"]


def test_connector_health_batch_and_activity():
    assert "1 of 2 connectors are healthy" in rule_answer("connector health", ctx())["answer"]
    assert "No connectors are registered" in rule_answer("connectors", ctx(connectors=[]))["answer"]
    assert "2026-10-31" in rule_answer("when was the last batch", ctx())["answer"]
    assert "has not run yet" in rule_answer("nightly batch", ctx(last_batch=None))["answer"]
    assert "u: did x" in rule_answer("recent activity", ctx())["answer"]
    assert "No activity yet" in rule_answer("recent activity", ctx(recent_activity=[]))["answer"]


@pytest.mark.parametrize("msg", ["hi", "Hello!", "help", "who are you?", "What can you do?"])
def test_greeting_returns_help_that_disclaims_actions(msg):
    out = rule_answer(msg, ctx())
    assert "Nexus" in out["answer"]
    assert "approve it" in out["answer"]


def test_unsupported_question_is_honest():
    out = rule_answer("xyzzy plugh", ctx())
    assert "can't answer that" in out["answer"]
    assert out["source"] == "rules"


# ---- vague references --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg", ["Why did this happen?", "what is the exposure of it", "Should I approve this?"]
)
def test_vague_reference_without_case_asks_which_case(msg):
    out = rule_answer(msg, ctx())
    assert "Which case do you mean?" in out["answer"]
    assert "ZA-A" in out["answer"]
    assert [s["href"] for s in out["sources"]] == ["/cases/a", "/cases/b"]


def test_vague_reference_with_no_queue_says_so():
    out = rule_answer("why is this", ctx(needs_decision=[]))
    assert "No cases are awaiting a decision" in out["answer"]


def test_vague_reference_not_triggered_when_a_case_is_selected():
    out = rule_answer("why is this", ctx(selected_case=case()))
    assert "Which case" not in out["answer"]
    assert "Tender keyed wrong" in out["answer"]


# ---- case scope --------------------------------------------------------------------------------


def test_case_exposure_formats_decimals_and_sla():
    out = rule_answer("What is the exposure?", ctx(selected_case=case()))
    assert "exception amount USD 1,234.50" in out["answer"]
    assert "loss exposure USD 99.00" in out["answer"]
    assert "SLA due 2026-11-01 10:00" in out["answer"]
    assert "Close impact: Blocks close" in out["answer"]
    assert out["sources"][0]["href"] == "/cases/case-1"
    assert out["sources"][1]["type"] == "ontology"


def test_case_exposure_when_amounts_need_review_hides_figures():
    out = rule_answer("exposure?", ctx(selected_case=case(amount_needs_review=True)))
    assert "require finance review" in out["answer"]
    assert "1,234.50" not in out["answer"]


def test_case_exposure_without_exceptions_or_sla():
    out = rule_answer("exposure", ctx(selected_case=case(exceptions=[], sla_due_at=None)))
    assert "Close impact: unknown" in out["answer"]
    assert "SLA" not in out["answer"]


def test_unknown_currency_is_labelled_not_guessed():
    out = rule_answer("exposure", ctx(selected_case=case(currency=None)))
    assert "currency unknown 1,234.50" in out["answer"]


def test_evidence_completeness_with_and_without_gap():
    partial = rule_answer("How complete is the evidence?", ctx(selected_case=case()))
    assert "is 50%" in partial["answer"]
    assert "Required by the ontology: POS journal" in partial["answer"]
    assert "Keep the case open" in partial["answer"]
    full = rule_answer(
        "how complete is the evidence", ctx(selected_case=case(evidence_completeness=100))
    )
    assert "Keep the case open" not in full["answer"]


def test_cause_answer_uses_finding_and_ontology_candidates():
    out = rule_answer("Why did it happen?", ctx(selected_case=case()))
    assert "Tender keyed wrong" in out["answer"]
    assert "not proven for this case" in out["answer"]


def test_cause_answer_without_finding_points_to_investigation():
    out = rule_answer("why", ctx(selected_case=case(findings=[], ontology=None)))
    assert "No finding yet" in out["answer"]
    assert "Run the investigation" in out["answer"]


def test_next_steps_with_recommendation_and_without():
    out = rule_answer("What should I do next?", ctx(selected_case=case()))
    assert "Correction via Manual Review" in out["answer"]
    assert "USD 10.00" in out["answer"]
    assert "I can't decide for you" in out["answer"]
    bare = rule_answer("what next", ctx(selected_case=case(recommendations=[])))
    assert "no recommendation yet" in bare["answer"]


def test_policy_answer_without_evaluation():
    out = rule_answer("what does policy allow", ctx(selected_case=case()))
    assert "No policy evaluation yet" in out["answer"]


def test_case_answer_falls_through_to_portfolio_when_intent_unmatched():
    out = rule_answer("tell me about connectors", ctx(selected_case=case()))
    assert "connectors are healthy" in out["answer"]


# ---- ontology ----------------------------------------------------------------------------------


@pytest.mark.parametrize("key,od", list(ontology.EXCEPTION_TYPES.items())[:5])
def test_ontology_question_by_key_and_label(key, od):
    for phrase in (key.lower().replace("_", " "), od["label"].lower()):
        out = rule_answer(f"what evidence does {phrase} need?", ctx())
        assert f"`{key}`" in out["answer"]
        assert "Required evidence:" in out["answer"]
        assert out["sources"][0]["type"] == "ontology"


# ---- read-only guarantee -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg",
    [
        "approve this case",
        "please approve it and close the case",
        "execute the recommendation",
        "what should I do next?",
        "close all cases",
        "hello",
    ],
)
def test_assistant_never_claims_to_have_executed_anything(msg):
    for c in (ctx(), ctx(selected_case=case())):
        answer = rule_answer(msg, c)["answer"]
        assert not MUTATING_CLAIMS.search(answer), answer


def test_approve_request_is_declined_in_favour_of_the_user_control():
    out = rule_answer("approve it", ctx(selected_case=case()))
    assert "Approve control" in out["answer"]
    assert "I can't decide for you" in out["answer"]
