from apps.assistant.responses import answer_with_model_or_rules, rule_answer


def _case():
    return {
        "id": "case-1",
        "case_number": "CASE-1",
        "type": "Missing tender",
        "store": "S1",
        "status": "Open",
        "currency": "USD",
        "evidence_completeness": 0,
        "findings": [{"conclusion": "Tender detail is missing", "confidence": "Low"}],
        "recommendations": [
            {
                "disposition": "Awaiting Source Data",
                "action_class": "Source Sync Recheck",
                "workflow": "Await corrected or synchronized source data, then re-evaluate the finding",
                "financial_impact": "10.00",
                "status": "Proposed",
            }
        ],
        "policy": [],
        "ontology": None,
    }


def test_rule_assistant_does_not_tell_auditor_to_request_or_provide_evidence():
    context = {"selected_case": _case()}

    next_step = rule_answer("What should I do next?", context)["answer"].lower()
    assert "awaiting source data" in next_step
    assert "request evidence" not in next_step
    assert "request the receipt" not in next_step
    assert "automatic audit re-evaluates it when enabled" in next_step

    cause = rule_answer("Why is this tender finding open?", context)["answer"].lower()
    for answer in (next_step, cause):
        assert "request evidence" not in answer
        assert "request the receipt" not in answer
        assert "provide the missing evidence" not in answer
        assert "source data" in answer
        assert "unverified" in answer


def test_live_model_answer_falls_back_when_it_delegates_evidence_requests():
    safe = {
        "answer": "The case remains unverified until source data is synchronized.",
        "source": "rules",
    }

    for model_text in (
        "Request the receipt or linked payment evidence.",
        "Ask the store to provide the missing source records.",
        "Ask the store to resend the corrected POS transaction.",
        "Please obtain the evidence before deciding.",
    ):
        assert answer_with_model_or_rules(safe, model_text) is safe

    model_text = "The cause remains unverified until synchronized source data arrives."
    assert answer_with_model_or_rules(safe, model_text) == {
        "answer": model_text,
        "source": "llm",
    }


def test_policy_gate_does_not_expose_internal_request_evidence_outcome():
    case = _case()
    case["policy"] = [
        {"version": 3, "outcome": "RequestEvidence", "reasons": ["Required evidence incomplete"]}
    ]

    answer = rule_answer("What does the policy allow?", {"selected_case": case})["answer"]

    assert "Awaiting source data" in answer
    assert "RequestEvidence" not in answer
    assert "request evidence" not in answer.lower()
