import pytest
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


# ---- dynamic follow-up questions ---------------------------------------------------------------------

from apps.assistant.responses import (  # noqa: E402
    FOLLOWUP_MAX_CHARS,
    pick_followups,
    split_followups,
)


def test_followups_are_split_from_the_answer_and_the_tag_removed():
    text, questions = split_followups(
        "**Answer.**\n\n- fact\n\n[[followups]] What is the exposure? | Who owns it? | Is the SLA at risk?"
    )
    assert text == "**Answer.**\n\n- fact"
    assert questions == ["What is the exposure?", "Who owns it?", "Is the SLA at risk?"]


@pytest.mark.parametrize(
    "tail",
    [
        "[[followups]] - One question?\n- Two questions?",
        "[[Follow-ups]] 1. One question? | 2) Two questions?",
        "[[followup]] \"One question?\" | 'Two questions?'",
    ],
)
def test_followup_formats_are_tolerated(tail):
    _, questions = split_followups(f"Answer.\n{tail}")
    assert questions == ["One question?", "Two questions?"]


@pytest.mark.parametrize(
    "tail",
    ["[[followups]]", "[[followups]] |  | ", "[[followups", "[[followups]] [[followups]] x?"],
)
def test_unusable_followups_never_leak_into_the_answer(tail):
    text, questions = split_followups(f"The answer.\n{tail}")
    assert text == "The answer."
    assert "[[" not in "".join(questions)


def test_duplicates_and_overlong_questions_are_dropped():
    _, questions = split_followups(
        "A.\n[[followups]] Same? | same? | " + "x" * (FOLLOWUP_MAX_CHARS + 1) + " | Different?"
    )
    assert questions == ["Same?", "Different?"]


def test_text_without_a_tag_is_unchanged():
    assert split_followups("  Just an answer.  ") == ("Just an answer.", [])


def test_followups_never_repeat_what_the_user_already_asked():
    picked = pick_followups(
        ["What is the exposure?", "Who owns it?"],
        ["what is the exposure"],
        ["What should I do next?", "Give me a summary"],
    )
    assert picked == ["Who owns it?", "What should I do next?", "Give me a summary"]


def test_followups_are_capped_at_three_and_topped_up_from_the_fallback():
    assert len(pick_followups(["a?", "b?", "c?", "d?"], [], ["e?"])) == 3
    assert pick_followups(["a?"], [], ["b?", "c?", "d?"]) == ["a?", "b?", "c?"]


def test_model_followups_replace_the_fixed_ones_and_are_stripped_from_the_answer():
    base = {"answer": "rules", "source": "rules", "sources": [], "followups": ["Fixed one?"]}
    out = answer_with_model_or_rules(
        base, "**Direct.**\n[[followups]] Why the gap? | Which store?", ["hello"]
    )
    assert out["source"] == "llm" and out["answer"] == "**Direct.**"
    assert out["followups"][:2] == ["Why the gap?", "Which store?"]


def test_a_reply_without_followups_keeps_the_fixed_suggestions():
    base = {
        "answer": "r",
        "source": "rules",
        "sources": [],
        "followups": ["Fixed one?", "Fixed two?"],
    }
    out = answer_with_model_or_rules(base, "Plain model answer.")
    assert out["followups"][:2] == ["Fixed one?", "Fixed two?"]
    assert len(out["followups"]) == 3


def test_rejected_model_text_still_strips_nothing_into_the_rule_answer():
    base = {"answer": "r", "source": "rules", "sources": [], "followups": ["Fixed?"]}
    out = answer_with_model_or_rules(base, "Request the receipt.\n[[followups]] Anything else?", [])
    assert out["source"] == "rules" and out["answer"] == "r"
    assert out["followups"][0] == "Fixed?"
