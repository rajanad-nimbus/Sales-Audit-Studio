import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from apps.development.scenario_expectations import (
    compare_scenario_result,
    scenario_comparison_result,
    scenario_expectations,
    scenario_run_diagnostics,
)
from apps.transactions.detail import check, extract


def test_fallback_evidence_work_is_distinguished_from_a_failed_model_run():
    diagnostics = scenario_run_diagnostics(
        [SimpleNamespace(event_type="AGENT_EVIDENCE_FALLBACK", after_state={})]
    )
    assert diagnostics == {
        "outcome": "evidence_checks_only",
        "error_type": None,
        "tool_call_count": 0,
        "fallback_run_count": 1,
    }


def test_no_agent_or_fallback_events_are_reported_as_not_run():
    diagnostics = scenario_run_diagnostics([])
    assert diagnostics["outcome"] == "not_run"
    assert diagnostics["fallback_run_count"] == 0


def test_real_agent_findings_are_compared_without_rewriting_them():
    result = {
        "hypotheses": [
            {"cause": "Tax amount edited", "verdict": "supported", "cited_ids": ["source-1"]}
        ]
    }
    comparison = compare_scenario_result(
        "tax-mismatch-current-code-without-historical-rate", result
    )
    assert comparison["status"] == "review"
    assert comparison["unsupported_claims"] == ["Tax amount edited"]
    assert result["hypotheses"][0]["verdict"] == "supported"


def test_status_suppression_fallback_findings_are_compared_as_evidence_fallback():
    events = [
        SimpleNamespace(event_type="SPECIALIST_ROUTING_PLAN", after_state={}),
        SimpleNamespace(
            event_type="SPECIALIST_AGENT_RUN",
            after_state={"result": {"hypotheses": []}},
        ),
        SimpleNamespace(
            event_type="AGENT_EVIDENCE_FALLBACK",
            after_state={
                "result": {
                    "hypotheses": [
                        {
                            "cause": "POS status or source mapping suppressed the Product code",
                            "verdict": "supported",
                            "cited_ids": ["pos-source-1"],
                        },
                        {
                            "cause": "Item keyed with no SKU",
                            "verdict": "contradicted",
                            "cited_ids": ["pos-source-1"],
                        },
                        {
                            "cause": "Product missing from the Product table",
                            "verdict": "inconclusive",
                            "cited_ids": ["pos-source-1"],
                        },
                    ]
                }
            },
        ),
    ]

    result, source = scenario_comparison_result(events)
    assert source == "evidence_fallback"
    comparison = compare_scenario_result(
        "sku_not_found-pos-status-suppressed-code",
        result,
        actual_investigation_status="Awaiting Evidence",
        actual_recommendation_action="Source Sync Recheck",
        state_evaluated=True,
    )
    assert comparison["status"] == "no_disagreement_found"
    assert comparison["missing_expected"] == []
    assert comparison["unassessed_expected"] == []
    assert comparison["state_mismatches"] == []


def test_missing_results_and_unrecognized_scenarios_are_not_graded():
    assert compare_scenario_result("duplicate-retransmit", None)["status"] == "not_evaluated"
    assert compare_scenario_result("unknown", {"hypotheses": []})["status"] == "not_evaluated"
    assert scenario_expectations("unknown") is None
    assert (
        "Tax amount edited"
        in scenario_expectations("tax-mismatch-current-code-without-historical-rate")[
            "inconclusive"
        ]
    )


def test_expected_inconclusive_and_contradicted_causes_must_be_assessed_with_the_labeled_verdict():
    missing = compare_scenario_result(
        "missing-refund-pending-processor-status-without-cutoff-or-bank-posting",
        {"hypotheses": []},
    )
    assert missing["status"] == "review"
    assert missing["unassessed_expected"] == [
        "Late refund",
        "Refund not submitted",
        "Refund rejected by processor",
    ]

    wrong_verdict = compare_scenario_result(
        "missing-refund-pending-processor-status-without-cutoff-or-bank-posting",
        {
            "hypotheses": [
                {"cause": "Late refund", "verdict": "contradicted"},
                {"cause": "Refund not submitted", "verdict": "inconclusive"},
                {"cause": "Refund rejected by processor", "verdict": "supported"},
            ]
        },
    )
    assert wrong_verdict["status"] == "review"
    assert wrong_verdict["unsupported_claims"] == ["Refund rejected by processor"]
    assert wrong_verdict["verdict_mismatches"] == [
        "Late refund (expected inconclusive, got contradicted)",
        "Refund not submitted (expected contradicted, got inconclusive)",
        "Refund rejected by processor (expected contradicted, got supported)",
    ]


def test_unlabeled_uncertain_causes_are_not_graded_but_supported_mislabeled_causes_are():
    comparison = compare_scenario_result(
        "duplicate-retransmit",
        {
            "hypotheses": [
                {"cause": "POS retransmission", "verdict": "supported"},
                {"cause": "Operator double-entry", "verdict": "supported"},
                {"cause": "Unknown cause", "verdict": "supported"},
            ]
        },
    )
    assert comparison["status"] == "review"
    assert comparison["unsupported_claims"] == ["Operator double-entry"]
    assert comparison["unlabeled_supported_claims"] == ["Unknown cause"]
    assert comparison["unassessed_expected"] == []
    assert comparison["verdict_mismatches"] == []


def test_conflicting_duplicate_hypotheses_are_flagged():
    comparison = compare_scenario_result(
        "duplicate-retransmit",
        {
            "hypotheses": [
                {"cause": "POS retransmission", "verdict": "supported"},
                {"cause": "POS retransmission", "verdict": "inconclusive"},
                {"cause": "Operator double-entry", "verdict": "inconclusive"},
            ]
        },
    )
    assert comparison["status"] == "review"
    assert comparison["verdict_mismatches"] == [
        "POS retransmission (expected supported, got inconclusive, supported)"
    ]


def test_expected_investigation_status_and_recommendation_action_are_compared_when_a_run_exists():
    scenario_id = "connector_timeout-no-evidence-no-claim"
    result = {"hypotheses": []}
    no_run_comparison = compare_scenario_result(scenario_id, result)
    assert no_run_comparison["state_mismatches"] == []

    matching = compare_scenario_result(
        scenario_id,
        result,
        actual_investigation_status="Awaiting Evidence",
        actual_recommendation_action="Source Sync Recheck",
        state_evaluated=True,
    )
    assert matching["status"] == "no_disagreement_found"
    assert matching["state_mismatches"] == []

    mismatched = compare_scenario_result(
        scenario_id,
        result,
        actual_investigation_status="Ready for Decision",
        actual_recommendation_action="Manual Review",
        state_evaluated=True,
    )
    assert mismatched["status"] == "review"
    assert mismatched["state_mismatches"] == [
        "investigation status (expected Awaiting Evidence, got Ready for Decision)",
        "recommendation action (expected Source Sync Recheck, got Manual Review)",
    ]


def test_missing_expected_recommendation_is_reported_after_an_agent_run():
    comparison = compare_scenario_result(
        "connector_timeout-no-evidence-no-claim",
        {"hypotheses": []},
        actual_investigation_status="Awaiting Evidence",
        actual_recommendation_action=None,
        state_evaluated=True,
    )
    assert comparison["state_mismatches"] == [
        "recommendation action (expected Source Sync Recheck, got no recommendation recorded)"
    ]


def test_coupon_over_transaction_demo_has_balanced_source_detail_and_review_expectation():
    scenarios = json.loads(
        (Path(__file__).parents[3] / "evals" / "scenarios.json").read_text()
    )
    scenario = next(
        row for row in scenarios if row["id"] == "discount-exceeds-transaction-total-coupon"
    )
    record = scenario["records"][0]
    detail = extract(
        {
            "lines": record["lines"],
            "discounts": record["discounts"],
            "tenders": [
                {
                    "tender_type": tender["type"],
                    "amount": tender["amount"],
                    "reference": tender.get("reference"),
                }
                for tender in record["tenders"]
            ],
        },
        1,
    )

    assert check(detail, Decimal(record["amount"]))["status"] == "Balanced"
    assert sum(Decimal(row["amount"]) for row in record["discounts"]) == Decimal("120.00")
    assert scenario["amount"] == "20.00"
    assert scenario_expectations(scenario["id"])["supported"] == [
        "Recorded discount total exceeds the transaction amount"
    ]
    assert scenario_expectations(scenario["id"])["recommendation_action"] == "Manual Review"
