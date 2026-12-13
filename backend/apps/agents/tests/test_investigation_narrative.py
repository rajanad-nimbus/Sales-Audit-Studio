"""Optional investigation narrative generation falls back without changing audit provenance."""

import asyncio
from types import SimpleNamespace

import pytest
from apps.agents import investigation_service


def test_successful_agent_narrative_is_audited_without_llm_fallback(monkeypatch):
    calls = []
    specialist_text = "Specialist: Payment and processor settlement [Completed]"
    evidence_steps = [{"tool": "list_transactions", "status": "completed", "records_returned": 2}]

    async def evidence_fallback(db, case, exceptions, enabled_tools=None):
        calls.append(("evidence_fallback", db, case, exceptions, enabled_tools))
        return evidence_steps

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": ["list_transactions"]}

    async def run_agent(*_args, **kwargs):
        calls.append(("agent", kwargs))
        return {"result": {"summary": "Grounded finding"}, "trace": {"tool_calls": []}}

    async def unexpected_fallback(*_args):
        raise AssertionError("successful agent output should not invoke the fallback")

    def render(_result):
        return "Rendered grounded finding"

    def audit(*args, **kwargs):
        calls.append(("audit", args, kwargs))

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def specialist_plan(*_args, **_kwargs):
        return {
            "reports": [
                {
                    "specialist": "payments",
                    "label": "Payment and processor settlement",
                    "exception_types": ["UNMATCHED_SALE"],
                    "status": "Completed",
                    "result": {
                        "summary": "Capture evidence checked.",
                        "hypotheses": [
                            {
                                "cause": "Processor delay",
                                "verdict": "supported",
                                "cited_ids": ["processor-1"],
                                "reasoning": "Processor reports a pending capture.",
                            }
                        ],
                    },
                    "trace": {"tool_calls": []},
                }
            ],
            "deferred_exception_types": [],
            "budgeted_cost_usd": 0.15,
        }

    def render_specialists(_plan):
        return specialist_text

    run_context = {}

    from apps.agents import specialists

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr(investigation_service.investigator, "run", run_agent)
    monkeypatch.setattr(investigation_service.investigator, "render", render)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_fallback)
    monkeypatch.setattr(investigation_service.nimbus, "audit", audit)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(specialists, "investigate_for_case", specialist_plan)
    monkeypatch.setattr(specialists, "render_reports", render_specialists)

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-1", total_exception_amount=12),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            True,
            {"source": "test", "ontology": "v1"},
            {
                "label": "Unmatched Sale",
                "known_causes": ["missing tender"],
                "evidence": ["POS journal"],
            },
            agent_run_id="fixed-agent-run-id",
            agent_run_recorded=run_context,
        )

    assert asyncio.run(run()) == f"Rendered grounded finding\n\n{specialist_text}"
    assert run_context["evidence_findings"] == [
        {
            "cause": "Processor delay",
            "verdict": "supported",
            "cited_ids": ["processor-1"],
            "reasoning": "Processor reports a pending capture.",
            "producer": "specialist:payments",
            "model": "test-model",
        }
    ]
    agent_call = next(call for call in calls if call[0] == "agent")
    assert agent_call[1]["model"] == "test-model"
    assert agent_call[1]["max_cost_usd"] == 0.35
    assert agent_call[1]["trusted_evidence_ids"] == {"processor-1"}
    assert "Payment and processor settlement" in agent_call[1]["specialist_instructions"]
    audit_events = [call[1][1] for call in calls if call[0] == "audit"]
    assert audit_events == [
        "SPECIALIST_ROUTING_PLAN",
        "SPECIALIST_AGENT_RUN",
        "AGENT_RUN",
        "AGENT_EVIDENCE_FALLBACK",
    ]
    fallback_call = next(call for call in calls if call[0] == "evidence_fallback")
    assert fallback_call[1] is None
    assert fallback_call[3][0].exception_type == "UNMATCHED_SALE"
    assert fallback_call[4] == ["list_transactions"]
    fallback_audit = next(
        call for call in calls if call[0] == "audit" and call[1][1] == "AGENT_EVIDENCE_FALLBACK"
    )
    assert fallback_audit[2]["after"]["trace"]["tool_calls"] == evidence_steps
    run_audit = next(call for call in calls if call[0] == "audit" and call[1][1] == "AGENT_RUN")
    assert run_audit[2]["after"]["ontology_context"] == {
        "source": "test",
        "ontology": "v1",
    }
    assert run_audit[2]["after"]["agent_run_id"] == "fixed-agent-run-id"
    assert run_audit[2]["event_id"] == "fixed-agent-run-id"
    assert run_context["recorded"] is True
    assert run_context["evidence_findings"][0]["cause"] == "Processor delay"


def test_specialist_no_result_is_audited_with_its_check_outcomes(monkeypatch):
    audits = []
    specialist_trace = {
        "tool_calls": [{"tool": "list_transactions", "status": "completed", "records_returned": 0}]
    }

    async def load_settings(_db):
        return {
            "investigator_enabled": True,
            "model": "test-model",
            "tools": ["list_transactions"],
        }

    async def specialist_plan(*_args, **_kwargs):
        return {
            "reports": [
                {
                    "specialist": "payments",
                    "label": "Payment and processor settlement",
                    "exception_types": ["UNMATCHED_SALE"],
                    "status": "Agent returned no grounded result",
                    "result": None,
                    "trace": specialist_trace,
                }
            ],
            "deferred_exception_types": [],
            "budgeted_cost_usd": 0.1,
        }

    async def run_agent(*_args, **_kwargs):
        return {
            "result": {"summary": "Lead reviewed the available checks."},
            "trace": {"tool_calls": []},
        }

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", specialist_plan)
    monkeypatch.setattr(
        "apps.agents.specialists.render_reports",
        lambda plan: "Specialist: Payment and processor settlement [Agent returned no grounded result]",
    )
    monkeypatch.setattr(investigation_service.investigator, "run", run_agent)
    monkeypatch.setattr(
        investigation_service.investigator, "render", lambda _result: "Lead summary"
    )
    monkeypatch.setattr(investigation_service.llm, "narrate", lambda *_args: None)
    monkeypatch.setattr(
        investigation_service.nimbus, "audit", lambda *args, **kwargs: audits.append((args, kwargs))
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-no-specialist-result", total_exception_amount=12),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Unmatched Sale", "known_causes": [], "evidence": []},
        )

    assert asyncio.run(run()) == (
        "Lead summary\n\n"
        "Specialist: Payment and processor settlement [Agent returned no grounded result]"
    )
    specialist_event = next(entry for entry in audits if entry[0][1] == "SPECIALIST_AGENT_RUN")
    assert specialist_event[0][5] == (
        "Payment and processor settlement review: Agent returned no grounded result"
    )
    assert specialist_event[1]["after"]["status"] == "Agent returned no grounded result"
    assert specialist_event[1]["after"]["trace"] == specialist_trace
    assert specialist_event[1]["after"]["result"] is None


def test_evidence_fallback_runs_scoped_read_only_tools_for_bank_variance(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, args):
        calls.append((name, args))
        return {"rows": [{"id": "evidence-1"}]}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-1"),
            [SimpleNamespace(exception_type="BANK_VARIANCE")],
        )
    )

    assert [name for name, _ in calls] == [
        "list_transactions",
        "get_store_day_totals",
        "list_control_manifests",
        "list_register_events",
        "lookup_ontology",
        "list_bank_settlement_records",
    ]
    assert steps == [
        {
            "tool": "list_transactions",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "list_transaction_details",
            "input_summary": "Skipped: no scoped transaction records were returned.",
            "status": "not_applicable",
            "reason": "No scoped transaction records were returned.",
        },
        {
            "tool": "get_store_day_totals",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "list_control_manifests",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "list_register_events",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "lookup_ontology",
            "input_summary": "Case store and business date; Term: BANK_VARIANCE",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "list_bank_settlement_records",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
    ]
    assert dict(calls)["lookup_ontology"] == {"term": "BANK_VARIANCE"}


def test_evidence_fallback_retrieves_current_rule_context_for_unmapped_code(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, args):
        calls.append(name)
        if name == "list_transactions":
            return {"transactions": []}
        return {"findings": []}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-1"),
            [SimpleNamespace(exception_type="HIGH_VALUE_ORDER")],
        )
    )

    assert "list_configured_transaction_rule_context" in calls
    assert any(step["tool"] == "list_configured_transaction_rule_context" for step in steps)


def test_evidence_fallback_checks_register_and_cashier_references(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "list_transactions":
            self.seen_transaction_ids.add("transaction-1")
            return {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "source_record_id": "source-1",
                        "source_system": "POS",
                        "register_id": "REG-MISSING",
                        "private_payload": "do not persist",
                    }
                ]
            }
        if name == "lookup_register_cashier_references":
            return {
                "reference_scope": "current references",
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "register": {
                            "code": "REG-MISSING",
                            "status": "not_found",
                            "reference_id": None,
                            "private_payload": "do not persist",
                        },
                        "cashier": {"code": "CASHIER-1", "status": "not_configured"},
                    }
                ],
                "private_payload": "do not persist",
            }
        return {"rows": []}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-1"),
            [SimpleNamespace(exception_type="REGISTER_NOT_FOUND", id=None)],
        )
    )

    assert "lookup_register_cashier_references" in [name for name, _ in calls]
    lookup_step = next(
        step for step in steps if step["tool"] == "lookup_register_cashier_references"
    )
    assert lookup_step["observation"]["transactions"][0]["register"] == {
        "code": "REG-MISSING",
        "status": "not_found",
    }
    assert "private_payload" not in str(steps)


def test_evidence_fallback_checks_store_reference_and_original_store_code(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class QueryResult:
        def scalars(self):
            return self

        def all(self):
            return ["transaction-1"]

    class Database:
        def begin_nested(self):
            return Savepoint()

        async def execute(self, *_args):
            return QueryResult()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "list_transactions":
            self.seen_transaction_ids.add("transaction-1")
            return {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "source_record_id": "source-1",
                        "source_system": "POS",
                    }
                ]
            }
        if name == "lookup_store_references":
            return {
                "reference_scope": "current Store references",
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "store_id": "DEMO-CASE-SCOPE",
                        "source_store_id": "STORE-UNKNOWN",
                        "source_record_id": "source-1",
                        "status": "not_found",
                    }
                ],
            }
        if name == "get_source_record":
            return {
                "source_record_id": "source-1",
                "source_system": "POS",
                "status": "Processed",
                "payload": '{"store_id":"STORE-UNKNOWN"}',
            }
        return {}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-1"),
            [SimpleNamespace(exception_type="STORE_NOT_FOUND", id="store-error-1")],
        )
    )

    assert "lookup_store_references" in [name for name, _ in calls]
    assert "get_source_record" in [name for name, _ in calls]
    lookup = next(step for step in steps if step["tool"] == "lookup_store_references")
    assert lookup["observation"]["transactions"][0]["source_store_id"] == "STORE-UNKNOWN"
    source = next(
        step
        for step in steps
        if step["tool"] == "get_source_record" and step["status"] == "completed"
    )
    assert source["observation"]["source_context"]["store_id"] == "STORE-UNKNOWN"


def test_future_date_fallback_checks_and_persists_synced_store_timezone(monkeypatch):
    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, _args):
        calls.append(name)
        if name == "list_transactions":
            self.seen_transaction_ids.add("transaction-future")
            return {
                "transactions": [
                    {
                        "transaction_id": "transaction-future",
                        "source_record_id": "source-future",
                        "source_system": "POS",
                    }
                ]
            }
        if name == "lookup_store_references":
            return {
                "transactions": [
                    {
                        "transaction_id": "transaction-future",
                        "source_record_id": "source-future",
                        "status": "active",
                        "reference_id": "store-ref-1",
                        "business_date": "2026-10-02",
                        "processing_timestamp": "2026-10-01T10:00:00+00:00",
                        "iana_timezone": "America/Los_Angeles",
                        "timezone_state": "valid",
                        "store_local_intake_date": "2026-10-01",
                    }
                ]
            }
        return {}

    from apps.agents.agent_tools import EvidenceTools

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-future-date"),
            [SimpleNamespace(exception_type="FUTURE_DATED_TRANSACTION", id="future-error")],
        )
    )

    assert calls == ["list_transactions", "lookup_store_references"]
    lookup = next(step for step in steps if step["tool"] == "lookup_store_references")
    assert lookup["observation"]["transactions"][0] == {
        "transaction_id": "transaction-future",
        "source_record_id": "source-future",
        "status": "active",
        "reference_id": "store-ref-1",
        "business_date": "2026-10-02",
        "processing_timestamp": "2026-10-01T10:00:00+00:00",
        "iana_timezone": "America/Los_Angeles",
        "timezone_state": "valid",
        "store_local_intake_date": "2026-10-01",
    }
    finding = investigation_service._future_date_fallback_findings(
        steps, {"FUTURE_DATED_TRANSACTION"}
    )[0]
    assert finding["verdict"] == "supported"
    assert finding["cited_ids"] == ["transaction-future", "source-future", "store-ref-1"]
    assert "2026-10-02" in finding["reasoning"]
    assert "2026-10-01" in finding["reasoning"]


def test_future_date_fallback_keeps_missing_timezone_unverified():
    findings = investigation_service._future_date_fallback_findings(
        [
            {
                "tool": "lookup_store_references",
                "status": "completed",
                "observation": {
                    "transactions": [
                        {
                            "transaction_id": "transaction-future",
                            "source_record_id": "source-future",
                            "status": "active",
                            "business_date": "2026-10-02",
                            "timezone_state": "missing",
                        }
                    ]
                },
            }
        ],
        {"FUTURE_DATED_TRANSACTION"},
    )

    assert len(findings) == 1
    assert findings[0]["cause"] == "Store-local future-date check is unverified"
    assert findings[0]["verdict"] == "inconclusive"
    assert "2026-10-02" in findings[0]["reasoning"]
    assert "unavailable (Store-local intake date)" in findings[0]["reasoning"]


def test_register_reference_fallback_distinguishes_absence_from_mapping_error():
    steps = [
        {
            "tool": "list_transactions",
            "status": "completed",
            "observation": {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "source_record_id": "source-1",
                        "source_system": "POS",
                    }
                ]
            },
        },
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": {
                "source_record_id": "source-1",
                "source_context": {"register_id": "REG-MISSING"},
            },
        },
        {
            "tool": "lookup_register_cashier_references",
            "status": "completed",
            "observation": {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "register": {"code": "REG-MISSING", "status": "not_found"},
                    }
                ]
            },
        },
    ]

    findings = investigation_service._register_cashier_fallback_findings(
        steps, {"REGISTER_NOT_FOUND"}
    )
    by_cause = {finding["cause"]: finding for finding in findings}

    assert (
        by_cause[
            "The POS record contains a register ID not present in the active Register references"
        ]["verdict"]
        == "supported"
    )
    assert by_cause["The POS register mapping is incorrect"]["verdict"] == "inconclusive"
    assert by_cause[
        "The POS record contains a register ID not present in the active Register references"
    ]["cited_ids"] == ["source-1", "transaction-1"]


def test_store_reference_fallback_reports_source_code_and_keeps_mapping_uncertain():
    steps = [
        {
            "tool": "lookup_store_references",
            "status": "completed",
            "observation": {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "store_id": "DEMO-CASE-SCOPE",
                        "source_store_id": "STORE-UNKNOWN",
                        "source_record_id": "source-1",
                        "status": "not_found",
                    }
                ]
            },
        }
    ]

    findings = investigation_service._store_reference_fallback_findings(steps, {"STORE_NOT_FOUND"})
    by_cause = {finding["cause"]: finding for finding in findings}

    assert (
        by_cause["The POS store code is not present in the maintained Store references"]["verdict"]
        == "supported"
    )
    assert by_cause["The source store mapping is incorrect"]["verdict"] == "inconclusive"
    assert by_cause["The POS store code is not present in the maintained Store references"][
        "cited_ids"
    ] == ["source-1", "transaction-1"]
    assert all("STORE-UNKNOWN" in finding["reasoning"] for finding in findings)


def test_store_reference_fallback_does_not_infer_from_case_scope_or_unconfigured_catalog():
    steps = [
        {
            "tool": "lookup_store_references",
            "status": "completed",
            "observation": {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "store_id": "DEMO-CASE-SCOPE",
                        "source_store_id": None,
                        "source_record_id": "source-1",
                        "status": "not_found",
                    },
                    {
                        "transaction_id": "transaction-2",
                        "store_id": "S2",
                        "source_store_id": "S2",
                        "source_record_id": "source-2",
                        "status": "not_configured",
                    },
                ]
            },
        }
    ]

    findings = investigation_service._store_reference_fallback_findings(steps, {"STORE_NOT_FOUND"})
    by_cause = {finding["cause"]: finding for finding in findings}

    assert (
        by_cause["The POS Store code is unavailable in the original source record"]["verdict"]
        == "inconclusive"
    )
    assert (
        "DEMO-CASE-SCOPE"
        not in by_cause["The POS Store code is unavailable in the original source record"][
            "reasoning"
        ]
    )
    assert by_cause["The Store reference catalog is not configured"]["verdict"] == "inconclusive"


def test_evidence_fallback_checks_product_table_for_item_not_found(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "list_transactions":
            self.seen_transaction_ids.add("transaction-1")
        if name == "lookup_item_catalog":
            return {
                "catalog_status": "applied_snapshot",
                "catalog_source": "Synthetic demo catalog",
                "catalog_revision": 8,
                "effective_date_support": "not_recorded",
                "items": [
                    {
                        "item_code": "SKU-LATE",
                        "status": "active",
                        "name": "Catalog item added after detection",
                        "updated_at": "2026-10-02T10:00:00+00:00",
                        "updated_after_case_detection": True,
                        "effective_date_support": "not_recorded",
                        "catalog_reference_id": "product-ref-1",
                        "private_payload": "must not be persisted",
                    }
                ],
            }
        return {"rows": [{"id": "evidence-1"}]}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-item-not-found"),
            [SimpleNamespace(exception_type="SKU_NOT_FOUND")],
        )
    )

    assert "lookup_item_catalog" in [name for name, _ in calls]
    catalog_step = next(step for step in steps if step["tool"] == "lookup_item_catalog")
    assert catalog_step == {
        "tool": "lookup_item_catalog",
        "input_summary": "Case store and business date; no additional filters",
        "status": "completed",
        "records_returned": 1,
        "observation": {
            "catalog_status": "applied_snapshot",
            "catalog_source": "Synthetic demo catalog",
            "catalog_revision": 8,
            "effective_date_support": "not_recorded",
            "items": [
                {
                    "item_code": "SKU-LATE",
                    "status": "active",
                    "name": "Catalog item added after detection",
                    "updated_at": "2026-10-02T10:00:00+00:00",
                    "updated_after_case_detection": True,
                    "effective_date_support": "not_recorded",
                    "catalog_reference_id": "product-ref-1",
                }
            ],
        },
    }
    assert "private_payload" not in str(catalog_step)


@pytest.mark.parametrize("normalized_code", ["", "CANONICAL-SKU"])
def test_product_fallback_reads_only_linked_pos_payload_for_product_finding(
    monkeypatch, normalized_code
):
    import json
    from types import SimpleNamespace

    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class ScalarRows:
        def all(self):
            return ["linked-transaction"]

    class QueryResult:
        def scalars(self):
            return ScalarRows()

    class Database:
        def begin_nested(self):
            return Savepoint()

        async def execute(self, _query):
            return QueryResult()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "list_transactions":
            self.seen_transaction_ids.update({"linked-transaction", "same-day-unlinked"})
            return {
                "transactions": [
                    {
                        "transaction_id": "linked-transaction",
                        "source_record_id": "source-linked",
                        "source_system": "POS",
                    },
                    {
                        "transaction_id": "same-day-unlinked",
                        "source_record_id": "source-unlinked",
                        "source_system": "POS",
                    },
                ],
                "truncated": False,
            }
        if name == "list_transaction_details":
            return {
                "transactions": ["linked-transaction", "same-day-unlinked"],
                "lines": [
                    {
                        "transaction_id": "linked-transaction",
                        "line_no": 1,
                        "item_code": normalized_code,
                    },
                    {"transaction_id": "same-day-unlinked", "line_no": 1, "item_code": ""},
                ],
            }
        if name == "get_source_record":
            assert args == {"source_record_id": "source-linked"}
            return {
                "source_record_id": "source-linked",
                "source_system": "POS",
                "status": "Processed",
                "payload": json.dumps(
                    {
                        "receipt_id": "receipt-1",
                        "item_code": "POS-SKU-17",
                        "item_status": "NOT_FOR_SALE",
                        "item_status_effect": "Product code omitted from the normalized transaction",
                        "customer_email": "private@example.test",
                    }
                ),
                "truncated": False,
            }
        if name == "lookup_item_catalog":
            if normalized_code:
                return {
                    "catalog_status": "applied_snapshot",
                    "catalog_source": "Synthetic demo catalog",
                    "catalog_revision": 8,
                    "effective_date_support": "not_recorded",
                    "items": [
                        {
                            "item_code": normalized_code,
                            "status": "not_found_in_applied_snapshot",
                            "catalog_snapshot_id": "snapshot-8",
                        }
                    ],
                }
            return {
                "catalog_status": "not_queried_no_nonblank_item_codes",
                "catalog_source": "Synthetic demo catalog",
                "catalog_revision": None,
                "effective_date_support": "not_recorded",
                "items": [],
            }
        return {"rows": []}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-1", store_id="S1", business_date="2026-10-01"),
            [SimpleNamespace(id="exception-1", exception_type="SKU_NOT_FOUND")],
        )
    )

    assert [name for name, _args in calls].count("get_source_record") == 1
    if normalized_code:
        catalog_step = next(step for step in steps if step["tool"] == "lookup_item_catalog")
        assert catalog_step["observation"]["items"][0]["item_code"] == normalized_code
    source_step = next(step for step in steps if step["tool"] == "get_source_record")
    assert source_step == {
        "tool": "get_source_record",
        "input_summary": "Original POS payload for a transaction linked to this Product finding",
        "status": "completed",
        "records_returned": 1,
        "observation": {
            "source_record_id": "source-linked",
            "source_system": "POS",
            "status": "Processed",
            "truncated": False,
            "source_context": {
                "receipt_id": "receipt-1",
                "item_code": "POS-SKU-17",
                "item_status": "NOT_FOR_SALE",
                "item_status_effect": "Product code omitted from the normalized transaction",
            },
        },
    }


def test_finance_posting_fallback_checks_only_audit_totals_and_outbound_export(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "get_store_day_totals":
            return {"totals": [{"total_id": "total-1"}]}
        return {"exports": [{"batch_id": "batch-1"}]}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="finance-posting-case"),
            [SimpleNamespace(exception_type="GL_VARIANCE")],
        )
    )

    assert [name for name, _ in calls] == [
        "get_store_day_totals",
        "list_audited_totals_exports",
    ]
    assert steps == [
        {
            "tool": "get_store_day_totals",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
        {
            "tool": "list_audited_totals_exports",
            "input_summary": "Case store and business date; no additional filters",
            "status": "completed",
            "records_returned": 1,
        },
    ]


def test_specialist_reports_are_routed_audited_and_synthesized(monkeypatch):
    calls = []

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": ["list_transactions"]}

    async def specialists(*_args, **_kwargs):
        return {
            "reports": [
                {
                    "specialist": "duplicate_identity",
                    "label": "Duplicate identity",
                    "exception_types": ["DUPLICATE_SALES"],
                    "status": "Completed",
                    "result": {"summary": "Exact fingerprint matched", "hypotheses": []},
                    "trace": {"tool_calls": [{"name": "list_transactions"}]},
                }
            ],
            "deferred_exception_types": [],
            "deferred_specialist_reviews": [
                {
                    "specialist": "shopify_commerce",
                    "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
                }
            ],
        }

    async def run_agent(*_args, **kwargs):
        calls.append(kwargs)
        return {"result": {"summary": "Grounded duplicate finding"}, "trace": {"tool_calls": []}}

    audits = []
    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", specialists)
    monkeypatch.setattr(
        "apps.agents.specialists.render_reports", lambda _plan: "Specialist report with cited ids"
    )
    monkeypatch.setattr(investigation_service.investigator, "run", run_agent)
    monkeypatch.setattr(
        investigation_service.investigator, "render", lambda _result: "Lead synthesis"
    )
    monkeypatch.setattr(
        investigation_service.nimbus, "audit", lambda *a, **kw: audits.append((a, kw))
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-2", total_exception_amount=0),
            [SimpleNamespace(exception_type="DUPLICATE_SALES")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Duplicate", "known_causes": [], "evidence": []},
            agent_run_id="audit-run-100",
        )

    assert asyncio.run(run()) == "Lead synthesis\n\nSpecialist report with cited ids"
    assert "Specialist report with cited ids" in calls[0]["specialist_instructions"]
    assert (
        "Investigate every deferred primary exception type" in calls[0]["specialist_instructions"]
    )
    assert (
        "Required scenario co-reviews assigned to this lead investigation"
        in calls[0]["specialist_instructions"]
    )
    assert "list_shopify_order_revisions" in calls[0]["specialist_instructions"]
    assert "later received timestamp alone does not prove" in calls[0]["specialist_instructions"]
    assert [entry[0][1] for entry in audits] == [
        "SPECIALIST_ROUTING_PLAN",
        "SPECIALIST_AGENT_RUN",
        "AGENT_RUN",
    ]
    assert audits[0][1]["after"]["selected"][0]["specialist"] == "duplicate_identity"
    assert audits[0][1]["after"]["deferred_specialist_reviews"] == [
        {
            "specialist": "shopify_commerce",
            "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
        }
    ]
    assert all(
        event_kwargs["after"]["agent_run_id"] == "audit-run-100"
        for _, event_kwargs in audits
    )


def test_grounded_specialist_result_survives_lead_agent_failure(monkeypatch):
    audits = []
    run_context = {}
    specialist_result = {
        "summary": "The POS line identifies a code absent from the applied Product table snapshot.",
        "hypotheses": [
            {
                "cause": "Product not yet listed",
                "verdict": "supported",
                "reasoning": "The source line contains the code and the applied snapshot does not.",
                "cited_ids": ["line-1", "catalog-snapshot-7"],
            }
        ],
    }

    async def load_settings(_db):
        return {
            "investigator_enabled": True,
            "model": "test-model",
            "tools": ["list_transactions"],
        }

    async def specialist_plan(*_args, **_kwargs):
        return {
            "reports": [
                {
                    "specialist": "item_catalog",
                    "label": "Product table",
                    "exception_types": ["SKU_NOT_FOUND"],
                    "status": "Completed",
                    "result": specialist_result,
                    "trace": {
                        "tool_calls": [
                            {
                                "tool": "lookup_item_catalog",
                                "status": "completed",
                                "records_returned": 1,
                            }
                        ]
                    },
                }
            ],
            "deferred_exception_types": [],
            "deferred_specialist_reviews": [],
            "budgeted_cost_usd": 0.1,
        }

    def render_specialists(_plan):
        return "Product table specialist: source SKU absent from the applied snapshot."

    async def failed_agent(*_args, **_kwargs):
        return {
            "result": None,
            "trace": {
                "error": "ResultError",
                "tool_calls": [
                    {"tool": "list_transactions", "status": "completed", "records_returned": 1}
                ],
            },
        }

    async def unexpected_fallback(*_args, **_kwargs):
        raise AssertionError("grounded specialist results should not be discarded or rechecked")

    async def unexpected_narration(*_args):
        raise AssertionError("grounded specialist results should not use generic narration")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", specialist_plan)
    monkeypatch.setattr("apps.agents.specialists.render_reports", render_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", unexpected_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus, "audit", lambda *args, **kwargs: audits.append((args, kwargs))
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-2", total_exception_amount=8),
            [SimpleNamespace(exception_type="SKU_NOT_FOUND")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Item not found", "known_causes": [], "evidence": []},
            agent_run_recorded=run_context,
        )

    assert (
        asyncio.run(run())
        == "Product table specialist: source SKU absent from the applied snapshot."
    )
    assert run_context["evidence_findings"] == [
        {
            **specialist_result["hypotheses"][0],
            "producer": "specialist:item_catalog",
            "model": "test-model",
        }
    ]
    assert [entry[0][1] for entry in audits] == [
        "SPECIALIST_ROUTING_PLAN",
        "SPECIALIST_AGENT_RUN",
        "AGENT_RUN",
    ]


def test_failed_agent_does_not_invent_narrative_after_empty_evidence_fallback(monkeypatch):
    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def run_agent(*_args, **_kwargs):
        return {"result": None, "trace": {"error": "unavailable"}}

    async def narrate(label, amount, evidence, causes):
        raise AssertionError("no narrative should be generated without evidence tool results")

    audits = []

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", run_agent)
    monkeypatch.setattr(investigation_service.llm, "narrate", narrate)
    monkeypatch.setattr(
        investigation_service.nimbus, "audit", lambda *args, **kwargs: audits.append((args, kwargs))
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-1", total_exception_amount=12),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            True,
            {"source": "test", "ontology": "v1"},
            {
                "label": "Unmatched Sale",
                "known_causes": ["missing tender"],
                "evidence": ["POS journal"],
            },
        )

    narrative = asyncio.run(run())
    assert narrative is None
    run_audit = next(entry for entry in audits if entry[0][1] == "AGENT_RUN")
    assert run_audit[0][5] == "Investigation agent run failed"
    assert any(entry[0][1] == "SPECIALIST_ROUTING_PLAN" for entry in audits)
    fallback_audit = next(entry for entry in audits if entry[0][1] == "AGENT_EVIDENCE_FALLBACK")
    assert fallback_audit[1]["after"]["status"] == "No configured evidence tools available"
    assert fallback_audit[1]["after"]["trace"]["tool_calls"] == []


def test_disabled_agent_returns_no_narrative_when_fallback_is_empty(monkeypatch):
    async def load_settings(_db):
        return {"investigator_enabled": False, "model": "test-model", "tools": []}

    async def unexpected_agent(*_args, **_kwargs):
        raise AssertionError("disabled investigator must not run")

    async def empty_narrative(*_args):
        return None

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr(investigation_service.investigator, "run", unexpected_agent)
    monkeypatch.setattr(investigation_service.llm, "narrate", empty_narrative)
    monkeypatch.setattr(
        "apps.agents.specialists.investigate_for_case",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("disabled investigator must not run")
        ),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-1", total_exception_amount=12),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Unmatched Sale", "known_causes": [], "evidence": []},
        )

    assert asyncio.run(run()) is None


def test_agent_tool_calls_without_structured_result_run_evidence_fallback(monkeypatch):
    audits = []
    fallback_runs = []
    fallback_steps = [{"tool": "list_transactions", "status": "completed", "records_returned": 1}]

    async def load_settings(_db):
        return {
            "investigator_enabled": True,
            "model": "test-model",
            "tools": ["list_transactions"],
        }

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def failed_agent(*_args, **_kwargs):
        return {
            "result": None,
            "trace": {
                "tool_calls": [],
                "provider_attempts": [
                    {
                        "provider": "claude-agent-sdk",
                        "result_returned": False,
                        "trace": {
                            "tool_calls": [
                                {
                                    "tool": "list_transactions",
                                    "status": "completed",
                                    "records_returned": 1,
                                }
                            ]
                        },
                    },
                    {
                        "provider": "messages-api",
                        "result_returned": False,
                        "trace": {"tool_calls": []},
                    },
                ],
            },
        }

    async def evidence_fallback(db, case, exceptions, enabled_tools=None):
        fallback_runs.append((db, case, exceptions, enabled_tools))
        return fallback_steps

    async def unexpected_narration(*_args):
        raise AssertionError("a failed structured run must not invent a narrative")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus, "audit", lambda *args, **kwargs: audits.append((args, kwargs))
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-1", total_exception_amount=8),
            [SimpleNamespace(exception_type="SKU_NOT_FOUND")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Item not found", "known_causes": [], "evidence": []},
        )

    assert asyncio.run(run()) is None
    assert len(fallback_runs) == 1
    assert fallback_runs[0][1].id == "case-1"
    assert fallback_runs[0][2][0].exception_type == "SKU_NOT_FOUND"
    assert [entry[0][1] for entry in audits] == [
        "SPECIALIST_ROUTING_PLAN",
        "AGENT_RUN",
        "AGENT_EVIDENCE_FALLBACK",
    ]
    agent_trace = audits[1][1]["after"]
    assert len(agent_trace["provider_attempts"]) == 2
    fallback = audits[-1][1]["after"]
    assert fallback["trace"]["tool_calls"] == fallback_steps
    assert "returned tool calls but no structured finding" in fallback["summary"].lower()
    assert "no structured finding" in fallback["summary"].lower()


def test_missing_product_fallback_finding_requires_exact_linked_pos_status_evidence():
    source_step = {
        "tool": "get_source_record",
        "status": "completed",
        "observation": {
            "source_record_id": "pos-source-1",
            "source_system": "POS",
            "source_context": {
                "item_status": "NOT_FOR_SALE",
                "item_status_effect": "Product code omitted from the normalized transaction",
            },
        },
    }

    findings = investigation_service._missing_product_source_findings(
        [source_step], {"SKU_NOT_FOUND"}
    )

    assert [finding["cause"] for finding in findings] == [
        "POS status or source mapping suppressed the Product code",
        "Item keyed with no SKU",
        "Product missing from the Product table",
    ]
    assert [finding["verdict"] for finding in findings] == [
        "supported",
        "contradicted",
        "inconclusive",
    ]
    assert all(finding["cited_ids"] == ["pos-source-1"] for finding in findings)
    assert all(finding["producer"] == "evidence-validation-fallback" for finding in findings)
    assert "does not identify the intended Product" in findings[0]["reasoning"]
    blocked_step = {
        **source_step,
        "observation": {
            **source_step["observation"],
            "source_context": {
                "item_status": "BLOCKED",
                "item_status_effect": "Product code omitted from the normalized transaction",
            },
        },
    }
    blocked_findings = investigation_service._missing_product_source_findings(
        [blocked_step], {"SKU_NOT_FOUND"}
    )
    assert blocked_findings[0]["verdict"] == "supported"
    assert "status BLOCKED" in blocked_findings[0]["reasoning"]
    assert "does not establish whether a Product record exists" in findings[2]["reasoning"]
    assert (
        investigation_service._missing_product_source_findings(
            [
                {
                    **source_step,
                    "observation": {**source_step["observation"], "source_system": "ERP"},
                }
            ],
            {"SKU_NOT_FOUND"},
        )
        == []
    )
    assert (
        investigation_service._missing_product_source_findings([source_step], {"TENDER_MISSING"})
        == []
    )
    nested_source = {
        **source_step,
        "observation": {
            **source_step["observation"],
            "source_context": {
                "line": {
                    "product_status": "NOT_FOR_SALE",
                    "item_status_effect": "Product code omitted from normalized transaction.",
                }
            },
        },
    }
    nested_finding = investigation_service._missing_product_source_findings(
        [nested_source], {"SKU_NOT_FOUND"}
    )
    assert len(nested_finding) == 3
    assert nested_finding[0]["cited_ids"] == ["pos-source-1"]


def test_product_suppression_claim_stays_inconclusive_if_linked_line_has_code():
    source_step = {
        "tool": "get_source_record",
        "status": "completed",
        "observation": {
            "source_record_id": "pos-source-1",
            "source_system": "POS",
            "source_context": {
                "item_status": "NOT_FOR_SALE",
                "item_status_effect": "Product code omitted from the normalized transaction",
            },
        },
    }
    catalog_step = {
        "tool": "lookup_item_catalog",
        "status": "completed",
        "observation": {
            "catalog_status": "applied_snapshot",
            "items": [
                {
                    "item_code": "D335774F58F-SKU-NEW",
                    "source_record_ids": ["pos-source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
    }

    findings = investigation_service._missing_product_source_findings(
        [source_step, catalog_step], {"SKU_NOT_FOUND"}
    )

    assert findings == [
        {
            "cause": "POS status effect conflicts with normalized Product detail",
            "verdict": "inconclusive",
            "reasoning": (
                "The POS record reports status NOT_FOR_SALE and says the status omitted the Product code, "
                "but the linked normalized transaction line contains D335774F58F-SKU-NEW. Confirm the "
                "source mapping and receipt before deciding whether the code was suppressed or transformed."
            ),
            "cited_ids": ["pos-source-1", "line-1"],
            "producer": "evidence-validation-fallback",
        }
    ]


def test_product_catalog_fallback_finding_is_limited_to_applied_snapshot_evidence():
    applied_lookup = {
        "tool": "lookup_item_catalog",
        "status": "completed",
        "observation": {
            "catalog_status": "applied_snapshot",
            "catalog_revision": 8,
            "effective_date_support": "not_recorded",
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-8",
                    "source_record_ids": ["pos-source-1"],
                }
            ],
        },
    }

    findings = investigation_service._product_catalog_fallback_findings(
        [applied_lookup], {"SKU_NOT_FOUND"}
    )
    assert findings == [
        {
            "cause": "Product code absent from applied Product snapshot",
            "verdict": "supported",
            "reasoning": (
                "Product code SKU-NEW is absent from the applied Product snapshot at revision 8. "
                "This confirms snapshot absence only; sale-date validity is unknown because effective-date "
                "history is not recorded. After approved Product setup or code correction, revalidate linked "
                "lines, re-total the Store Day, and rerun audit before closing the case."
            ),
            "cited_ids": ["snapshot-8", "pos-source-1"],
            "producer": "evidence-validation-fallback",
        }
    ]
    assert (
        investigation_service._product_catalog_fallback_findings(
            [
                {
                    **applied_lookup,
                    "observation": {
                        **applied_lookup["observation"],
                        "catalog_status": "references_present_snapshot_unverified",
                    },
                }
            ],
            {"SKU_NOT_FOUND"},
        )
        == []
    )
    assert (
        investigation_service._product_catalog_fallback_findings(
            [
                {
                    **applied_lookup,
                    "observation": {
                        **applied_lookup["observation"],
                        "items": [
                            {
                                **applied_lookup["observation"]["items"][0],
                                "catalog_snapshot_id": None,
                            }
                        ],
                    },
                }
            ],
            {"SKU_NOT_FOUND"},
        )
        == []
    )


def test_product_fallback_flags_source_to_normalized_code_mismatch_only_when_linked():
    lookup = {
        "tool": "lookup_item_catalog",
        "status": "completed",
        "observation": {
            "catalog_status": "applied_snapshot",
            "items": [
                {
                    "item_code": "D335774F58F-SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "source_record_ids": ["pos-source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
    }
    source = {
        "tool": "get_source_record",
        "status": "completed",
        "observation": {
            "source_record_id": "pos-source-1",
            "source_system": "POS",
            "source_context": {"item_code": "SKU-NEW"},
        },
    }

    findings = investigation_service._product_source_code_mismatch_findings(
        [lookup, source], {"SKU_NOT_FOUND"}
    )

    assert findings == [
        {
            "cause": "POS source code differs from normalized Product code",
            "verdict": "inconclusive",
            "reasoning": (
                "The linked POS payload contains Product code SKU-NEW, while the normalized transaction "
                "line uses D335774F58F-SKU-NEW. The available evidence does not establish that the "
                "source mapping is authorized or that these codes identify the same Product. Confirm "
                "the receipt and source mapping before proposing Product setup or a line correction."
            ),
            "cited_ids": ["pos-source-1", "line-1"],
            "producer": "evidence-validation-fallback",
        }
    ]
    same_code = {"source_context": {"item_code": "D335774F58F-SKU-NEW"}}
    assert (
        investigation_service._product_source_code_mismatch_findings(
            [lookup, {**source, "observation": {**source["observation"], **same_code}}],
            {"SKU_NOT_FOUND"},
        )
        == []
    )
    assert (
        investigation_service._product_source_code_mismatch_findings(
            [
                lookup,
                {**source, "observation": {**source["observation"], "source_record_id": "other"}},
            ],
            {"SKU_NOT_FOUND"},
        )
        == []
    )


def test_product_catalog_fallback_explains_recorded_range_outside_sale_date():
    findings = investigation_service._product_catalog_fallback_findings(
        [
            {
                "tool": "lookup_item_catalog",
                "status": "completed",
                "observation": {
                    "catalog_status": "references_present_snapshot_unverified",
                    "items": [
                        {
                            "item_code": "SKU-LATE",
                            "status": "not_effective_on_business_date",
                            "effective_from": "2026-10-02",
                            "effective_to": None,
                            "catalog_reference_id": "product-ref-1",
                            "source_record_ids": ["pos-source-1"],
                        }
                    ],
                },
            }
        ],
        {"SKU_NOT_FOUND"},
    )

    assert findings == [
        {
            "cause": "Product was not effective on the transaction business date",
            "verdict": "supported",
            "reasoning": (
                "Product SKU-LATE has a recorded effective range from 2026-10-02 through no recorded "
                "end date, which excludes the transaction business date. Confirm the approved Product "
                "dates or propose a correction to a Product valid on that date, then revalidate every "
                "linked line, re-total the Store Day, and rerun audit."
            ),
            "cited_ids": ["product-ref-1", "pos-source-1"],
            "producer": "evidence-validation-fallback",
        }
    ]


def test_product_catalog_fallback_flags_late_product_without_sale_date_history():
    findings = investigation_service._product_catalog_fallback_findings(
        [
            {
                "tool": "lookup_item_catalog",
                "status": "completed",
                "observation": {
                    "catalog_status": "references_present_snapshot_unverified",
                    "items": [
                        {
                            "item_code": "SKU-LATE",
                            "status": "active",
                            "updated_after_case_detection": True,
                            "effective_date_support": "not_recorded",
                            "catalog_reference_id": "product-ref-1",
                            "catalog_snapshot_id": "catalog-snapshot-9",
                            "source_record_ids": ["pos-source-1"],
                        }
                    ],
                },
            }
        ],
        {"SKU_NOT_FOUND"},
    )

    assert findings == [
        {
            "cause": "Product exists now; sale-date availability is unverified",
            "verdict": "inconclusive",
            "reasoning": (
                "Product SKU-LATE is active in the current Product references and was updated after "
                "the case was detected. No effective-date history is recorded, so this lookup cannot "
                "establish whether it was valid on the transaction business date. Ask the Product "
                "owner to confirm the approved start date, then revalidate the linked transaction, "
                "re-total the Store Day, and rerun audit."
            ),
            "cited_ids": ["product-ref-1", "catalog-snapshot-9", "pos-source-1"],
            "producer": "evidence-validation-fallback",
        }
    ]


def test_tender_reference_fallback_retains_only_safe_current_status_and_timing():
    raw = {
        "reference_scope": "current manually governed Tender references",
        "catalog_status": "references_present",
        "tender_types": [
            {
                "tender_type": "LocalWallet",
                "status": "active",
                "reference_id": "tender-ref-1",
                "name": "Local Wallet",
                "reference_updated_at": "2026-10-02T10:00:00+00:00",
                "updated_after_case_detection": True,
                "transaction_tender_ids": ["tender-row-1"],
                "transaction_ids": ["transaction-1"],
                "source_record_ids": ["pos-source-1"],
                "configuration": {"tender_group": "Wallet", "requires_reference": True},
                "payment_reference": "must-not-be-persisted",
                "authorization": "must-not-be-persisted",
            }
        ],
    }
    observation = investigation_service._safe_fallback_observation("lookup_tender_references", raw)

    assert observation == {
        "reference_scope": "current manually governed Tender references",
        "catalog_status": "references_present",
        "tender_types": [
            {
                "tender_type": "LocalWallet",
                "status": "active",
                "reference_id": "tender-ref-1",
                "name": "Local Wallet",
                "reference_updated_at": "2026-10-02T10:00:00+00:00",
                "updated_after_case_detection": True,
                "transaction_tender_ids": ["tender-row-1"],
                "transaction_ids": ["transaction-1"],
                "source_record_ids": ["pos-source-1"],
                "configuration": {"tender_group": "Wallet", "requires_reference": True},
            }
        ],
    }
    assert "payment_reference" not in str(observation)
    assert "authorization" not in str(observation)


def test_tax_reference_fallback_retains_safe_status_configuration_and_date_result():
    raw = {
        "reference_scope": "current governed TaxCode references",
        "business_date": "2026-10-01",
        "tax_codes": [
            {
                "tax_code": "VAT-7",
                "status": "active",
                "reference_id": "tax-ref-7",
                "name": "Standard VAT",
                "source": "ERP sync",
                "rate_status": "present",
                "effective_date_status": "applicable",
                "configuration": {
                    "tax_rate": "0.07",
                    "effective_from": "2026-01-01",
                    "jurisdiction": "North region",
                    "exempt": False,
                    "payment_reference": "must-not-be-persisted",
                    "secret": "must-not-be-persisted",
                },
                "raw_payload": "must-not-be-persisted",
            }
        ],
    }

    observation = investigation_service._safe_fallback_observation(
        "lookup_tax_code_references", raw
    )

    assert observation == {
        "reference_scope": "current governed TaxCode references",
        "business_date": "2026-10-01",
        "note": None,
        "tax_codes": [
            {
                "tax_code": "VAT-7",
                "status": "active",
                "reference_id": "tax-ref-7",
                "name": "Standard VAT",
                "source": "ERP sync",
                "rate_status": "present",
                "effective_date_status": "applicable",
                "configuration": {
                    "tax_rate": "0.07",
                    "effective_from": "2026-01-01",
                    "jurisdiction": "North region",
                    "exempt": False,
                },
            }
        ],
    }
    assert "must-not-be-persisted" not in str(observation)

    empty = investigation_service._safe_fallback_observation(
        "lookup_tax_code_references", {"tax_codes": [], "business_date": "2026-10-01"}
    )
    assert empty["tax_codes"] == []
    assert empty["note"] == "No tax codes were present in the inspected transaction details."


def test_transaction_detail_fallback_retains_bounded_balance_and_line_count_summaries():
    raw = {
        "transactions": ["TX-1"],
        "lines": [
            {"transaction_id": "TX-1", "line_id": "L-1", "customer": "private"}
        ],
        "taxes": [],
        "discounts": [],
        "tenders": [{"transaction_id": "TX-1", "authorization": "private"}],
        "lines_truncated": True,
        "balance_checks": [
            {
                "transaction_id": "TX-1",
                "status": "incomplete_detail",
                "header_amount": "12.00",
                "expected_total": "12.00",
                "tendered": "12.00",
                "total_variance": "0.00",
                "raw_payload": "private",
            }
        ],
        "line_count_checks": [
            {
                "transaction_id": "TX-1",
                "source_record_id": "SRC-1",
                "source_system": "POS",
                "expected_line_count": 2,
                "canonical_line_count": 1,
                "comparison": "Source-declared line count exceeds loaded line count",
                "customer": "private",
            }
        ],
    }

    observation = investigation_service._safe_fallback_observation(
        "list_transaction_details", raw
    )

    assert observation == {
        "transaction_ids": ["TX-1"],
        "component_counts": [
            {
                "transaction_id": "TX-1",
                "lines": 1,
                "taxes": 0,
                "discounts": 0,
                "tenders": 1,
                "truncated_components": ["lines"],
            }
        ],
        "balance_checks": [
            {
                "transaction_id": "TX-1",
                "status": "incomplete_detail",
                "header_amount": "12.00",
                "expected_total": "12.00",
                "tendered": "12.00",
                "total_variance": "0.00",
            }
        ],
        "line_count_checks": [
            {
                "transaction_id": "TX-1",
                "source_record_id": "SRC-1",
                "source_system": "POS",
                "expected_line_count": 2,
                "canonical_line_count": 1,
                "comparison": "Source-declared line count exceeds loaded line count",
            }
        ],
        "truncated": False,
    }
    assert "private" not in str(observation)


def test_tender_reference_fallback_finding_does_not_claim_sale_date_validity():
    step = {
        "tool": "lookup_tender_references",
        "status": "completed",
        "observation": {
            "catalog_status": "references_present",
            "tender_types": [
                {
                    "tender_type": "LocalWallet",
                    "status": "active",
                    "reference_id": "tender-ref-1",
                    "reference_updated_at": "2026-10-02T10:00:00+00:00",
                    "updated_after_case_detection": True,
                    "transaction_tender_ids": ["tender-row-1"],
                    "transaction_ids": ["transaction-1"],
                    "source_record_ids": ["pos-source-1"],
                }
            ],
        },
    }

    findings = investigation_service._tender_reference_fallback_findings(
        [step], {"TENDER_NOT_FOUND"}
    )

    assert len(findings) == 1
    assert findings[0]["cause"] == "Tender reference updated after case detection"
    assert findings[0]["verdict"] == "supported"
    assert findings[0]["cited_ids"] == [
        "tender-ref-1",
        "tender-row-1",
        "transaction-1",
        "pos-source-1",
    ]
    assert "active now" in findings[0]["reasoning"]
    assert (
        "does not establish whether the tender type was valid when the sale occurred"
        in findings[0]["reasoning"]
    )
    assert (
        investigation_service._tender_reference_fallback_findings([step], {"TENDER_MISSING"}) == []
    )
    assert (
        investigation_service._tender_reference_fallback_findings(
            [
                {
                    **step,
                    "observation": {
                        **step["observation"],
                        "catalog_status": "empty_or_unavailable",
                    },
                }
            ],
            {"TENDER_NOT_FOUND"},
        )
        == []
    )


def test_missing_tender_source_fallback_keeps_both_causes_inconclusive():
    observation = investigation_service._safe_fallback_observation(
        "get_source_record",
        {
            "source_record_id": "pos-source-no-tender",
            "source_system": "POS",
            "status": "Processed",
            "truncated": False,
            "payload": '{"record_type":"Sale","amount":"10.00","tenders":[]}',
        },
    )
    steps = [
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": observation,
        }
    ]

    findings = investigation_service._missing_tender_source_findings(steps, {"TENDER_MISSING"})

    assert [finding["cause"] for finding in findings] == [
        "Selling system omitted tender rows from the sale",
        "Tender detail was delivered separately from the sale",
    ]
    assert [finding["verdict"] for finding in findings] == ["inconclusive", "inconclusive"]
    assert all(finding["cited_ids"] == ["pos-source-no-tender"] for finding in findings)
    assert all("unverified" in finding["reasoning"].lower() for finding in findings)
    assert all("request" not in finding["reasoning"].lower() for finding in findings)
    assert "payload" not in str(observation)
    assert investigation_service._missing_tender_source_findings(steps, {"TENDER_NOT_FOUND"}) == []
    assert (
        investigation_service._missing_tender_source_findings(
            [{**steps[0], "observation": {**observation, "truncated": True}}], {"TENDER_MISSING"}
        )
        == []
    )


def test_partial_capture_fallback_requires_linked_amounts_and_explicit_status():
    import hashlib

    steps = [
        {
            "tool": "list_transactions",
            "status": "completed",
            "observation": {
                "transactions": [
                    {
                        "source_record_id": "pos-source",
                        "source_system": "POS",
                        "currency": "USD",
                        "payment_reference_fingerprint": hashlib.sha256(
                            b"PAY-1"
                        ).hexdigest(),
                    },
                    {
                        "source_record_id": "processor-source",
                        "source_system": "Processor",
                        "currency": "USD",
                        "payment_reference_fingerprint": hashlib.sha256(
                            b"PAY-1"
                        ).hexdigest(),
                    },
                ]
            },
        },
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": {
                "source_record_id": "pos-source",
                "source_system": "POS",
                "source_context": {"amount": "84.50", "currency": "USD"},
            },
        },
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": {
                "source_record_id": "processor-source",
                "source_system": "Processor",
                "source_context": {
                    "capture_status": "PARTIAL",
                    "expected_amount": "84.50",
                    "captured_amount": "80.00",
                    "currency": "USD",
                },
            },
        },
    ]
    findings = investigation_service._partial_capture_fallback_findings(
        steps, {"AMOUNT_MISMATCH"}
    )
    assert [finding["verdict"] for finding in findings] == [
        "supported", "inconclusive", "inconclusive"
    ]
    assert findings[0]["cited_ids"] == ["pos-source", "processor-source"]
    assert "does not establish that the POS sale is wrong" in findings[0]["reasoning"]
    assert investigation_service._partial_capture_fallback_findings(
        [steps[0], {**steps[1], "observation": {**steps[1]["observation"], "truncated": True}}],
        {"AMOUNT_MISMATCH"},
    ) == []
    wrong_amount = [steps[0], {**steps[1], "observation": {
        **steps[1]["observation"],
        "source_context": {**steps[1]["observation"]["source_context"], "expected_amount": "85.00"},
    }}]
    assert investigation_service._partial_capture_fallback_findings(
        wrong_amount, {"AMOUNT_MISMATCH"}
    ) == []
    missing_reference = [steps[0], *steps[1:]]
    missing_reference[0] = {
        **missing_reference[0],
        "observation": {
            "transactions": [
                {key: value for key, value in row.items() if key != "payment_reference_fingerprint"}
                for row in missing_reference[0]["observation"]["transactions"]
            ]
        },
    }
    assert investigation_service._partial_capture_fallback_findings(
        missing_reference, {"AMOUNT_MISMATCH"}
    ) == []
    wrong_currency = [
        {
            **steps[0],
            "observation": {
                "transactions": [
                    steps[0]["observation"]["transactions"][0],
                    {
                        **steps[0]["observation"]["transactions"][1],
                        "currency": "CAD",
                    },
                ]
            },
        },
        *steps[1:],
    ]
    assert investigation_service._partial_capture_fallback_findings(
        wrong_currency, {"AMOUNT_MISMATCH"}
    ) == []


def test_source_fallback_keeps_capture_facts_needed_for_payment_validation():
    import hashlib

    transaction_observation = investigation_service._safe_fallback_observation(
        "list_transactions",
        {
            "transactions": [
                {
                    "transaction_id": "tx-1",
                    "source_record_id": "processor-source",
                    "source_system": "Processor",
                    "amount": "80.00",
                    "currency": "USD",
                    "payment_reference": "PAY-PARTIAL-1",
                }
            ]
        },
    )
    assert transaction_observation["transactions"] == [
        {
            "transaction_id": "tx-1",
            "source_record_id": "processor-source",
            "source_system": "Processor",
            "amount": "80.00",
            "currency": "USD",
            "payment_reference_fingerprint": hashlib.sha256(
                b"PAY-PARTIAL-1"
            ).hexdigest(),
        }
    ]

    observation = investigation_service._safe_fallback_observation(
        "get_source_record",
        {
            "source_record_id": "processor-source",
            "source_system": "Processor",
            "payload": '{"capture_status":"PARTIAL","expected_amount":"84.50","captured_amount":"80.00","currency":"USD"}',
        },
    )
    assert observation["source_context"] == {
        "capture_status": "PARTIAL",
        "expected_amount": "84.50",
        "captured_amount": "80.00",
        "currency": "USD",
    }


def test_missing_tender_fallback_retrieves_only_the_linked_pos_source(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    calls = []

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class LinkResult:
        def scalars(self):
            return self

        def all(self):
            return ["transaction-1"]

    class Database:
        def begin_nested(self):
            return Savepoint()

        async def execute(self, _query):
            return LinkResult()

    async def call_tool(self, name, args):
        calls.append((name, args))
        if name == "list_transactions":
            self.seen_transaction_ids.update({"transaction-1", "transaction-2"})
            return {
                "transactions": [
                    {
                        "transaction_id": "transaction-1",
                        "source_record_id": "pos-source-1",
                        "source_system": "POS",
                    },
                    {
                        "transaction_id": "transaction-2",
                        "source_record_id": "pos-source-2",
                        "source_system": "POS",
                    },
                ]
            }
        if name == "list_transaction_details":
            return {"lines": [], "tenders": []}
        if name == "get_source_record":
            return {
                "source_record_id": args["source_record_id"],
                "source_system": "POS",
                "status": "Processed",
                "truncated": False,
                "payload": '{"record_type":"Sale","amount":"10.00","tenders":[]}',
            }
        return {}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-tender-missing"),
            [SimpleNamespace(id="exception-1", exception_type="TENDER_MISSING")],
        )
    )

    source_calls = [(name, args) for name, args in calls if name == "get_source_record"]
    assert source_calls == [("get_source_record", {"source_record_id": "pos-source-1"})]
    source_step = next(step for step in steps if step["tool"] == "get_source_record")
    assert source_step["status"] == "completed"
    assert source_step["observation"]["source_context"]["tender_row_count"] == 0


def test_missing_tender_findings_are_recorded_when_specialist_has_no_result(monkeypatch):
    audits = []
    run_context = {}
    fallback_steps = [
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": {
                "source_record_id": "pos-source-no-tender",
                "source_system": "POS",
                "truncated": False,
                "source_context": {"record_type": "Sale", "amount": "10.00", "tender_row_count": 0},
            },
        }
    ]

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def failed_agent(*_args, **_kwargs):
        return {"result": None, "trace": {"tool_calls": []}}

    async def evidence_fallback(*_args, **_kwargs):
        return fallback_steps

    async def unexpected_narration(*_args):
        raise AssertionError("source evidence should not be replaced with an invented narrative")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus,
        "audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="missing-tender-case", total_exception_amount=10),
            [SimpleNamespace(exception_type="TENDER_MISSING")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Tender missing", "known_causes": [], "evidence": []},
            agent_run_recorded=run_context,
        )

    assert asyncio.run(run()) is None
    assert [finding["verdict"] for finding in run_context["evidence_findings"]] == [
        "inconclusive",
        "inconclusive",
    ]
    fallback = next(
        kwargs["after"] for args, kwargs in audits if args[1] == "AGENT_EVIDENCE_FALLBACK"
    )
    assert fallback["result"]["hypotheses"] == run_context["evidence_findings"]
    assert (
        "does not establish whether tender detail was omitted or delivered separately"
        in fallback["summary"]
    )


def test_tender_reference_fallback_run_persists_observation_and_cited_finding(monkeypatch):
    from apps.agents.agent_tools import EvidenceTools

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Database:
        def begin_nested(self):
            return Savepoint()

    async def call_tool(self, name, _args):
        if name == "list_transactions":
            self.seen_transaction_ids.add("transaction-1")
            return {"transactions": [{"id": "transaction-1"}]}
        if name == "list_transaction_details":
            self.seen_detail_transaction_ids.add("transaction-1")
            return {"rows": [{"id": "tender-row-1"}]}
        if name == "lookup_tender_references":
            return {
                "reference_scope": "current manually governed Tender references",
                "catalog_status": "references_present",
                "tender_types": [
                    {
                        "tender_type": "LocalWallet",
                        "status": "active",
                        "reference_id": "tender-ref-1",
                        "reference_updated_at": "2026-10-02T10:00:00+00:00",
                        "updated_after_case_detection": True,
                        "transaction_tender_ids": ["tender-row-1"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["pos-source-1"],
                    }
                ],
            }
        return {"rows": []}

    monkeypatch.setattr(EvidenceTools, "call", call_tool)
    steps = asyncio.run(
        investigation_service.run_evidence_fallback(
            Database(),
            SimpleNamespace(id="case-tender-late-setup"),
            [SimpleNamespace(exception_type="TENDER_NOT_FOUND")],
        )
    )

    tender_step = next(step for step in steps if step["tool"] == "lookup_tender_references")
    assert tender_step["observation"]["tender_types"][0]["updated_after_case_detection"] is True
    findings = investigation_service._tender_reference_fallback_findings(
        steps, {"TENDER_NOT_FOUND"}
    )
    assert findings[0]["cause"] == "Tender reference updated after case detection"
    assert findings[0]["cited_ids"] == [
        "tender-ref-1",
        "tender-row-1",
        "transaction-1",
        "pos-source-1",
    ]


def test_tender_timing_finding_is_recorded_without_an_invented_narrative(monkeypatch):
    audits = []
    run_context = {}
    fallback_steps = [
        {
            "tool": "lookup_tender_references",
            "status": "completed",
            "observation": {
                "catalog_status": "references_present",
                "tender_types": [
                    {
                        "tender_type": "LocalWallet",
                        "status": "active",
                        "reference_id": "tender-ref-1",
                        "reference_updated_at": "2026-10-02T10:00:00+00:00",
                        "updated_after_case_detection": True,
                        "transaction_tender_ids": ["tender-row-1"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["pos-source-1"],
                    }
                ],
            },
        }
    ]

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def failed_agent(*_args, **_kwargs):
        return {"result": None, "trace": {"tool_calls": []}}

    async def evidence_fallback(*_args, **_kwargs):
        return fallback_steps

    async def unexpected_narration(*_args):
        raise AssertionError("Tender facts must come from the cited deterministic fallback")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus,
        "audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="tender-late-setup-case", total_exception_amount=10),
            [SimpleNamespace(exception_type="TENDER_NOT_FOUND")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Tender not found", "known_causes": [], "evidence": []},
            agent_run_recorded=run_context,
        )

    assert asyncio.run(run()) is None
    assert run_context["evidence_findings"][0]["cause"] == (
        "Tender reference updated after case detection"
    )
    fallback = next(
        kwargs["after"] for args, kwargs in audits if args[1] == "AGENT_EVIDENCE_FALLBACK"
    )
    assert fallback["result"]["hypotheses"] == run_context["evidence_findings"]
    assert "is active now" in fallback["summary"]
    assert "valid when the sale occurred" in fallback["summary"]


def test_missing_product_pos_finding_is_recorded_in_fallback_activity(monkeypatch):
    audits = []
    run_context = {}
    fallback_steps = [
        {
            "tool": "get_source_record",
            "status": "completed",
            "observation": {
                "source_record_id": "pos-source-17",
                "source_system": "POS",
                "source_context": {
                    "item_status": "NOT_FOR_SALE",
                    "item_status_effect": "Product code omitted from the normalized transaction",
                },
            },
        }
    ]

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def failed_agent(*_args, **_kwargs):
        return {"result": None, "trace": {"tool_calls": []}}

    async def evidence_fallback(*_args, **_kwargs):
        return fallback_steps

    async def unexpected_narration(*_args):
        raise AssertionError("fallback evidence must not be replaced by an invented narrative")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus,
        "audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="missing-product-case", total_exception_amount=8),
            [SimpleNamespace(exception_type="SKU_NOT_FOUND")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Item not found", "known_causes": [], "evidence": []},
            agent_run_recorded=run_context,
        )

    assert asyncio.run(run()) is None
    assert [finding["cause"] for finding in run_context["evidence_findings"]] == [
        "POS status or source mapping suppressed the Product code",
        "Item keyed with no SKU",
        "Product missing from the Product table",
    ]
    assert [finding["verdict"] for finding in run_context["evidence_findings"]] == [
        "supported",
        "contradicted",
        "inconclusive",
    ]
    assert all(
        finding["cited_ids"] == ["pos-source-17"] for finding in run_context["evidence_findings"]
    )
    fallback = next(
        kwargs["after"] for args, kwargs in audits if args[1] == "AGENT_EVIDENCE_FALLBACK"
    )
    assert fallback["result"]["hypotheses"] == run_context["evidence_findings"]
    assert "confirms its item status caused the Product code to be omitted" in fallback["summary"]


def test_missing_product_catalog_finding_is_recorded_with_snapshot_citation(monkeypatch):
    audits = []
    run_context = {}
    fallback_steps = [
        {
            "tool": "lookup_item_catalog",
            "status": "completed",
            "observation": {
                "catalog_status": "applied_snapshot",
                "catalog_revision": 8,
                "effective_date_support": "not_recorded",
                "items": [
                    {
                        "item_code": "SKU-NEW",
                        "status": "not_found_in_applied_snapshot",
                        "catalog_snapshot_id": "snapshot-8",
                        "source_record_ids": ["pos-source-17"],
                    }
                ],
            },
        }
    ]

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    async def failed_agent(*_args, **_kwargs):
        return {"result": None, "trace": {"tool_calls": []}}

    async def evidence_fallback(*_args, **_kwargs):
        return fallback_steps

    async def unexpected_narration(*_args):
        raise AssertionError("fallback evidence must not be replaced by an invented narrative")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr("apps.agents.specialists.investigate_for_case", no_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", failed_agent)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_narration)
    monkeypatch.setattr(
        investigation_service.nimbus,
        "audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="missing-product-case", total_exception_amount=8),
            [SimpleNamespace(exception_type="SKU_NOT_FOUND")],
            True,
            {"source": "test", "ontology": "v1"},
            {"label": "Item not found", "known_causes": [], "evidence": []},
            agent_run_recorded=run_context,
        )

    assert asyncio.run(run()) is None
    finding = run_context["evidence_findings"][0]
    assert finding["cause"] == "Product code absent from applied Product snapshot"
    assert finding["verdict"] == "supported"
    assert finding["cited_ids"] == ["snapshot-8", "pos-source-17"]
    assert "sale-date validity is unknown" in finding["reasoning"]
    fallback = next(
        kwargs["after"] for args, kwargs in audits if args[1] == "AGENT_EVIDENCE_FALLBACK"
    )
    assert fallback["result"]["hypotheses"] == run_context["evidence_findings"]
    assert "applied Product snapshot has no matching Product code" in fallback["summary"]
    assert "POS record confirms its item status caused" not in fallback["summary"]

    fallback_steps[:] = [
        {
            "tool": "lookup_item_catalog",
            "status": "completed",
            "observation": {
                "catalog_status": "references_present_snapshot_unverified",
                "items": [
                    {
                        "item_code": "SKU-LATE",
                        "status": "active",
                        "updated_after_case_detection": True,
                        "effective_date_support": "not_recorded",
                        "catalog_reference_id": "product-ref-1",
                        "catalog_snapshot_id": "catalog-snapshot-9",
                        "source_record_ids": ["pos-source-17"],
                    }
                ],
            },
        }
    ]
    run_context.clear()
    assert asyncio.run(run()) is None
    finding = run_context["evidence_findings"][0]
    assert finding["cause"] == "Product exists now; sale-date availability is unverified"
    assert finding["verdict"] == "inconclusive"
    assert finding["cited_ids"] == ["product-ref-1", "catalog-snapshot-9", "pos-source-17"]
    fallback = [kwargs["after"] for args, kwargs in audits if args[1] == "AGENT_EVIDENCE_FALLBACK"][
        -1
    ]
    assert fallback["result"]["hypotheses"] == run_context["evidence_findings"]
    assert "updated after the case was detected" in fallback["summary"]
    assert "confirm the approved start date" in fallback["summary"]


def test_provider_rate_limit_skips_lead_model_and_keeps_deterministic_review(monkeypatch):
    from apps.agents import specialists

    audits = []
    calls = []
    run_context = {}

    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": ["list_transactions"]}

    async def plan(*_args, **_kwargs):
        return {
            "reports": [
                {
                    "specialist": "source_completeness",
                    "label": "Source completeness",
                    "exception_types": ["UNMATCHED_SALE"],
                    "status": "Agent returned no grounded result",
                    "result": None,
                    "trace": {"failure_code": "provider_rate_limit", "tool_calls": []},
                }
            ],
            "deferred_exception_types": [],
            "deferred_specialist_reviews": [],
            "provider_pause_reason": "provider_rate_limit",
            "provider_deferred_exception_types": [],
            "budgeted_cost_usd": 0.1,
        }

    async def should_not_call_lead(*_args, **_kwargs):
        calls.append("lead")
        raise AssertionError("lead model must be skipped after a provider rate limit")

    async def evidence_fallback(*_args, **_kwargs):
        calls.append("deterministic evidence review")
        return []

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr(specialists, "investigate_for_case", plan)
    monkeypatch.setattr(specialists, "render_reports", specialists.render_reports)
    monkeypatch.setattr(investigation_service.investigator, "run", should_not_call_lead)
    monkeypatch.setattr(investigation_service, "run_evidence_fallback", evidence_fallback)
    monkeypatch.setattr(
        investigation_service.nimbus,
        "audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-rate-limit", total_exception_amount=12),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            True,
            {"source": "test", "ontology": "v1"},
            {
                "label": "Unmatched Sale",
                "known_causes": ["missing tender"],
                "evidence": ["POS journal"],
            },
            agent_run_id="rate-limit-run",
            agent_run_recorded=run_context,
        )

    narrative = asyncio.run(run())
    assert "AI reviews stopped after a provider rate limit" in narrative
    assert calls == ["deterministic evidence review"]
    assert run_context["recorded"] is True
    assert run_context["evidence_findings"] == []
    events = [(args[1], kwargs.get("after", {})) for args, kwargs in audits]
    assert "AGENT_RUN" not in [event for event, _ in events]
    routing = next(data for event, data in events if event == "SPECIALIST_ROUTING_PLAN")
    assert routing["provider_pause_reason"] == "provider_rate_limit"
    fallback = next(data for event, data in events if event == "AGENT_EVIDENCE_FALLBACK")
    assert fallback["status"] == "No configured evidence tools available"


def test_automatic_batch_provider_pause_skips_optional_model_narration(monkeypatch):
    async def load_settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def unexpected_provider_call(*_args, **_kwargs):
        raise AssertionError("a provider pause must skip optional model narration")

    monkeypatch.setattr(investigation_service.agent_settings, "load", load_settings)
    monkeypatch.setattr(investigation_service.llm, "narrate", unexpected_provider_call)

    async def run():
        return await investigation_service._investigation_narrative(
            None,
            SimpleNamespace(id="case-after-rate-limit", total_exception_amount=5),
            [SimpleNamespace(exception_type="UNMATCHED_SALE")],
            False,
            {"source": "test", "ontology": "v1"},
            {
                "label": "Unmatched Sale",
                "known_causes": ["missing tender"],
                "evidence": ["POS journal"],
            },
            run_source="automatic_batch",
            agent_run_recorded={},
            provider_pause_reason="provider_rate_limit",
        )

    assert asyncio.run(run()) is None
