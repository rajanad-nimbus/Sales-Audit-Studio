from types import SimpleNamespace

from apps.development.backfill_demo_agent_steps import (
    _fallback_summary,
    _has_structured_result,
    _needs_evidence_fallback,
    _needs_product_table_recheck,
    _needs_trace_enrichment,
)


def event(event_type, *, calls=None, result=None, summary=None):
    after_state = {}
    if calls is not None:
        after_state["tool_calls"] = calls
    if result is not None:
        after_state["result"] = result
    if summary is not None:
        after_state["summary"] = summary
    return SimpleNamespace(event_type=event_type, after_state=after_state)


def test_tool_calls_without_structured_result_need_fallback():
    events = [event("AGENT_RUN", calls=[{"name": "lookup"}])]

    assert not _has_structured_result(events[0])
    assert _needs_evidence_fallback(events)
    assert "tool calls were recorded" in _fallback_summary(events)


def test_structured_result_with_tool_calls_does_not_need_fallback():
    events = [event("AGENT_RUN", calls=[{"name": "lookup"}], result={"hypotheses": []})]

    assert _has_structured_result(events[0])
    assert not _needs_evidence_fallback(events)


def test_structured_result_without_tool_calls_needs_fallback():
    events = [event("SPECIALIST_AGENT_RUN", result={"findings": []})]

    assert _has_structured_result(events[0])
    assert _needs_evidence_fallback(events)
    assert "No model agent returned tool steps" in _fallback_summary(events)


def test_existing_fallback_prevents_duplicate_backfill():
    events = [event("AGENT_RUN"), event("AGENT_EVIDENCE_FALLBACK")]

    assert not _needs_evidence_fallback(events)


def test_existing_product_fallback_is_rechecked_when_it_skipped_product_table():
    events = [
        event("AGENT_RUN"),
        event(
            "AGENT_EVIDENCE_FALLBACK",
            calls=[{"tool": "list_transactions"}, {"tool": "lookup_ontology"}],
        ),
    ]

    assert _needs_product_table_recheck(events, {"SKU_NOT_FOUND"})
    assert _needs_evidence_fallback(events, {"SKU_NOT_FOUND"})
    assert "No cause finding was made." in _fallback_summary(
        events, product_table_recheck=True
    )


def test_product_fallback_with_product_lookup_is_idempotent():
    events = [
        event(
            "AGENT_EVIDENCE_FALLBACK",
            calls=[
                {
                    "tool": "list_transactions",
                    "status": "completed",
                    "records_returned": 0,
                    "input_summary": "Case store and business date; no additional filters",
                },
                {
                    "tool": "lookup_item_catalog",
                    "status": "not_applicable",
                    "input_summary": "Skipped: no scoped transaction records were returned.",
                },
            ],
        )
    ]

    assert not _needs_product_table_recheck(events, {"SKU_NOT_FOUND"})
    assert not _needs_evidence_fallback(events, {"SKU_NOT_FOUND"})


def test_product_fallback_with_catalog_facts_and_clear_summary_is_idempotent():
    events = [
        event(
            "AGENT_EVIDENCE_FALLBACK",
            summary="No cause finding was made. Product status and timing are shown below.",
            calls=[
                {
                    "tool": "lookup_item_catalog",
                    "status": "completed",
                    "records_returned": 1,
                    "input_summary": "Case store and business date; no additional filters",
                    "observation": {"items": [{"item_code": "SKU-1", "status": "active"}]},
                }
            ],
        )
    ]

    assert not _needs_product_table_recheck(events, {"SKU_NOT_FOUND"})
    assert not _needs_evidence_fallback(events, {"SKU_NOT_FOUND"})


def test_structured_saved_run_with_missing_outcome_counts_gets_trace_enrichment():
    events = [
        event(
            "AGENT_RUN",
            calls=[{"tool": "list_transactions", "status": "completed"}],
            result={"hypotheses": []},
        )
    ]

    assert _needs_trace_enrichment(events)
    assert _needs_evidence_fallback(events)
    assert "omitted one or more lookup inputs or result counts" in _fallback_summary(
        events, trace_enrichment=True
    )


def test_complete_fallback_makes_trace_enrichment_idempotent():
    events = [
        event(
            "AGENT_RUN",
            calls=[{"tool": "list_transactions", "status": "completed"}],
            result={"hypotheses": []},
        ),
        event(
            "AGENT_EVIDENCE_FALLBACK",
            calls=[
                {
                    "tool": "list_transactions",
                    "status": "completed",
                    "records_returned": 0,
                    "input_summary": "Case store and business date; no additional filters",
                }
            ],
        ),
    ]

    assert not _needs_trace_enrichment(events)
    assert not _needs_evidence_fallback(events)


def test_failed_and_not_applicable_steps_have_complete_outcomes_without_counts():
    events = [
        event(
            "AGENT_RUN",
            calls=[
                {"tool": "lookup_item_catalog", "status": "failed", "args": {}},
                {"tool": "list_transaction_details", "status": "not_applicable", "args": {}},
            ],
            result={"hypotheses": []},
        )
    ]

    assert not _needs_trace_enrichment(events)
