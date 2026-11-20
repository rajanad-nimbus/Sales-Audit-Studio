"""Compare real demo agent outputs with the scenario's documented cause labels."""

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def scenario_labels():
    path = Path(__file__).parents[2] / "evals" / "scenarios.json"
    return {scenario["id"]: scenario for scenario in json.loads(path.read_text())}


def scenario_expectations(scenario_id):
    """Return the fixture's labeled expectations without inventing missing labels."""
    scenario = scenario_labels().get(scenario_id)
    if not scenario:
        return None
    return {
        "supported": scenario.get("expected_supported", []),
        "inconclusive": scenario.get("expected_inconclusive", []),
        "contradicted": scenario.get("expected_contradicted", []),
        "not_supported": scenario.get("expected_not_supported", []),
        "investigation_status": scenario.get("expected_investigation_status"),
        "recommendation_action": scenario.get("expected_recommendation_action"),
    }


def scenario_comparison_result(events):
    """Use the latest lead result, specialist findings, or deterministic fallback findings."""
    indexed = list(enumerate(events))
    latest_plan = max(
        (i for i, event in indexed if event.event_type == "SPECIALIST_ROUTING_PLAN"),
        default=-1,
    )
    current = [event for i, event in indexed if i > latest_plan]

    def valid_result(event):
        state = event.after_state if isinstance(event.after_state, dict) else {}
        result = state.get("result")
        return (
            result
            if isinstance(result, dict) and isinstance(result.get("hypotheses"), list)
            else None
        )

    for event in reversed(current):
        if event.event_type == "AGENT_RUN":
            result = valid_result(event)
            if result is not None:
                return result, "investigation_agent"

    specialist_results = [
        result
        for event in current
        if event.event_type == "SPECIALIST_AGENT_RUN"
        and (result := valid_result(event)) is not None
    ]
    fallback_result = next(
        (
            result
            for event in reversed(current)
            if event.event_type == "AGENT_EVIDENCE_FALLBACK"
            and (result := valid_result(event)) is not None
        ),
        None,
    )
    specialist_findings = [
        hypothesis
        for result in specialist_results
        for hypothesis in result.get("hypotheses", [])
        if isinstance(hypothesis, dict)
    ]
    fallback_findings = (
        [
            hypothesis
            for hypothesis in fallback_result.get("hypotheses", [])
            if isinstance(hypothesis, dict)
        ]
        if fallback_result
        else []
    )
    if specialist_findings and fallback_findings:
        return {
            "summary": "Combined specialist and deterministic evidence fallback findings.",
            "hypotheses": [*specialist_findings, *fallback_findings],
        }, "combined"
    if fallback_findings:
        return fallback_result, "evidence_fallback"
    if specialist_results:
        return {
            "summary": "Combined specialist findings; the lead investigation agent returned no structured result.",
            "hypotheses": specialist_findings,
        }, "specialist"
    if fallback_result is not None:
        return fallback_result, "evidence_fallback"
    return None, None


def scenario_run_diagnostics(events):
    """Summarize the latest lead run without exposing prompts or raw tool arguments."""
    indexed = list(enumerate(events))
    fallback_run_count = sum(event.event_type == "AGENT_EVIDENCE_FALLBACK" for event in events)
    latest_plan = max(
        (i for i, event in indexed if event.event_type == "SPECIALIST_ROUTING_PLAN"),
        default=-1,
    )
    run = next(
        (
            event
            for i, event in reversed(indexed)
            if i > latest_plan and event.event_type == "AGENT_RUN"
        ),
        None,
    )
    if run is None:
        return {
            # Evidence checks can do useful work without invoking the lead model.
            # Keep that distinct from a model run that failed to return a result.
            "outcome": "evidence_checks_only" if fallback_run_count else "not_run",
            "error_type": None,
            "tool_call_count": 0,
            "fallback_run_count": fallback_run_count,
        }
    state = run.after_state if isinstance(run.after_state, dict) else {}
    trace = state.get("trace") if isinstance(state.get("trace"), dict) else state
    result = state.get("result")
    tool_calls = trace.get("tool_calls")
    return {
        "outcome": "structured_result" if isinstance(result, dict) else "no_structured_result",
        "error_type": trace.get("error")
        if trace.get("error") in {"ResultError", "TimeoutError", "SDK unavailable"}
        else "Other error"
        if trace.get("error")
        else None,
        "tool_call_count": len(tool_calls) if isinstance(tool_calls, list) else 0,
        "fallback_run_count": fallback_run_count,
    }


def compare_scenario_result(
    scenario_id,
    result,
    *,
    actual_investigation_status: str | None = None,
    actual_recommendation_action: str | None = None,
    state_evaluated: bool = False,
):
    scenario = scenario_labels().get(scenario_id)
    if (
        not scenario
        or not isinstance(result, dict)
        or not isinstance(result.get("hypotheses"), list)
    ):
        return {
            "status": "not_evaluated",
            "unsupported_claims": [],
            "unlabeled_supported_claims": [],
            "missing_expected": [],
            "unassessed_expected": [],
            "verdict_mismatches": [],
            "state_mismatches": [],
        }

    actual: dict[str, set[str]] = {}
    for hypothesis in result["hypotheses"]:
        if not isinstance(hypothesis, dict):
            continue
        cause = hypothesis.get("cause")
        verdict = hypothesis.get("verdict")
        if isinstance(cause, str) and isinstance(verdict, str):
            actual.setdefault(cause, set()).add(verdict)

    expected_by_verdict = {
        verdict: set(scenario.get(f"expected_{verdict}", []))
        for verdict in ("supported", "inconclusive", "contradicted", "not_supported")
    }
    labeled_causes = set().union(*expected_by_verdict.values())
    unlabeled_supported = sorted(
        cause
        for cause, verdicts in actual.items()
        if "supported" in verdicts and cause not in labeled_causes
    )
    unsupported = sorted(
        cause
        for verdict in ("inconclusive", "contradicted", "not_supported")
        for cause in expected_by_verdict[verdict]
        if "supported" in actual.get(cause, set())
    )
    missing = sorted(
        cause
        for cause in expected_by_verdict["supported"]
        if "supported" not in actual.get(cause, set())
    )
    unassessed = sorted(
        cause
        for verdict in ("inconclusive", "contradicted")
        for cause in expected_by_verdict[verdict]
        if not actual.get(cause)
    )
    verdict_mismatches = sorted(
        f"{cause} (expected {verdict}, got {', '.join(sorted(actual_verdicts))})"
        for verdict in ("supported", "inconclusive", "contradicted")
        for cause in expected_by_verdict[verdict]
        if (actual_verdicts := actual.get(cause, set()))
        and (verdict not in actual_verdicts or len(actual_verdicts) > 1)
    )
    state_mismatches = []
    if state_evaluated:
        expected_status = scenario.get("expected_investigation_status")
        if expected_status and actual_investigation_status != expected_status:
            actual = actual_investigation_status or "no investigation status recorded"
            state_mismatches.append(
                f"investigation status (expected {expected_status}, got {actual})"
            )
        expected_action = scenario.get("expected_recommendation_action")
        if expected_action and actual_recommendation_action != expected_action:
            actual = actual_recommendation_action or "no recommendation recorded"
            state_mismatches.append(
                f"recommendation action (expected {expected_action}, got {actual})"
            )
    review_needed = bool(
        unsupported
        or unlabeled_supported
        or missing
        or unassessed
        or verdict_mismatches
        or state_mismatches
    )
    return {
        "status": "review" if review_needed else "no_disagreement_found",
        "unsupported_claims": unsupported,
        "unlabeled_supported_claims": unlabeled_supported,
        "missing_expected": missing,
        "unassessed_expected": unassessed,
        "verdict_mismatches": verdict_mismatches,
        "state_mismatches": state_mismatches,
    }
