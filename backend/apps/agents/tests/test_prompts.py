"""Prompts are configurable templates: no business wording, limit or model is fixed in the code that sends them."""

from pathlib import Path

import pytest
from apps.agents import agent_settings, prompts, specialists
from fastapi import HTTPException

AGENTS = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _reset():
    prompts.configure(agent_settings.defaults())
    prompts.set_active({})
    yield
    prompts.configure(agent_settings.defaults())
    prompts.set_active({})


def test_defaults_render_with_every_placeholder_filled():
    for name, spec in prompts.PROMPTS.items():
        values = {f: f"<{f}>" for f in spec.fields}
        text = prompts.render(name, **values)
        assert "{" not in text.replace("{{", "") or name == "assistant_system", name


def test_style_settings_change_the_rendered_prompt():
    s = agent_settings.defaults() | {
        "organization_name": "Acme",
        "audit_domain": "grocery audit",
        "reviewer_audience": "controller",
        "rationale_word_limit": 20,
        "summary_max_sentences": 2,
    }
    prompts.configure(s)
    text = prompts.render("investigator_system")
    assert "Acme Investigation agent for grocery audit" in text
    assert "20 words max" in text and "2 short sentences" in text and "controller" in text
    spec = prompts.conclude_spec()["input_schema"]["properties"]
    assert "2 sentences for a controller" in spec["summary"]["description"]
    assert "20 words" in spec["hypotheses"]["items"]["properties"]["reasoning"]["description"]


def test_configured_rule_specialist_compares_line_discounts_with_the_same_item():
    text = prompts.render("specialist.configured_transaction_rule")
    assert "sum of discounts explicitly assigned to each item line" in text
    assert "that same line's recorded gross item amount" in text
    assert "A discount amount alone does not establish promotion eligibility" in text


def test_transaction_integrity_specialist_uses_store_local_intake_date_for_future_dates():
    text = prompts.render("specialist.pos_transaction_integrity")

    assert "FUTURE_DATED_TRANSACTION" in text
    assert "store_local_intake_date" in text
    assert "not the current review date" in text
    assert "do not change the date or Store timezone yourself" in text


def test_specialists_do_not_delegate_missing_evidence_requests_to_auditors():
    names = (
        "specialist.item_master",
        "specialist.returns_refunds",
        "specialist.tender_store_operations",
        "specialist.configured_transaction_rule",
        "specialist.pos_transaction_integrity",
    )
    for name in names:
        text = prompts.render(name).lower()
        assert "do not ask the auditor to request evidence" in text
        assert "request the receipt" not in text
        assert "request source receipt/payment evidence" not in text
        assert "request the original sale source evidence" not in text


def test_chat_assistant_describes_source_gaps_without_delegating_evidence_requests():
    text = prompts.render("assistant_system", persona="", context="").lower()
    assert "do not ask the user to request or obtain missing evidence" in text
    assert "never imply a request was sent" in text


def test_active_version_replaces_default_and_clearing_restores_it():
    prompts.set_active({"narration_system": "Be brief for {reviewer_audience}."})
    assert prompts.render("narration_system") == "Be brief for finance reviewer."
    prompts.set_active({})
    assert "concise" in prompts.render("narration_system")


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("nope", "x"),
        ("narration_system", "  "),
        ("narration_system", "hi {unknown}"),
        ("narration_system", "hi {unbalanced"),
        ("narration", "no case values"),
        ("assistant_system", "no context"),
        ("narration_system", "x" * 9000),
    ],
)
def test_invalid_text_rejected(name, text):
    with pytest.raises(ValueError):
        prompts.validate_text(name, text)


def test_text_and_limit_settings_validated():
    for bad in (
        {"organization_name": "a{b}"},
        {"audit_domain": ""},
        {"rationale_word_limit": 0},
        {"chat_history_turns": 99},
    ):
        with pytest.raises(HTTPException):
            agent_settings.validate(bad)
    assert agent_settings.validate({"organization_name": " Acme "}) == {"organization_name": "Acme"}


def test_catalog_lists_prompts_and_specialists():
    names = {c["name"] for c in prompts.catalog()}
    assert {"investigator_system", "assistant_system", "narration"} <= names
    assert any(n.startswith("specialist.") for n in names)


def test_no_business_wording_hardcoded_in_prompt_senders():
    """The organization, domain and audience come from settings; limits are not typed into code that builds prompts."""
    for fname in ("investigator.py", "llm.py", "specialists.py"):
        src = (AGENTS / fname).read_text()
        for phrase in (
            "Nimbus Investigation",
            "Nimbus Assistant",
            "retail sales",
            "retail finance",
            "finance reviewer",
        ):
            assert phrase not in src, (fname, phrase)
        for limit in (
            "words max",
            "2-3 sentences",
            "Under 150 words",
            "history[-10:]",
            "Write 2 sentences",
        ):
            assert limit not in src, (fname, limit)


def test_each_prompt_is_one_yaml_file_and_code_holds_no_wording():
    files = {f.stem for f in prompts.PROMPT_DIR.glob("*.yaml")}
    assert files == set(prompts.PROMPTS)
    assert {f"specialist.{s.key}" for s in specialists.SPECIALISTS} <= files
    for s in specialists.SPECIALISTS:
        assert s.instructions == prompts.PROMPTS[f"specialist.{s.key}"].default
    assert {"lead_synthesis", "investigator_ontology", "deferred_review_header"} <= files
    assert any(f.startswith("assistant_persona.") for f in files)
    for fname, phrase in (
        ("specialists.py", "Trace POS/OMS"),
        ("llm.py", "emphasise"),
        ("investigator.py", "Approved enterprise ontology"),
        ("investigation_service.py", "Synthesize the read-only"),
        ("specialists.py", "Required scenario co-reviews"),
    ):
        assert phrase not in (AGENTS / fname).read_text(), (fname, phrase)
