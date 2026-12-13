"""Investigation agent: tool scoping, citation grounding and failure fallback (fake model client, SQLite)."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from apps.agents import agent_settings, investigator
from apps.agents.agent_tools import EvidenceTools
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    FoundationReference,
    HumanDecision,
    Recommendation,
    SourceRecord,
    TransactionLine,
)
from models import (
    Exception as Exc,
)
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_conclusion_schema_bounds_rationale_for_compact_review():
    properties = investigator.CONCLUDE["input_schema"]["properties"]
    reasoning = properties["hypotheses"]["items"]["properties"]["reasoning"]
    assert reasoning["maxLength"] == 350
    assert "45 words max" in reasoning["description"]


_TEST_ENGINES = []


def run(c):
    async def run_and_dispose_engines():
        try:
            return await c
        finally:
            engines = list(_TEST_ENGINES)
            _TEST_ENGINES.clear()
            for engine in engines:
                await engine.dispose()

    return asyncio.run(run_and_dispose_engines())


def test_tool_outcome_counts_only_the_tool_primary_records():
    assert investigator._tool_outcome(
        "list_related_cases",
        {"items": [{"case_id": "case-1"}], "findings_truncated": True},
    ) == {"status": "completed", "records_returned": 1, "truncated": True}
    source_outcome = investigator._tool_outcome(
        "get_source_record", {"source_record_id": "source-1", "payload": "preview"}
    )
    assert source_outcome["status"] == "completed"
    assert source_outcome["records_returned"] == 1
    assert source_outcome["observation"]["source_record_id"] == "source-1"
    batch_source_outcome = investigator._tool_outcome(
        "get_source_record",
        {
            "records": [{"source_record_id": "source-1"}, {"source_record_id": "source-2"}],
            "complete": False,
        },
    )
    assert batch_source_outcome["status"] == "completed"
    assert batch_source_outcome["records_returned"] == 2
    assert batch_source_outcome["truncated"] is True
    assert len(batch_source_outcome["observation"]["source_records"]) == 2
    assert investigator._tool_outcome(
        "list_transaction_details",
        {
            "transactions": ["transaction-1"],
            "lines": [{"id": "line-1"}],
            "balance_checks": [{"status": "balanced"}],
        },
    ) == {"status": "completed", "records_returned": 1, "truncated": False}
    assert investigator._tool_outcome("list_transactions", {"transactions": []}) == {
        "status": "completed",
        "records_returned": 0,
        "truncated": False,
    }
    refund_outcome = investigator._tool_outcome(
        "list_transactions",
        {
            "transactions": [{"transaction_id": "tx-1"}],
            "refund_count_policy_status": "active",
            "refund_count_policy_release_id": 12,
            "refund_activity_scope": "canonical Return/Refund records stored for this Store Day",
            "refund_activity_truncated": True,
            "refund_activity_counts": [
                {
                    "rule_id": "refund-count",
                    "rule_name": "Refund count",
                    "balance_level": "Cashier",
                    "dimension_value": "C1",
                    "count": 5,
                    "comparison": "GTE",
                    "limit": 5,
                    "over_limit": True,
                    "source_payload": "must not persist",
                }
            ],
        },
    )
    assert refund_outcome["observation"]["refund_activity"]["policy_status"] == "active"
    assert refund_outcome["truncated"] is True
    assert refund_outcome["observation"]["refund_activity"]["truncated"] is True
    assert refund_outcome["observation"]["refund_activity"]["counts"] == [
        {
            "rule_id": "refund-count",
            "rule_name": "Refund count",
            "balance_level": "Cashier",
            "dimension_value": "C1",
            "count": 5,
            "comparison": "GTE",
            "limit": 5,
            "over_limit": True,
        }
    ]
    assert investigator._tool_outcome(
        "list_transactions", {"transactions": [], "truncated": True}
    ) == {
        "status": "completed",
        "records_returned": 0,
        "truncated": True,
    }
    assert (
        investigator._tool_outcome(
            "list_transaction_details", {"lines": [], "lines_truncated": True}
        )["truncated"]
        is True
    )
    assert investigator._tool_outcome("list_transactions", {"error": "unavailable"}) == {
        "status": "failed"
    }
    assert investigator._tool_outcome(
        "list_configured_transaction_rule_context", {"findings": [{"exception_type": "X"}]}
    )["observation"]["configured_transaction_rule_context"]["findings"] == [
        {"exception_type": "X", "current_rules": []}
    ]


def test_product_tool_trace_keeps_reviewable_catalog_and_source_facts_only():
    catalog = investigator._tool_outcome(
        "lookup_item_catalog",
        {
            "catalog_status": "applied_snapshot",
            "catalog_source": "Applied Product catalog",
            "catalog_revision": 12,
            "effective_date_support": "not_recorded",
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-12",
                    "transaction_line_ids": ["line-1"],
                    "private_note": "drop this field",
                }
            ],
            "internal_debug": "drop this field",
        },
    )["observation"]
    assert catalog["catalog_revision"] == 12
    assert catalog["items"][0] == {
        "item_code": "SKU-NEW",
        "status": "not_found_in_applied_snapshot",
        "catalog_snapshot_id": "snapshot-12",
        "transaction_line_ids": ["line-1"],
    }
    assert "internal_debug" not in catalog

    source = investigator._tool_outcome(
        "get_source_record",
        {
            "source_record_id": "POS-1",
            "source_system": "POS",
            "status": "Processed",
            "payload": json.dumps(
                {
                    "item_code": "SKU-NEW",
                    "item_status": "NOT_FOR_SALE",
                    "customer_name": "Private name",
                }
            ),
            "catalog_recheck": {
                "catalog_status": "applied_snapshot",
                "catalog_revision": 12,
                "items": [{"item_code": "SKU-NEW", "status": "not_found_in_applied_snapshot"}],
                "private_note": "drop this field",
            },
        },
    )["observation"]
    assert source["source_context"] == {"item_code": "SKU-NEW", "item_status": "NOT_FOR_SALE"}
    assert source["catalog_recheck"]["catalog_revision"] == 12
    assert "private_note" not in source["catalog_recheck"]
    assert "customer_name" not in json.dumps(source)


def test_transaction_rule_tool_trace_keeps_reviewable_config_and_drops_unapproved_fields():
    outcome = investigator._tool_outcome(
        "list_configured_transaction_rule_context",
        {
            "status": "current_release_available",
            "release_id": "release-21",
            "case_scope": {"store_id": "S1", "business_date": "2026-10-01", "secret": "drop"},
            "historical_revision_warning": "Historical revision unavailable.",
            "internal_debug": "drop",
            "findings": [
                {
                    "exception_source_record_id": "exception-1",
                    "exception_type": "HIGH_VALUE_ORDER",
                    "detection_origin": "rule",
                    "detected_rule_id": "rule-1",
                    "detected_rule_name": "High-value sale",
                    "current_rule_status": "matching_rule_id_and_error_code",
                    "current_rules": [
                        {
                            "source_record_id": "rule-source-1",
                            "rule_id": "rule-1",
                            "name": "High-value sale",
                            "revision": 3,
                            "location_traits": ["North", {"private": "drop"}],
                            "conditions": [
                                {"field": "signed_amount", "operator": "gt", "value": "5000"}
                            ],
                            "unapproved_field": "drop",
                        }
                    ],
                }
            ],
        },
    )

    context = outcome["observation"]["configured_transaction_rule_context"]
    assert context["release_id"] == "release-21"
    assert context["historical_revision_warning"] == "Historical revision unavailable."
    assert context["case_scope"] == {"store_id": "S1", "business_date": "2026-10-01"}
    rule = context["findings"][0]["current_rules"][0]
    assert rule["revision"] == 3
    assert rule["location_traits"] == ["North"]
    assert rule["conditions"] == [{"field": "signed_amount", "operator": "gt", "value": "5000"}]
    assert "unapproved_field" not in rule


async def seed():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    _TEST_ENGINES.append(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    async with Session() as db:
        case = Case(
            id="c1",
            case_number="CASE-1",
            case_type="Reconciliation",
            business_date="2026-10-01",
            store_id="S1",
        )
        db.add(case)
        ids = {}
        for store, key in (("S1", "in"), ("S2", "out")):
            sr = SourceRecord(
                id=str(uuid.uuid4()),
                source_system="POS",
                source_version="1",
                source_record_id=key,
                delivery_id="d",
                payload=b'{"k":"v"}',
                payload_hash="h",
                received_at=now,
                source_event_time=now,
            )
            db.add(sr)
            await db.flush()
            t = CanonicalTransaction(
                id=str(uuid.uuid4()),
                business_date="2026-10-01",
                transaction_date=now,
                event_timestamp=now,
                processing_timestamp=now,
                settlement_date="2026-10-02",
                transaction_type="Sale",
                source_lineage="POS",
                signed_amount=Decimal("10"),
                store_id=store,
                channel_id="c",
                source_record_id=sr.id,
            )
            db.add(t)
            ids[key] = (t.id, sr.id)
        exc = Exc(
            id="e1",
            case_id="c1",
            exception_type="UNMATCHED_SALE",
            exception_family="x",
            source_system="POS",
            detection_origin="d",
            detection_rule_id="r",
            exception_amount=Decimal("10"),
            estimated_exposure=Decimal("10"),
            severity="High",
            confidence="High",
            close_impact="None",
        )
        db.add(exc)
        await db.commit()
    return Session, case, exc, ids


def block(type_, **kw):
    return NS(type=type_, **kw)


class FakeClient:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.messages = NS(create=self.create)

    async def create(self, **_):
        response = self.scripted.pop(0)
        if isinstance(response, Exception):
            raise response
        return NS(content=response, usage=NS(input_tokens=5, output_tokens=3))


def test_grounded_citation_kept_and_fabricated_rejected():
    async def go():
        Session, case, exc, ids = await seed()
        tid, _ = ids["in"]
        client = FakeClient(
            [
                [block("tool_use", id="1", name="list_transactions", input={})],
                [
                    block(
                        "tool_use",
                        id="2",
                        name="submit_findings",
                        input={
                            "summary": "s",
                            "hypotheses": [
                                {
                                    "cause": "Capture not submitted",
                                    "verdict": "supported",
                                    "cited_ids": [tid, "made-up"],
                                    "reasoning": "r",
                                },
                                {
                                    "cause": "Processor file missing",
                                    "verdict": "supported",
                                    "cited_ids": ["made-up"],
                                    "reasoning": "r",
                                },
                            ],
                        },
                    )
                ],
            ]
        )
        async with Session() as db:
            out = await investigator.run(db, case, [exc], "Unmatched Sale", ["a"], client=client)
        h = out["result"]["hypotheses"]
        assert h[0]["cited_ids"] == [tid] and h[0]["verdict"] == "supported"
        assert h[1]["verdict"] == "inconclusive"
        assert out["result"]["rejected_citations"] == ["made-up", "made-up"]
        assert out["trace"]["tool_calls"][0]["tool"] == "list_transactions"
        assert out["trace"]["tool_calls"][0]["status"] == "completed"
        assert out["trace"]["tool_calls"][0]["records_returned"] == 1
        assert out["trace"]["input_tokens"] == 10
        assert out["trace"]["output_tokens"] == 6

    run(go())


@pytest.mark.parametrize(
    ("status", "retry_reason"),
    [(429, "provider_rate_limit"), (503, "provider_unavailable"), (None, "timeout")],
)
def test_messages_api_retries_one_transient_request_without_replaying_evidence(
    monkeypatch, status, retry_reason
):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)

    async def go():
        Session, case, exc, ids = await seed()
        limited = TimeoutError("provider response detail stays private") if status is None else RuntimeError(
            "provider response detail stays private"
        )
        if status is not None:
            limited.status_code = status
        client = FakeClient(
            [
                limited,
                [block("tool_use", id="1", name="list_transactions", input={})],
                [
                    block(
                        "tool_use",
                        id="2",
                        name="submit_findings",
                        input={
                            "summary": "The source records remain unmatched.",
                            "hypotheses": [
                                {
                                    "cause": "Capture not submitted",
                                    "verdict": "supported",
                                    "cited_ids": [ids["in"][0]],
                                    "reasoning": "The payment source has no matching transaction.",
                                }
                            ],
                        },
                    )
                ],
            ]
        )
        async with Session() as db:
            out = await investigator.run(db, case, [exc], "Unmatched Sale", ["a"], client=client)

        assert out["result"]["hypotheses"][0]["cited_ids"] == [ids["in"][0]]
        assert [call["tool"] for call in out["trace"]["tool_calls"]] == ["list_transactions"]
        assert out["trace"]["provider_retries"] == [
            {"turn": 1, "retry": 1, "reason": retry_reason, "wait_seconds": 1.0}
        ]
        assert len(client.scripted) == 0

    run(go())


def test_messages_api_stops_after_a_single_rate_limit_retry(monkeypatch):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)

    async def go():
        Session, case, exc, _ = await seed()
        first = RuntimeError("first provider detail")
        first.status_code = 429
        second = RuntimeError("second provider detail")
        second.status_code = 429
        client = FakeClient([first, second])
        async with Session() as db:
            out = await investigator.run(db, case, [exc], "Unmatched Sale", ["a"], client=client)

        assert out["result"] is None
        assert out["trace"]["failure_code"] == "provider_rate_limit"
        assert len(out["trace"]["provider_retries"]) == 1
        assert len(client.scripted) == 0

    run(go())


@pytest.mark.parametrize(("status", "failure_code"), [(400, "provider_request"), (401, "provider_auth")])
def test_messages_api_does_not_retry_terminal_provider_rejections(monkeypatch, status, failure_code):
    async def no_wait(_seconds):
        raise AssertionError("terminal provider errors must not be retried")

    monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)

    async def go():
        Session, case, exc, _ = await seed()
        error = RuntimeError("private provider response")
        error.status_code = status
        client = FakeClient(
            [error, [block("tool_use", id="1", name="list_transactions", input={})]]
        )
        async with Session() as db:
            out = await investigator.run(db, case, [exc], "Unmatched Sale", ["a"], client=client)

        assert out["result"] is None
        assert out["trace"]["failure_code"] == failure_code
        assert out["trace"].get("provider_retries", []) == []
        assert len(client.scripted) == 1
        assert "private provider response" not in str(out["trace"])

    run(go())


def test_late_active_product_update_does_not_prove_historical_item_availability():
    result = investigator.validate(
        {
            "summary": "The item was absent at transaction time.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["transaction", "line", "product"],
                    "reasoning": "The item update was later than the transaction.",
                }
            ],
        },
        {"transaction", "line", "product", "catalog-snapshot"},
        item_catalog_lookup={
            "effective_date_support": "not_recorded",
            "items": [
                {
                    "item_code": "SKU-LATE",
                    "status": "active",
                    "updated_after_case_detection": True,
                    "effective_date_support": "not_recorded",
                    "catalog_reference_id": "product",
                    "catalog_snapshot_id": "catalog-snapshot",
                }
            ],
        },
    )

    hypothesis = result["hypotheses"][0]
    assert hypothesis["verdict"] == "inconclusive"
    assert "no effective date or historical snapshot" in hypothesis["reasoning"]
    assert hypothesis["cited_ids"] == ["transaction", "line", "product", "catalog-snapshot"]
    assert "SKU-LATE as active" in result["summary"]
    assert "establishes whether" in result["summary"]


def test_product_lookup_gap_does_not_replace_non_product_case_summary():
    result = investigator.validate(
        {
            "summary": "Register 001 is absent from the current Register references.",
            "hypotheses": [
                {
                    "cause": "The POS register ID is missing from active references",
                    "verdict": "supported",
                    "cited_ids": ["source-1", "line-1", "register-reference-1"],
                    "reasoning": "POS records contain Register 001, which the reference lookup did not find.",
                }
            ],
        },
        {"source-1", "line-1", "register-reference-1", "product-snapshot-1"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "QA-TEE",
                    "status": "active",
                    "catalog_snapshot_id": "product-snapshot-1",
                    "source_record_ids": ["source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
        source_records={
            "source-1": {
                "source_record_id": "source-1",
                "source_system": "POS",
                "payload": '{"register_id":"001","item_code":null}',
                "truncated": False,
            }
        },
    )

    assert result["summary"] == "Register 001 is absent from the current Register references."
    assert [item["cause"] for item in result["hypotheses"]] == [
        "The POS register ID is missing from active references"
    ]
    assert "Product" not in result["summary"]


def test_pos_code_mapping_conflict_keeps_product_absence_inconclusive():
    result = investigator.validate(
        {
            "summary": "The Product code is missing from the Product table.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["source-1", "line-1", "snapshot-1", "store-ref-1"],
                    "reasoning": (
                        "POS sent SKU-NEW and the normalized code is absent. The unrelated Store "
                        "reference is also missing, so the source must have suppressed the Product."
                    ),
                }
            ],
        },
        {"source-1", "line-1", "snapshot-1", "store-ref-1"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "D335774F58F-SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-1",
                    "source_record_ids": ["source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
        source_records={
            "source-1": {
                "source_record_id": "source-1",
                "source_system": "POS",
                "payload": '{"item_code":"SKU-NEW"}',
                "truncated": False,
            }
        },
    )

    missing_product = next(
        hypothesis
        for hypothesis in result["hypotheses"]
        if hypothesis["cause"] == "Product missing from the Product table"
    )
    mismatch = next(
        hypothesis
        for hypothesis in result["hypotheses"]
        if hypothesis["cause"] == "POS source code differs from normalized Product code"
    )
    assert missing_product["verdict"] == "inconclusive"
    assert "mapping" in missing_product["reasoning"].lower()
    assert mismatch["verdict"] == "inconclusive"
    assert mismatch["cited_ids"] == ["source-1", "line-1"]
    assert "store-ref-1" not in missing_product["cited_ids"]
    assert "source code differs" in result["summary"].lower()


def test_separate_source_and_normalized_product_lookups_are_validated_together():
    tools = EvidenceTools(object(), NS(id="case-1"))
    snapshot = {
        "catalog_status": "applied_snapshot",
        "catalog_revision": 2,
        "catalog_snapshot_id": "snapshot-2",
        "truncated": False,
    }
    tools.item_catalog_lookups = [
        {
            **snapshot,
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-2",
                    "source_record_ids": ["source-1"],
                    "transaction_ids": ["transaction-1"],
                    "transaction_line_ids": [],
                }
            ],
        },
        {
            **snapshot,
            "items": [
                {
                    "item_code": "D335774F58F-SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-2",
                    "source_record_ids": ["source-1"],
                    "transaction_ids": ["transaction-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
    ]

    combined = tools.item_catalog_lookup_for_validation()
    assert {item["item_code"] for item in combined["items"]} == {
        "SKU-NEW",
        "D335774F58F-SKU-NEW",
    }
    result = investigator.validate(
        {
            "summary": "The Product is missing.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "reasoning": "Both codes are missing from the current snapshot.",
                    "cited_ids": ["source-1", "line-1", "snapshot-2"],
                }
            ],
        },
        {"source-1", "line-1", "snapshot-2"},
        item_catalog_lookup=combined,
        source_records={
            "source-1": {
                "source_record_id": "source-1",
                "source_system": "POS",
                "payload": '{"item_code":"SKU-NEW"}',
                "truncated": False,
            }
        },
    )
    missing_product = result["hypotheses"][0]
    mismatch = next(
        item for item in result["hypotheses"] if item["cause"] == "POS source code differs from normalized Product code"
    )
    assert missing_product["verdict"] == "inconclusive"
    assert "Both POS code SKU-NEW and normalized code" in missing_product["reasoning"]
    assert "current applied Product snapshot" in missing_product["reasoning"]
    assert "sale-date history" in missing_product["reasoning"]
    assert mismatch["verdict"] == "inconclusive"


def test_catalog_snapshot_change_between_source_and_line_lookups_is_inconclusive():
    tools = EvidenceTools(object(), NS(id="case-1"))
    base = {
        "catalog_status": "applied_snapshot",
        "truncated": False,
        "items": [],
    }
    tools.item_catalog_lookups = [
        {**base, "catalog_revision": 1, "catalog_snapshot_id": "snapshot-1"},
        {**base, "catalog_revision": 2, "catalog_snapshot_id": "snapshot-2"},
    ]

    combined = tools.item_catalog_lookup_for_validation()
    assert combined["catalog_status"] == "catalog_snapshot_changed_during_lookup"
    assert combined["truncated"] is True


def test_supported_product_absence_requires_linked_source_code_check():
    result = investigator.validate(
        {
            "summary": "The Product is missing.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["source-1", "line-1", "snapshot-1"],
                    "reasoning": "The normalized Product code was not found.",
                }
            ],
        },
        {"source-1", "line-1", "snapshot-1"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-1",
                    "source_record_ids": ["source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
        source_records={},
    )

    hypothesis = result["hypotheses"][0]
    assert hypothesis["verdict"] == "inconclusive"
    assert "source product code was not verified" in hypothesis["reasoning"].lower()
    assert "source code was not verified" in result["summary"].lower()


def test_nested_pos_line_items_verify_the_source_product_code():
    result = investigator.validate(
        {
            "summary": "The Product is missing.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["source-1", "line-1", "snapshot-1"],
                    "reasoning": "The Product code was not found in the current applied snapshot.",
                }
            ],
        },
        {"source-1", "line-1", "snapshot-1"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-1",
                    "source_record_ids": ["source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
        source_records={
            "source-1": {
                "source_record_id": "source-1",
                "source_system": "POS",
                "truncated": False,
                "payload": json.dumps(
                    {"transaction": {"line_items": [{"item_code": "SKU-NEW"}]}}
                ),
            }
        },
    )

    hypothesis = result["hypotheses"][0]
    assert hypothesis["verdict"] == "supported"
    assert "source code was not verified" not in hypothesis["reasoning"].lower()
    assert "source code was not verified" not in result["summary"].lower()


def test_multi_item_pos_payload_keeps_unlinked_line_mapping_inconclusive():
    line_items = [{"item_code": f"OTHER-{index}"} for index in range(20)]
    line_items.append({"item_code": "SKU-NEW"})
    result = investigator.validate(
        {
            "summary": "The Product is missing.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["source-1", "line-1", "snapshot-1"],
                    "reasoning": "The Product code was not found in the current applied snapshot.",
                }
            ],
        },
        {"source-1", "line-1", "snapshot-1"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "SKU-NEW",
                    "status": "not_found_in_applied_snapshot",
                    "catalog_snapshot_id": "snapshot-1",
                    "source_record_ids": ["source-1"],
                    "transaction_line_ids": ["line-1"],
                }
            ],
        },
        source_records={
            "source-1": {
                "source_record_id": "source-1",
                "source_system": "POS",
                "truncated": False,
                "payload": json.dumps({"transaction": {"line_items": line_items}}),
            }
        },
    )

    assert result["hypotheses"][0]["verdict"] == "inconclusive"
    assert "contains the normalized product code" in result["summary"].lower()
    assert "cannot be tied to the affected transaction line" in result["summary"].lower()


def test_evidence_tools_retain_linked_source_record_for_conclusion_validation(monkeypatch):
    tools = EvidenceTools(object(), NS(id="case-1"), {"get_source_record"})
    tools.seen_ids.add("source-1")

    async def get_source_record(source_record_id):
        return {
            "source_record_id": source_record_id,
            "source_system": "POS",
            "payload": '{"item_code":"SKU-NEW"}',
            "truncated": False,
        }

    monkeypatch.setattr(tools, "get_source_record", get_source_record)
    result = run(tools.call("get_source_record", {"source_record_id": "source-1"}))

    assert result["source_record_id"] == "source-1"
    assert tools.seen_source_records == {"source-1": result}


@pytest.mark.parametrize(
    "catalog_lookup",
    [
        pytest.param(
            {
                "catalog_status": "applied_snapshot",
                "truncated": True,
                "items": [
                    {
                        "item_code": "SKU-17",
                        "status": "not_found_in_applied_snapshot",
                        "catalog_snapshot_id": "snapshot",
                    }
                ],
            },
            id="partial-result",
        ),
        pytest.param(None, id="lookup-not-run"),
    ],
)
def test_incomplete_product_catalog_lookup_cannot_support_product_absence(catalog_lookup):
    result = investigator.validate(
        {
            "summary": "The Product code is absent from the Product table.",
            "hypotheses": [
                {
                    "cause": "Product code absent from applied snapshot",
                    "verdict": "supported",
                    "cited_ids": ["line", "snapshot"],
                    "reasoning": "The current partial lookup returned no matching row.",
                }
            ],
        },
        {"line", "snapshot"},
        item_catalog_lookup=catalog_lookup,
    )

    assert result["hypotheses"][0]["verdict"] == "inconclusive"
    assert "partial" in result["hypotheses"][0]["reasoning"].lower()
    assert "lookup was incomplete" in result["summary"].lower()


def test_late_active_product_with_recorded_validity_covering_sale_date_is_not_downgraded():
    result = investigator.validate(
        {
            "summary": "The Product was valid on the transaction date.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["transaction", "line", "product"],
                    "reasoning": "The Product setup record includes an approved effective date.",
                }
            ],
        },
        {"transaction", "line", "product", "catalog-snapshot"},
        item_catalog_lookup={
            "catalog_status": "applied_snapshot",
            "truncated": False,
            "items": [
                {
                    "item_code": "SKU-LATE",
                    "status": "active",
                    "updated_after_case_detection": True,
                    "effective_date_support": "recorded",
                    "valid_on_business_date": True,
                    "effective_from": "2026-10-01",
                    "catalog_reference_id": "product",
                    "catalog_snapshot_id": "catalog-snapshot",
                }
            ],
        },
    )

    assert result["hypotheses"][0]["verdict"] == "supported"


def test_out_of_effective_date_product_is_not_described_as_missing_from_product_table():
    result = investigator.validate(
        {
            "summary": "The Product is missing.",
            "hypotheses": [
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "supported",
                    "cited_ids": ["transaction", "line", "product"],
                    "reasoning": "There is a Product record but it is not valid on the sale date.",
                }
            ],
        },
        {"transaction", "line", "product"},
        item_catalog_lookup={
            "items": [
                {
                    "item_code": "SKU-LATE",
                    "status": "not_effective_on_business_date",
                    "effective_date_support": "recorded",
                    "valid_on_business_date": False,
                    "catalog_reference_id": "product",
                }
            ]
        },
    )

    assert result["hypotheses"][0]["verdict"] == "inconclusive"
    assert "separate Product validity finding" in result["hypotheses"][0]["reasoning"]
    assert "not a claim that the Product code was absent" in result["summary"]


def test_messages_agent_cannot_overstate_late_product_update_without_effective_date():
    async def go():
        Session, case, exc, ids = await seed()
        transaction_id, _ = ids["in"]
        line_id = "late-product-line"
        product_id = "late-product-reference"
        async with Session() as db:
            transaction = await db.get(CanonicalTransaction, transaction_id)
            transaction.source_lineage = "pos-map-v1"
            db.add(
                TransactionLine(
                    id=line_id,
                    transaction_id=transaction_id,
                    line_no=1,
                    item_code="ITEM-LATE",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10"),
                    gross_amount=Decimal("10"),
                )
            )
            db.add(
                FoundationReference(
                    id=product_id,
                    category="Item",
                    code="ITEM-LATE",
                    name="Late item",
                    active=True,
                    updated_by="product-data-steward",
                    updated_at=datetime.now(UTC) + timedelta(days=1),
                )
            )
            await db.flush()
            client = FakeClient(
                [
                    [block("tool_use", id="1", name="list_transactions", input={})],
                    [
                        block(
                            "tool_use",
                            id="2",
                            name="list_transaction_details",
                            input={"transaction_ids": [transaction_id]},
                        )
                    ],
                    [
                        block(
                            "tool_use",
                            id="3",
                            name="lookup_item_catalog",
                            input={"item_codes": ["ITEM-LATE"]},
                        )
                    ],
                    [
                        block(
                            "tool_use",
                            id="4",
                            name="submit_findings",
                            input={
                                "summary": "The item was absent at transaction time.",
                                "hypotheses": [
                                    {
                                        "cause": "Product missing from the Product table",
                                        "verdict": "supported",
                                        "cited_ids": [transaction_id, line_id, product_id],
                                        "reasoning": "The item update was later than the sale.",
                                    }
                                ],
                            },
                        )
                    ],
                ]
            )
            out = await investigator.run(
                db,
                case,
                [exc],
                "Item Not Found",
                ["Product missing from the Product table"],
                client=client,
            )
            hypothesis = out["result"]["hypotheses"][0]
            assert hypothesis["verdict"] == "inconclusive"
            assert product_id in hypothesis["cited_ids"]
            assert "establishes whether" in out["result"]["summary"]

    run(go())


def test_messages_agent_checks_both_codes_when_pos_and_normalized_product_codes_differ():
    async def go():
        Session, case, exc, ids = await seed()
        transaction_id, source_id = ids["in"]
        line_id = "mapped-product-line"
        snapshot_id = "product-snapshot"
        async with Session() as db:
            case.case_type = "Scenario demonstration"
            exc.exception_type = "SKU_NOT_FOUND"
            transaction = await db.get(CanonicalTransaction, transaction_id)
            transaction.source_lineage = "pos-map-v1"
            source = await db.get(SourceRecord, source_id)
            source.payload = b'{"item_code":"SKU-NEW"}'
            source.payload_hash = "source-payload-hash"
            db.add(
                TransactionLine(
                    id=line_id,
                    transaction_id=transaction_id,
                    line_no=1,
                    item_code="D335774F58F-SKU-NEW",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10"),
                    gross_amount=Decimal("10"),
                )
            )
            db.add(
                AuditEvent(
                    id=snapshot_id,
                    event_type="DEMO_ITEM_CATALOG_SNAPSHOT",
                    actor="demo.seed",
                    object_type="Case",
                    object_id=case.id,
                    case_id=case.id,
                    action_description="Applied Product snapshot for test",
                    after_state={"applied_generation": 1},
                )
            )
            await db.flush()
            client = FakeClient(
                [
                    [block("tool_use", id="1", name="list_transactions", input={})],
                    [
                        block(
                            "tool_use",
                            id="2",
                            name="list_transaction_details",
                            input={"transaction_ids": [transaction_id]},
                        )
                    ],
                    [
                        block(
                            "tool_use",
                            id="3",
                            name="lookup_item_catalog",
                            input={"item_codes": ["D335774F58F-SKU-NEW"]},
                        )
                    ],
                    [
                        block(
                            "tool_use",
                            id="4",
                            name="get_source_record",
                            input={"source_record_id": source_id},
                        )
                    ],
                    [
                        block(
                            "tool_use",
                            id="5",
                            name="submit_findings",
                            input={
                                "summary": "The Product is missing from the Product table.",
                                "hypotheses": [
                                    {
                                        "cause": "Product missing from the Product table",
                                        "verdict": "supported",
                                        "cited_ids": [source_id, line_id, snapshot_id],
                                        "reasoning": "The normalized Product code is absent.",
                                    }
                                ],
                            },
                        )
                    ],
                ]
            )

            out = await investigator.run(
                db,
                case,
                [exc],
                "Product not found",
                ["Product missing from the Product table"],
                client=client,
            )

            product_absence = next(
                hypothesis
                for hypothesis in out["result"]["hypotheses"]
                if hypothesis["cause"] == "Product missing from the Product table"
            )
            mismatch = next(
                hypothesis
                for hypothesis in out["result"]["hypotheses"]
                if hypothesis["cause"] == "POS source code differs from normalized Product code"
            )
            assert product_absence["verdict"] == "inconclusive"
            assert mismatch["verdict"] == "inconclusive"
            assert mismatch["cited_ids"] == [source_id, line_id]
            assert "both absent from the current product snapshot" in out["result"]["summary"].lower()

    run(go())


def test_lead_agent_can_cite_validated_specialist_evidence_and_still_reject_fabricated_ids():
    async def go():
        Session, case, exc, _ = await seed()
        specialist_id = "specialist-source-record"
        client = FakeClient(
            [
                [block("tool_use", id="1", name="list_transactions", input={})],
                [
                    block(
                        "tool_use",
                        id="2",
                        name="submit_findings",
                        input={
                            "summary": "s",
                            "hypotheses": [
                                {
                                    "cause": "Cutoff timing",
                                    "verdict": "supported",
                                    "cited_ids": [specialist_id, "fabricated-id"],
                                    "reasoning": "r",
                                }
                            ],
                        },
                    )
                ],
            ]
        )
        async with Session() as db:
            out = await investigator.run(
                db,
                case,
                [exc],
                "Timing difference",
                ["Cutoff timing"],
                client=client,
                trusted_evidence_ids={specialist_id},
            )
        hypothesis = out["result"]["hypotheses"][0]
        assert hypothesis["cited_ids"] == [specialist_id]
        assert hypothesis["verdict"] == "supported"
        assert out["result"]["rejected_citations"] == ["fabricated-id"]

    run(go())


def test_findings_are_deferred_when_evidence_is_requested_in_same_response():
    async def go():
        Session, case, exc, ids = await seed()
        transaction_id, _ = ids["in"]
        client = FakeClient(
            [
                [
                    block("tool_use", id="lookup", name="list_transactions", input={}),
                    block(
                        "tool_use",
                        id="early-submit",
                        name="submit_findings",
                        input={
                            "summary": "Premature summary",
                            "hypotheses": [
                                {
                                    "cause": "Capture not submitted",
                                    "verdict": "supported",
                                    "cited_ids": [transaction_id],
                                    "reasoning": "Premature conclusion",
                                }
                            ],
                        },
                    ),
                ],
                [
                    block(
                        "tool_use",
                        id="final-submit",
                        name="submit_findings",
                        input={
                            "summary": "Reviewed evidence",
                            "hypotheses": [
                                {
                                    "cause": "Capture not submitted",
                                    "verdict": "supported",
                                    "cited_ids": [transaction_id],
                                    "reasoning": "The transaction record supports this finding.",
                                }
                            ],
                        },
                    )
                ],
            ]
        )

        async with Session() as db:
            outcome = await investigator.run(
                db, case, [exc], "Unmatched Sale", ["a"], client=client
            )

        assert outcome["result"]["summary"] == "Reviewed evidence"
        hypothesis = outcome["result"]["hypotheses"][0]
        assert hypothesis["verdict"] == "supported"
        assert hypothesis["cited_ids"] == [transaction_id]
        assert outcome["trace"]["tool_calls"][0]["tool"] == "list_transactions"
        assert outcome["trace"]["tool_calls"][0]["records_returned"] > 0
        assert outcome["trace"]["conclusion_attempts"] == [
            {
                "status": "deferred",
                "reason": "Evidence calls were requested in the same response; findings must be resubmitted after reviewing their results.",
            }
        ]

    run(go())


@pytest.mark.parametrize(
    ("run_source", "pass_run_source"),
    [("manual", False), ("bulk_action", True), ("automatic_batch", True)],
)
def test_agent_run_and_recommendation_are_persisted_with_an_exact_audit_link(
    monkeypatch, run_source, pass_run_source
):
    from apps.agents import agent_settings, investigation_service, llm
    from apps.agents import specialists as specialist_module
    from integrations.ontology.ontology_integration import integration

    async def no_refresh():
        return set()

    async def settings(_db):
        return {
            "investigator_enabled": True,
            "model": "fixture-model",
            "tools": ["list_transactions"],
        }

    async def no_specialists(*_args, **_kwargs):
        return {"reports": [], "deferred_exception_types": []}

    def render_specialists(_plan):
        return ""

    async def run_agent(*_args, **_kwargs):
        return {
            "result": {"summary": "Fixture review", "hypotheses": []},
            "trace": {"tool_calls": []},
        }

    def render_agent(_result):
        return "Fixture review"

    async def unexpected_fallback(*_args, **_kwargs):
        raise AssertionError("A recorded agent result should not use narrative fallback")

    monkeypatch.setattr(integration, "refresh", no_refresh)
    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(specialist_module, "investigate_for_case", no_specialists)
    monkeypatch.setattr(specialist_module, "render_reports", render_specialists)
    monkeypatch.setattr(investigation_service.investigator, "run", run_agent)
    monkeypatch.setattr(investigation_service.investigator, "render", render_agent)
    monkeypatch.setattr(llm, "narrate", unexpected_fallback)

    async def scenario():
        Session, case, exception, _ = await seed()
        async with Session() as db:
            source_kwargs = {"run_source": run_source} if pass_run_source else {}
            recommendation = await investigation_service.run_investigation(
                db, case, [exception], use_agent=True, **source_kwargs
            )
            events = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .where(AuditEvent.case_id == case.id)
                        .order_by(AuditEvent.seq, AuditEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            agent_event = next(event for event in events if event.event_type == "AGENT_RUN")
            completed = next(
                event for event in events if event.event_type == "INVESTIGATION_COMPLETED"
            )
            assert agent_event.id == agent_event.after_state["agent_run_id"]
            assert agent_event.after_state["run_source"] == run_source
            assert completed.after_state["agent_run_id"] == agent_event.id
            assert completed.after_state["investigation_id"] == recommendation.investigation_id
            assert completed.after_state["recommendation_id"] == recommendation.id
            assert completed.after_state["recommendation_action"] == recommendation.action_class

    run(scenario())


def test_possible_shopify_duplicate_recommendation_preserves_human_review(monkeypatch):
    from integrations.ontology import nimbus

    monkeypatch.setattr(nimbus, "agent_level", lambda _exception_type: "propose")
    additions = []
    db = NS(add=additions.append)
    case = NS(
        id="possible-duplicate-case",
        evidence_completeness=0,
        status="Open",
        investigation_status="Pending",
        total_exception_amount=Decimal("20"),
    )
    exception = NS(
        id="possible-duplicate-exception",
        exception_type="SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
        exception_amount=Decimal("20"),
    )
    evidence = {
        "Shopify order": [
            {"source_record_id": "order-2", "transaction_id": "order-2", "source_system": "Shopify"}
        ],
        "Line items": [
            {"source_record_id": "order-2", "transaction_id": "order-2", "source_system": "Shopify"}
        ],
        "Customer order history": [
            {"source_record_id": "order-1", "transaction_id": "order-1", "source_system": "Shopify"}
        ],
    }

    recommendation = nimbus.investigate(db, case, [exception], evidence)

    assert recommendation.disposition_type == "Escalation"
    assert recommendation.action_class == "Manual Review"
    assert (
        recommendation.expected_workflow
        == "Confirm whether both orders were intended -> If one was unintended, route the selected order for approved cancellation or refund -> Close only after the decision and its evidence are recorded"
    )


def test_tools_are_scoped_to_case_store():
    async def go():
        Session, case, exc, ids = await seed()
        async with Session() as db:
            tools = EvidenceTools(db, case)
            listed = await tools.call("list_transactions", {})
            assert [t["transaction_id"] for t in listed["transactions"]] == [ids["in"][0]]
            assert "error" in await tools.call(
                "get_source_record", {"source_record_id": ids["out"][1]}
            )
            assert (await tools.call("get_source_record", {"source_record_id": ids["in"][1]}))[
                "payload"
            ]

    run(go())


def test_failure_returns_trace_without_result():
    async def go():
        Session, case, exc, _ = await seed()

        async def boom(**_):
            raise RuntimeError("x")

        client = NS(messages=NS(create=boom))
        async with Session() as db:
            out = await investigator.run(db, case, [exc], "l", [], client=client)
        assert out["result"] is None and out["trace"]["error"] == "RuntimeError"

    run(go())


def test_sdk_and_messages_api_failures_are_both_retained_in_run_trace(monkeypatch):
    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sdk-token")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "api-key")

        sdk_trace = {
            "via": "claude-agent-sdk",
            "error": "TimeoutError",
            "failure_code": "timeout",
            "failure_summary": "SDK timed out before findings.",
            "tool_calls": [{"tool": "list_transactions", "status": "completed"}],
            "provider_retries": [
                {"turn": 1, "retry": 1, "reason": "provider_rate_limit", "wait_seconds": 1.0}
            ],
        }
        api_trace = {
            "error": "APIConnectionError",
            "failure_code": "provider_unavailable",
            "failure_summary": "Messages API unavailable.",
            "tool_calls": [],
            "provider_retries": [
                {"turn": 2, "retry": 1, "reason": "provider_rate_limit", "wait_seconds": 2.0}
            ],
        }

        async def sdk_failure(*_args, **_kwargs):
            return {"result": None, "trace": sdk_trace}

        async def api_failure(*_args, **_kwargs):
            return {"result": None, "trace": api_trace}

        monkeypatch.setattr(investigator, "run_via_sdk", sdk_failure)
        monkeypatch.setattr(investigator, "_run_with_messages_api", api_failure)

        async with Session() as db:
            outcome = await investigator.run(db, case, [exc], "l", [])

        assert outcome["result"] is None
        assert outcome["trace"]["provider_retries"] == [
            {
                "turn": 1,
                "retry": 1,
                "reason": "provider_rate_limit",
                "wait_seconds": 1.0,
                "provider": "claude-agent-sdk",
            },
            {
                "turn": 2,
                "retry": 1,
                "reason": "provider_rate_limit",
                "wait_seconds": 2.0,
                "provider": "messages-api",
            },
        ]
        assert outcome["trace"]["provider_attempts"] == [
            {
                "provider": "claude-agent-sdk",
                "result_returned": False,
                "trace": sdk_trace,
            },
            {
                "provider": "messages-api",
                "result_returned": False,
                "trace": api_trace,
            },
        ]

    run(go())


def test_missing_optional_agent_dependency_returns_fallback(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    result = run(investigator.run_via_sdk(None, None, [], "label", [], query_fn=object()))

    assert result["result"] is None
    assert result["trace"]["error"] == "SDK unavailable"


def test_auto_investigate_processes_new_cases_and_isolates_scope(monkeypatch):
    from apps.agents import investigation_service

    async def no_agent(*_args, **_kwargs):
        return None

    async def no_narrative(*_args, **_kwargs):
        return None

    # Exercise batch orchestration deterministically; model behavior is covered by the SDK tests below.
    monkeypatch.setattr(investigation_service.investigator, "run", no_agent)
    monkeypatch.setattr(investigation_service.llm, "narrate", no_narrative)

    async def go():
        from apps.agents import investigation_service

        Session, case, exc, ids = await seed()
        async with Session() as db:
            n = await investigation_service.auto_investigate(db, "2026-10-01")
            assert n == 1
            from sqlalchemy import select

            c = (await db.execute(select(Case).where(Case.id == "c1"))).scalar_one()
            assert c.investigation_status in ("Awaiting Evidence", "Ready for Decision")
            assert await investigation_service.auto_investigate(db, "2026-10-01") == 0  # idempotent

    run(go())


def test_auto_investigate_continues_after_case_rollback(monkeypatch):
    from apps.agents import investigation_service

    async def go():
        Session, _, _, _ = await seed()
        async with Session() as db:
            db.add(
                Case(
                    id="c2",
                    case_number="CASE-2",
                    case_type="Reconciliation",
                    business_date="2026-10-01",
                    store_id="S1",
                )
            )
            db.add(
                Exc(
                    id="e2",
                    case_id="c2",
                    exception_type="UNMATCHED_SALE",
                    exception_family="x",
                    source_system="POS",
                    detection_origin="d",
                    detection_rule_id="r",
                    exception_amount=Decimal("10"),
                    estimated_exposure=Decimal("10"),
                    severity="High",
                    confidence="High",
                    close_impact="None",
                )
            )
            await db.commit()
            visited = []

            async def investigate(
                _db,
                case,
                _exceptions,
                use_agent=True,
                evidence_cache=None,
                run_source=None,
                agent_batch_state=None,
            ):
                assert run_source == "automatic_batch"
                visited.append(case.id)
                if len(visited) == 1:
                    await evidence_cache.source_rows(case, ["Source record"])
                    assert evidence_cache._source_rows
                    raise RuntimeError("first case failed")
                assert evidence_cache._source_rows == {}
                await evidence_cache.source_rows(case, ["Source record"])
                case.investigation_status = "Awaiting Evidence"

            monkeypatch.setattr(investigation_service, "run_investigation", investigate)
            outcomes = {}
            assert (
                await investigation_service.auto_investigate(db, "2026-10-01", outcomes=outcomes)
                == 1
            )
            assert len(visited) == 2
            assert outcomes == {"selected": 2, "investigated": 1, "failed": 1}
            failure = (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.case_id == visited[0],
                        AuditEvent.event_type == "AGENT_RUN",
                    )
                )
            ).scalar_one()
            assert failure.after_state["status"] == "failed"
            assert failure.after_state["run_source"] == "automatic_batch"
            assert failure.after_state["failure_code"] == "investigation_runtime_error"
            assert failure.after_state["failure_type"] == "RuntimeError"
            assert failure.after_state["failure_phase"] == "initial_investigation"
            assert failure.after_state["failure_summary"].startswith(
                "Automatic investigation stopped"
            )
            assert "first case failed" not in str(failure.after_state)

    run(go())


def test_auto_investigate_pauses_model_calls_for_rest_of_batch_after_rate_limit(monkeypatch):
    from apps.agents import investigation_service

    async def go():
        Session, _, _, _ = await seed()
        async with Session() as db:
            db.add(
                Case(
                    id="c2",
                    case_number="CASE-2",
                    case_type="Reconciliation",
                    business_date="2026-10-01",
                    store_id="S1",
                )
            )
            db.add(
                Exc(
                    id="e2",
                    case_id="c2",
                    exception_type="UNMATCHED_SALE",
                    exception_family="x",
                    source_system="POS",
                    detection_origin="d",
                    detection_rule_id="r",
                    exception_amount=Decimal("5"),
                    estimated_exposure=Decimal("5"),
                    severity="Medium",
                    confidence="High",
                    close_impact="None",
                )
            )
            await db.commit()
            calls = []

            async def investigate(
                _db,
                case,
                _exceptions,
                use_agent=True,
                evidence_cache=None,
                run_source=None,
                agent_batch_state=None,
            ):
                calls.append((case.id, use_agent, agent_batch_state))
                case.investigation_status = "Ready for Decision"
                if len(calls) == 1:
                    agent_batch_state["provider_pause_reason"] = "provider_rate_limit"

            monkeypatch.setattr(investigation_service, "run_investigation", investigate)
            assert await investigation_service.auto_investigate(db, "2026-10-01") == 2
            assert [case_id for case_id, _, _ in calls] == ["c1", "c2"]
            assert [use_agent for _, use_agent, _ in calls] == [True, False]
            assert calls[0][2] is calls[1][2]

    run(go())


def test_next_case_after_batch_rate_limit_records_deferred_ai_review(monkeypatch):
    from apps.agents import agent_settings, investigation_service, investigator, llm
    from integrations.ontology.ontology_integration import integration

    async def no_refresh():
        return set()

    def ontology_context():
        return {"source": "test", "ontology": "v1"}

    async def settings(_db):
        return {"investigator_enabled": True, "model": "test-model", "tools": []}

    async def unexpected_provider_call(*_args, **_kwargs):
        raise AssertionError("model calls must remain paused for the batch")

    monkeypatch.setattr(integration, "refresh", no_refresh)
    monkeypatch.setattr(integration, "context", ontology_context)
    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(investigator, "run", unexpected_provider_call)
    monkeypatch.setattr(llm, "narrate", unexpected_provider_call)

    async def scenario():
        Session, case, exception, _ = await seed()
        async with Session() as db:
            await investigation_service.run_investigation(
                db,
                case,
                [exception],
                use_agent=False,
                run_source="automatic_batch",
                agent_batch_state={"provider_pause_reason": "provider_rate_limit"},
            )
            events = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .where(AuditEvent.case_id == case.id)
                        .order_by(AuditEvent.seq, AuditEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            deferred = next(event for event in events if event.event_type == "AI_REVIEW_DEFERRED")
            assert deferred.action_description == "AI review deferred after a provider rate limit"
            assert deferred.after_state["reason"] == "provider_rate_limit"
            assert deferred.after_state["run_source"] == "automatic_batch"
            assert deferred.after_state["deterministic_checks_active"] is True
            assert not any(event.event_type == "AGENT_RUN" for event in events)

    run(scenario())


def test_resume_waiting_cases_records_failure_without_blocking_other_cases(monkeypatch):
    from apps.agents import investigation_service

    async def go():
        Session, _, _, _ = await seed()
        async with Session() as db:
            case = await db.get(Case, "c1")
            case.investigation_status = "Awaiting Evidence"
            await db.commit()

            async def fail_resume(_db, _case, _exceptions, **_kwargs):
                raise RuntimeError("private source lookup details")

            monkeypatch.setattr(investigation_service, "run_investigation", fail_resume)
            outcomes = {}
            assert (
                await investigation_service.resume_waiting_cases(
                    db, "2026-10-01", {"S1"}, outcomes=outcomes
                )
                == 0
            )
            assert outcomes == {"selected": 1, "resumed": 0, "failed": 1}
            case = await db.get(Case, "c1")
            assert case.investigation_status == "Awaiting Evidence"
            failure = (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.case_id == "c1", AuditEvent.event_type == "AGENT_RUN"
                    )
                )
            ).scalar_one()
            assert failure.after_state["status"] == "failed"
            assert failure.after_state["phase"] == "evidence_resumption"
            assert failure.after_state["failure_code"] == "investigation_runtime_error"
            assert failure.after_state["failure_type"] == "RuntimeError"
            assert failure.after_state["failure_phase"] == "evidence_resumption"
            assert failure.after_state["failure_summary"].startswith(
                "Automatic evidence recheck stopped"
            )
            assert "private source lookup details" not in str(failure.after_state)

    run(go())


def test_investigation_evidence_cache_reuses_store_day_query():
    from apps.agents.investigation_service import InvestigationEvidenceCache

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            statements = []

            @event.listens_for(engine.sync_engine, "before_cursor_execute")
            def record_statement(
                _connection, _cursor, statement, _parameters, _context, _executemany
            ):
                if "FROM canonical_transactions" in statement:
                    statements.append(statement)

            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                cache = InvestigationEvidenceCache(db)
                first_case = NS(store_id="S1", business_date="2026-10-01")
                same_store_day = NS(store_id="S1", business_date="2026-10-01")

                first_rows = await cache.source_rows(first_case, ["Source record"])
                second_rows = await cache.source_rows(same_store_day, ["Source record"])

                assert first_rows == second_rows
                assert first_rows.records == ()
                assert len(statements) == 1
        finally:
            await engine.dispose()

    run(go())


def test_investigation_source_reads_are_capped_per_evidence_scope(monkeypatch):
    from apps.agents import investigation_service

    async def go():
        Session, case, _, _ = await seed()
        async with Session() as db:
            now = datetime.now(UTC)
            for index in range(5):
                source = "POS" if index < 2 else "Processor"
                transaction_type = "Sale" if source == "POS" else "Refund"
                source_record = SourceRecord(
                    id=f"bounded-source-{index}",
                    source_system=source,
                    source_version="1",
                    source_record_id=f"bounded-{index}",
                    delivery_id=f"bounded-delivery-{index}",
                    payload=b"{}",
                    payload_hash=f"hash-{index}",
                    received_at=now,
                    source_event_time=now,
                )
                db.add(source_record)
                db.add(
                    CanonicalTransaction(
                        id=f"bounded-transaction-{index}",
                        business_date=case.business_date,
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=case.business_date,
                        transaction_type=transaction_type,
                        source_lineage=source,
                        signed_amount=Decimal("1"),
                        store_id=case.store_id,
                        channel_id="test",
                        source_record_id=source_record.id,
                    )
                )
            await db.commit()

            monkeypatch.setattr(investigation_service, "MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE", 2)
            rows = await investigation_service.case_source_rows(
                db,
                case,
                ["Source record", "Refund confirmation"],
            )
            pos_evidence = investigation_service.evidence_for_requirement("Source record", rows)
            refund_evidence = investigation_service.evidence_for_requirement(
                "Refund confirmation", rows
            )

            assert (
                len(rows.records) == 4
            )  # two POS and two Processor refunds; no cross-scope starvation
            assert len(pos_evidence) == len(refund_evidence) == 2
            assert all(record["truncated"] for record in (*pos_evidence, *refund_evidence))

            from integrations.ontology import nimbus

            requirements = ["POS journal", "Processor capture status", "Authorization record"]
            evidence = {
                requirement: investigation_service.evidence_for_requirement(
                    requirement,
                    rows,
                    exception_type="UNMATCHED_SALE",
                )
                for requirement in requirements
            }
            recommendation = nimbus.investigate(
                db,
                case,
                [
                    Exc(
                        id="primary",
                        exception_type="UNMATCHED_SALE",
                        exception_amount=Decimal("10"),
                    )
                ],
                evidence,
            )
            await db.flush()
            snapshot = (
                await db.execute(
                    select(EvidenceSnapshot).where(
                        EvidenceSnapshot.case_id == case.id,
                        EvidenceSnapshot.evidence_type == "POS journal",
                    )
                )
            ).scalar_one()
            assert snapshot.evidence_data["source_records_truncated"] is True
            assert case.investigation_status == "Awaiting Evidence"
            assert case.status == "Open"
            assert case.evidence_completeness < 100
            assert recommendation.action_class == "Source Sync Recheck"

    run(go())


def test_stale_store_day_total_keeps_investigation_open_and_requests_retotal(monkeypatch):
    from apps.agents import investigation_service, llm
    from apps.controls.rules.models import ConfiguredAuditRule
    from apps.store_days.models import AuditTotal, StoreDay
    from integrations.ontology.ontology_integration import integration

    async def no_narrative(*_args, **_kwargs):
        return None

    async def no_refresh():
        return set()

    monkeypatch.setattr(llm, "narrate", no_narrative)
    monkeypatch.setattr(integration, "refresh", no_refresh)

    async def go():
        Session, case, exception, _ = await seed()
        async with Session() as db:
            current_exception = await db.get(Exc, exception.id)
            current_exception.exception_type = "CONFIGURED_RULE_VARIANCE"
            current_exception.detection_rule_id = "rule-cash"
            current_exception.exception_amount = Decimal("12.50")
            db.add(
                StoreDay(
                    id="store-day",
                    store_id=case.store_id,
                    business_date=case.business_date,
                    audit_version=1,
                    totals_stale=True,
                )
            )
            db.add(
                AuditTotal(
                    id="stale-cash-total",
                    store_day_id="store-day",
                    audit_version=1,
                    total_name="CASH",
                    calculated_amount=Decimal("112.50"),
                    declared_amount=Decimal("100.00"),
                    variance_amount=Decimal("12.50"),
                    currency="USD",
                )
            )
            db.add(
                ConfiguredAuditRule(
                    id="rule-cash",
                    name="Cash control",
                    total_name="CASH",
                    threshold=Decimal("10.00"),
                    threshold_currency="USD",
                    start_date="2026-01-01",
                    status="Active",
                    enabled=True,
                )
            )
            await db.flush()

            recommendation = await investigation_service.run_investigation(
                db, case, [current_exception], use_agent=False
            )
            current_case = (await db.execute(select(Case).where(Case.id == case.id))).scalar_one()
            snapshots = (
                (
                    await db.execute(
                        select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case.id)
                    )
                )
                .scalars()
                .all()
            )
            calculated = next(row for row in snapshots if row.evidence_type == "Calculated total")

            assert current_case.investigation_status == "Awaiting Evidence"
            assert current_case.status == "Open"
            assert current_case.evidence_completeness == 66
            assert recommendation.action_class == "Source Sync Recheck"
            assert recommendation.expected_workflow == (
                "Re-total the store day and rerun the comparison"
            )
            assert calculated.evidence_status == "Partial"
            assert calculated.evidence_data["source_records_stale"] is True

    run(go())


def test_investigation_source_query_honors_declared_evidence_sources_and_types():
    from apps.agents.investigation_service import case_source_rows

    async def go():
        Session, case, _, _ = await seed()
        async with Session() as db:
            now = datetime.now(UTC)
            inputs = [
                ("shopify", "Shopify", "Order"),
                ("processor-refund", "Processor", "Refund"),
                ("processor-sale", "Processor", "Sale"),
            ]
            for name, source, transaction_type in inputs:
                source_record = SourceRecord(
                    id=f"source-{name}",
                    source_system=source,
                    source_version="1",
                    source_record_id=name,
                    delivery_id=f"delivery-{name}",
                    payload=b"{}",
                    payload_hash="h",
                    received_at=now,
                    source_event_time=now,
                )
                db.add(source_record)
                db.add(
                    CanonicalTransaction(
                        id=f"transaction-{name}",
                        business_date=case.business_date,
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=case.business_date,
                        transaction_type=transaction_type,
                        source_lineage=source,
                        signed_amount=Decimal("1"),
                        store_id=case.store_id,
                        channel_id="test",
                        source_record_id=source_record.id,
                    )
                )
            await db.commit()

            source_rows = await case_source_rows(db, case, ["Source record"])
            refund_rows = await case_source_rows(db, case, ["Refund confirmation"])
            lineage_rows = await case_source_rows(db, case, ["Source transaction lineage"])

            assert {record.source_system for _, record in source_rows} == {"POS"}
            assert [
                (txn.transaction_type, record.source_system) for txn, record in refund_rows
            ] == [("Refund", "Processor")]
            assert {record.source_system for _, record in lineage_rows} == {
                "POS",
                "Shopify",
                "Processor",
            }

    run(go())


def test_shadow_report_classifies_agreement():
    from apps.agents.routes import shadow_report

    sup = {"hypotheses": [{"verdict": "supported", "cited_ids": ["x"]}]}
    unsup = {"hypotheses": [{"verdict": "supported", "cited_ids": []}]}  # ungrounded does not count
    rep = shadow_report(
        runs={"a": sup, "b": unsup, "c": sup, "d": None, "e": sup},
        decisions={"a": "Approved", "b": "Approved", "c": "Rejected", "d": "Approved"},
        types={k: "T" for k in "abcde"},
    )
    assert rep["by_exception_type"]["T"] == {
        "cases": 4,
        "agree": 1,
        "missed": 1,
        "overconfident": 1,
        "agent_failed": 1,
    }


def test_shadow_endpoint_streams_latest_run_and_decision_per_case():
    async def go():
        from apps.agents.routes import shadow

        Session, _case, _exc, _ids = await seed()
        now = datetime.now(UTC)
        async with Session() as db:
            db.add(
                Recommendation(
                    id="recommendation-shadow",
                    case_id="c1",
                    investigation_id="investigation-shadow",
                    disposition_type="Timing",
                    action_class="test",
                    expected_workflow="review",
                    financial_impact=Decimal("0"),
                    confidence="High",
                )
            )
            db.add(
                Case(
                    id="c2",
                    case_number="CASE-2",
                    case_type="Reconciliation",
                    business_date="2026-10-01",
                    store_id="S2",
                )
            )
            db.add_all(
                [
                    AuditEvent(
                        id="run-old",
                        event_type="AGENT_RUN",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id="c1",
                        case_id="c1",
                        action_description="Old run",
                        after_state={"result": None},
                        created_at=now.replace(year=now.year - 1),
                    ),
                    AuditEvent(
                        id="run-new",
                        event_type="AGENT_RUN",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id="c1",
                        case_id="c1",
                        action_description="Latest run",
                        after_state={
                            "result": {
                                "hypotheses": [
                                    {
                                        "cause": "Balanced settlement timing",
                                        "verdict": "supported",
                                        "cited_ids": ["source", "case-evidence"],
                                    }
                                ]
                            }
                        },
                        created_at=now,
                    ),
                    HumanDecision(
                        id="decision-old",
                        case_id="c1",
                        recommendation_id="recommendation-shadow",
                        decision_type="Approval",
                        decision="Rejected",
                        actor="finance-old",
                        authority_check="Authorized",
                        created_at=now.replace(year=now.year - 1),
                    ),
                    HumanDecision(
                        id="decision-new",
                        case_id="c1",
                        recommendation_id="recommendation-shadow",
                        decision_type="Approval",
                        decision="Approved",
                        actor="finance-new",
                        authority_check="Authorized",
                        created_at=now,
                    ),
                    Exc(
                        id="e2",
                        case_id="c2",
                        exception_type="UNMATCHED_SALE",
                        exception_family="Reconciliation",
                        source_system="POS",
                        detection_origin="Test",
                        detection_rule_id="TEST-UNMATCHED-SALE",
                        exception_amount=Decimal("10"),
                        estimated_exposure=Decimal("10"),
                        severity="Medium",
                        confidence="High",
                        close_impact="Yes",
                    ),
                    Recommendation(
                        id="recommendation-shadow-c2",
                        case_id="c2",
                        investigation_id="investigation-shadow-c2",
                        disposition_type="Timing",
                        action_class="test",
                        expected_workflow="review",
                        financial_impact=Decimal("0"),
                        confidence="High",
                    ),
                    AuditEvent(
                        id="run-c2",
                        event_type="AGENT_RUN",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id="c2",
                        case_id="c2",
                        action_description="Cross-store run",
                        after_state={"result": None},
                        created_at=now,
                    ),
                    HumanDecision(
                        id="decision-c2",
                        case_id="c2",
                        recommendation_id="recommendation-shadow-c2",
                        decision_type="Approval",
                        decision="Rejected",
                        actor="finance-other-store",
                        authority_check="Authorized",
                        created_at=now,
                    ),
                ]
            )
            await db.commit()

            report = await shadow(
                db,
                {
                    "role": "finance",
                    "store_scoped": True,
                    "stores": ["S1"],
                },
            )

            assert report["total"] == {
                "cases": 1,
                "agree": 1,
                "missed": 0,
                "overconfident": 0,
                "agent_failed": 0,
            }
            assert report["by_exception_type"]["UNMATCHED_SALE"]["cases"] == 1

    run(go())


def test_agent_supported_ignores_malformed_result_shapes():
    from apps.agents.routes import agent_supported

    assert not agent_supported(["unexpected"])
    assert not agent_supported({"hypotheses": [None, "unexpected"]})


def test_eligible_endpoint_returns_bounded_highest_exposure_cases(monkeypatch):
    async def go():
        from apps.agents import routes

        Session, _case, _exc, _ids = await seed()
        now = datetime.now(UTC)
        monkeypatch.setattr(routes, "MAX_ELIGIBLE_CASES", 1)
        async with Session() as db:
            first = await db.get(Case, "c1")
            first.status = "In Review"
            first.evidence_completeness = 100
            first.total_exception_amount = Decimal("40")
            first.total_exposure = Decimal("100")
            first.currency = "USD"
            db.add(
                Case(
                    id="c2",
                    case_number="CASE-2",
                    case_type="Timing",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="In Review",
                    evidence_completeness=100,
                    total_exception_amount=Decimal("30"),
                    total_exposure=Decimal("200"),
                    currency="USD",
                )
            )
            for case_id in ("c1", "c2"):
                db.add(
                    Recommendation(
                        id=f"recommendation-{case_id}",
                        case_id=case_id,
                        investigation_id=f"investigation-{case_id}",
                        disposition_type="Timing",
                        action_class="test",
                        expected_workflow="review",
                        financial_impact=Decimal("0"),
                        confidence="High",
                    )
                )
                db.add(
                    AuditEvent(
                        id=f"run-{case_id}",
                        event_type="AGENT_RUN",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id=case_id,
                        case_id=case_id,
                        action_description="Agent supported a grounded timing finding",
                        after_state={
                            "result": {
                                "hypotheses": [
                                    {
                                        "cause": "Balanced settlement timing",
                                        "verdict": "supported",
                                        "cited_ids": ["source", "case-evidence"],
                                    }
                                ]
                            }
                        },
                        created_at=now,
                    )
                )
            await db.commit()

            result = await routes.eligible_cases(db, {"role": "finance"})

            assert result["count"] == 2
            assert result["truncated"] is True
            assert [case["case_id"] for case in result["cases"]] == ["c2"]
            assert result["cases"][0]["case_type"] == "Timing"
            assert result["cases"][0]["disposition"] == "Timing"
            assert result["cases"][0]["confidence"] == "High"
            assert result["cases"][0]["amount"] == "30.00"
            assert result["cases"][0]["exposure"] == "200.00"
            assert result["cases"][0]["finding"] == "Balanced settlement timing"
            assert result["cases"][0]["evidence_ids"] == ["source", "case-evidence"]

    run(go())


def test_eligibility_requires_all_permit_conditions_and_grounded_finding():
    from decimal import Decimal as D

    from apps.agents.routes import eligible

    sup = {"hypotheses": [{"verdict": "supported", "cited_ids": ["x"]}]}
    case = NS(
        status="In Review",
        evidence_completeness=100,
        total_exception_amount=D("100"),
        currency="USD",
    )
    rec = NS(status="Proposed", disposition_type="Timing", financial_impact=D("0"))
    assert eligible(case, rec, sup)
    assert not eligible(case, rec, {"hypotheses": [{"verdict": "supported", "cited_ids": []}]})
    assert not eligible(NS(**{**case.__dict__, "evidence_completeness": 80}), rec, sup)
    assert not eligible(NS(**{**case.__dict__, "total_exception_amount": D("251")}), rec, sup)
    assert not eligible(NS(**{**case.__dict__, "currency": "EUR"}), rec, sup)
    assert not eligible(NS(**{**case.__dict__, "currency": None}), rec, sup)
    assert not eligible(case, NS(**{**rec.__dict__, "disposition_type": "Correction"}), sup)
    assert not eligible(case, NS(**{**rec.__dict__, "financial_impact": D("5")}), sup)


def test_settings_update_persists_and_is_audited_and_gates_tools():
    async def go():
        from apps.agents import agent_settings
        from models import AuditEvent
        from sqlalchemy import select

        Session, case, exc, ids = await seed()
        async with Session() as db:
            cfg = await agent_settings.update(
                db, {"model": "claude-opus-5-5", "tools": ["get_store_day_totals"]}, "root@x"
            )
            assert cfg["model"] == "claude-opus-5-5" and cfg["tools"] == ["get_store_day_totals"]
            ev = (
                (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.event_type == "AGENT_SETTING_CHANGED")
                    )
                )
                .scalars()
                .all()
            )
            assert {e.after_state["setting"] for e in ev} == {"model", "tools"} and all(
                e.actor == "root@x" for e in ev
            )
            assert await agent_settings.update(
                db, {"model": "claude-opus-5-5"}, "root@x"
            )  # no-op adds no event
            assert (
                len(
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.event_type == "AGENT_SETTING_CHANGED"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                == 2
            )
            tools = EvidenceTools(db, case, set(cfg["tools"]))
            assert "disabled" in (await tools.call("list_transactions", {}))["error"]

    run(go())


def test_demo_item_catalog_snapshot_is_scoped_to_the_demo_case():
    async def go():
        from apps.controls.foundation.models import FoundationReference
        from apps.transactions.models import TransactionLine

        Session, _, _, ids = await seed()
        async with Session() as db:
            case = await db.get(Case, "c1")
            case.case_type = "Scenario demonstration"
            db.add(
                TransactionLine(
                    id="demo-line",
                    transaction_id=ids["in"][0],
                    line_no=1,
                    item_code="DEMO-MISSING",
                    quantity=1,
                    unit_price=Decimal("10"),
                    gross_amount=Decimal("10"),
                )
            )
            db.add(
                FoundationReference(
                    id="demo-ref",
                    category="Item",
                    code="DEMO-KNOWN",
                    name="Demo item",
                    active=True,
                    attributes={},
                )
            )
            db.add(
                AuditEvent(
                    id="demo-catalog",
                    event_type="DEMO_ITEM_CATALOG_SNAPSHOT",
                    actor="demo.seed",
                    object_type="Case",
                    object_id=case.id,
                    case_id=case.id,
                    action_description="Synthetic catalog",
                    after_state={"synthetic": True, "applied_generation": 7},
                )
            )
            await db.commit()
            tools = EvidenceTools(db, case)
            tools.seen_transaction_ids.add(ids["in"][0])
            catalog = await tools.lookup_item_catalog()
            assert catalog["catalog_status"] == "applied_snapshot"
            assert catalog["catalog_source"] == "Synthetic demo catalog"
            assert catalog["catalog_snapshot_id"] == "demo-catalog"
            assert catalog["items"][0]["status"] == "not_found_in_applied_snapshot"
            case.case_type = "Reconciliation"
            ordinary = await tools.lookup_item_catalog()
            assert ordinary["catalog_status"] == "references_present_snapshot_unverified"
            assert ordinary["catalog_snapshot_id"] is None

    run(go())


def test_sdk_tool_failure_does_not_poison_the_investigation_transaction(claude_sdk_stub):
    async def go():
        from sqlalchemy import text

        Session, case, _, _ = await seed()
        async with Session() as db:
            tools = EvidenceTools(db, case)
            real_call = tools.call

            async def failing_call(name, args):
                if name == "lookup_ontology":
                    await db.execute(text("SELECT * FROM nonexistent_demo_table"))
                return await real_call(name, args)

            tools.call = failing_call
            trace = {"tool_calls": []}
            sdk_tools = investigator.build_sdk_tools(tools, investigator.TOOL_SPECS, trace, {})
            by_name = {tool.name: tool for tool in sdk_tools}
            failed = await by_name["lookup_ontology"].handler({})
            assert "Evidence lookup failed" in failed["content"][0]["text"]
            listed = await by_name["list_transactions"].handler({})
            assert "transaction_id" in listed["content"][0]["text"]
            await db.commit()
            assert trace["tool_calls"][0]["error"] == "OperationalError"
            assert trace["tool_calls"][0]["status"] == "failed"
            assert trace["tool_calls"][1]["status"] == "completed"
            assert trace["tool_calls"][1]["records_returned"] == 1

    run(go())


def test_sdk_tools_are_scoped_and_citations_validated(claude_sdk_stub):
    async def go():
        Session, case, exc, ids = await seed()
        async with Session() as db:
            tools = EvidenceTools(db, case)
            trace, captured = {"tool_calls": []}, {}
            sdk_tools = investigator.build_sdk_tools(
                tools, investigator.TOOL_SPECS, trace, captured
            )
            by_name = {t.name: t for t in sdk_tools}
            assert set(by_name) == {
                "list_transactions",
                "list_related_cases",
                "get_source_record",
                "list_transaction_details",
                "list_register_events",
                "list_control_manifests",
                "list_shopify_day_totals",
                "list_shopify_order_revisions",
                "list_related_shopify_decisions",
                "list_connector_logs",
                "list_bank_settlement_records",
                "list_configured_rule_definitions",
                "list_configured_transaction_rule_context",
                "lookup_item_catalog",
                "lookup_tax_code_references",
                "lookup_tender_references",
                "lookup_register_cashier_references",
                "lookup_store_references",
                "get_store_day_totals",
                "list_audited_totals_exports",
                "lookup_ontology",
                "submit_findings",
            }
            listed = await by_name["list_transactions"].handler({})
            assert (
                ids["in"][0] in listed["content"][0]["text"]
                and ids["out"][0] not in listed["content"][0]["text"]
            )
            assert trace["tool_calls"][0]["tool"] == "list_transactions"
            await by_name["submit_findings"].handler(
                {
                    "summary": "s",
                    "hypotheses": [
                        {
                            "cause": "A",
                            "verdict": "supported",
                            "cited_ids": [ids["in"][0], "fabricated-id"],
                            "reasoning": "r",
                        }
                    ],
                }
            )
            h = captured["result"]["hypotheses"][0]
            assert h["cited_ids"] == [ids["in"][0]] and captured["result"][
                "rejected_citations"
            ] == ["fabricated-id"]

    run(go())


def test_sdk_defers_findings_until_an_evidence_lookup_completes(claude_sdk_stub):
    async def go():
        Session, case, _, ids = await seed()
        async with Session() as db:
            tools = EvidenceTools(db, case)
            trace, captured = {"tool_calls": []}, {}
            by_name = {
                tool.name: tool
                for tool in investigator.build_sdk_tools(
                    tools, investigator.TOOL_SPECS, trace, captured
                )
            }
            submission = {
                "summary": "Reviewed transaction",
                "hypotheses": [
                    {
                        "cause": "Capture not submitted",
                        "verdict": "supported",
                        "cited_ids": [ids["in"][0]],
                        "reasoning": "The source transaction supports this finding.",
                    }
                ],
            }

            deferred = await by_name["submit_findings"].handler(submission)
            assert '"status": "deferred"' in deferred["content"][0]["text"]
            assert "result" not in captured

            await by_name["list_transactions"].handler({})
            recorded = await by_name["submit_findings"].handler(submission)

            assert '"status": "recorded"' in recorded["content"][0]["text"]
            assert captured["result"]["hypotheses"][0]["verdict"] == "supported"
            assert captured["result"]["hypotheses"][0]["cited_ids"] == [ids["in"][0]]
            assert trace["conclusion_attempts"] == [
                {
                    "status": "deferred",
                    "reason": "Findings were submitted before any evidence lookup completed.",
                }
            ]

    run(go())


def test_sdk_submission_waits_for_an_evidence_call_already_in_flight(claude_sdk_stub):
    async def go():
        Session, case, _, ids = await seed()
        async with Session() as db:
            tools = EvidenceTools(db, case)
            real_call = tools.call
            lookup_started = asyncio.Event()
            release_lookup = asyncio.Event()

            async def delayed_call(name, args):
                if name == "list_transactions":
                    lookup_started.set()
                    await release_lookup.wait()
                return await real_call(name, args)

            tools.call = delayed_call
            trace, captured = {"tool_calls": []}, {}
            by_name = {
                tool.name: tool
                for tool in investigator.build_sdk_tools(
                    tools, investigator.TOOL_SPECS, trace, captured
                )
            }
            submission = {
                "summary": "Reviewed transaction",
                "hypotheses": [
                    {
                        "cause": "Capture not submitted",
                        "verdict": "supported",
                        "cited_ids": [ids["in"][0]],
                        "reasoning": "The source transaction supports this finding.",
                    }
                ],
            }

            lookup_task = asyncio.create_task(by_name["list_transactions"].handler({}))
            await lookup_started.wait()
            submit_task = asyncio.create_task(by_name["submit_findings"].handler(submission))
            await asyncio.sleep(0)
            assert not submit_task.done()

            release_lookup.set()
            await asyncio.gather(lookup_task, submit_task)

            assert captured["result"]["hypotheses"][0]["verdict"] == "supported"
            assert captured["result"]["hypotheses"][0]["cited_ids"] == [ids["in"][0]]

    run(go())


def test_run_via_sdk_returns_validated_findings_and_usage(monkeypatch, claude_sdk_stub):
    from claude_agent_sdk import ResultMessage

    async def go():
        Session, case, exc, ids = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        seen = {}
        real_build = investigator.build_sdk_tools

        def spy(tools, specs, trace, captured, trusted_seen_ids=None):
            seen.update(tools=tools, captured=captured)
            return real_build(tools, specs, trace, captured, trusted_seen_ids)

        monkeypatch.setattr(investigator, "build_sdk_tools", spy)

        async def fake_query(prompt, options):
            assert (
                options.tools == []
                and options.setting_sources == []
                and options.max_budget_usd == agent_settings.current("investigator_max_cost_usd")
            )
            assert "mcp__nimbus__submit_findings" in options.allowed_tools
            seen["tools"].seen_ids.add(ids["in"][0])
            seen["captured"]["result"] = investigator.validate(
                {
                    "summary": "ok",
                    "hypotheses": [
                        {
                            "cause": "A",
                            "verdict": "supported",
                            "cited_ids": [ids["in"][0]],
                            "reasoning": "r",
                        }
                    ],
                },
                seen["tools"].seen_ids,
            )
            yield ResultMessage(
                subtype="success",
                duration_ms=1,
                duration_api_ms=1,
                is_error=False,
                num_turns=2,
                session_id="s",
                total_cost_usd=0.02,
                usage={"input_tokens": 11, "output_tokens": 7},
            )

        async with Session() as db:
            out = await investigator.run_via_sdk(
                db, case, [exc], "Unmatched sale", ["A"], query_fn=fake_query
            )
        assert out["result"]["summary"] == "ok" and out["trace"]["via"] == "claude-agent-sdk"
        assert (
            out["trace"]["input_tokens"] == 11
            and out["trace"]["output_tokens"] == 7
            and out["trace"]["cost_usd"] == 0.02
        )

    run(go())


def test_run_via_sdk_failure_returns_trace_without_result(monkeypatch, claude_sdk_stub):
    async def go():
        Session, case, exc, ids = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")

        async def boom(prompt, options):
            raise RuntimeError("cli failed")
            yield

        async with Session() as db:
            out = await investigator.run_via_sdk(db, case, [exc], "x", ["A"], query_fn=boom)
        assert out["result"] is None and out["trace"]["error"] == "RuntimeError"
        assert out["trace"]["failure_code"] == "runtime_error"
        assert "stopped before findings" in out["trace"]["failure_summary"]

    run(go())


def test_run_records_elapsed_time_for_a_failed_sdk_attempt_with_completed_evidence(monkeypatch):
    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        async def sdk_result(*_args, **_kwargs):
            return {
                "result": None,
                "trace": {
                    "via": "claude-agent-sdk",
                    "failure_code": "timeout",
                    "tool_calls": [{"tool": "get_store_day_totals", "status": "completed"}],
                },
            }

        monkeypatch.setattr(investigator, "run_via_sdk", sdk_result)
        async with Session() as db:
            outcome = await investigator.run(db, case, [exc], "x", [])

        assert outcome["result"] is None
        assert outcome["trace"]["failure_code"] == "timeout"
        assert isinstance(outcome["trace"]["latency_ms"], int)
        assert outcome["trace"]["latency_ms"] >= 0
        assert isinstance(outcome["trace"]["provider_attempts"][0]["trace"]["latency_ms"], int)

    run(go())


@pytest.mark.parametrize(
    ("status", "retry_reason"),
    [(429, "provider_rate_limit"), (503, "provider_unavailable"), (None, "timeout")],
)
def test_sdk_retries_one_transient_failure_before_evidence_without_extending_timeout(
    monkeypatch, claude_sdk_stub, status, retry_reason
):
    from claude_agent_sdk import ResultMessage

    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        sleep_calls = []

        async def no_wait(delay):
            sleep_calls.append(delay)

        monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)
        seen = {}
        real_build = investigator.build_sdk_tools

        def capture(tools, specs, trace, captured, trusted_seen_ids=None):
            seen.update(trace=trace, captured=captured)
            return real_build(tools, specs, trace, captured, trusted_seen_ids)

        monkeypatch.setattr(investigator, "build_sdk_tools", capture)
        attempts = 0

        async def flaky_query(prompt, options):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                error = TimeoutError("transient provider error") if status is None else RuntimeError(
                    "transient provider error"
                )
                if status is not None:
                    error.api_error_status = status
                raise error
            seen["captured"]["result"] = {
                "summary": "Recovered after retry",
                "hypotheses": [],
            }
            yield ResultMessage(
                subtype="success",
                duration_ms=1,
                duration_api_ms=1,
                is_error=False,
                num_turns=1,
                session_id="retry-session",
                total_cost_usd=0,
                usage={"input_tokens": 1, "output_tokens": 1},
            )

        async with Session() as db:
            out = await investigator.run_via_sdk(
                db, case, [exc], "x", [], query_fn=flaky_query
            )

        assert attempts == 2
        assert sleep_calls == [1.0]
        assert out["result"]["summary"] == "Recovered after retry"
        assert out["trace"]["provider_retries"] == [
            {"turn": 1, "retry": 1, "reason": retry_reason, "wait_seconds": 1.0}
        ]

    run(go())


@pytest.mark.parametrize(
    ("status", "retry_reason"),
    [(429, "provider_rate_limit"), (503, "provider_unavailable")],
)
def test_sdk_retries_streamed_transient_api_error_before_evidence(
    monkeypatch, claude_sdk_stub, status, retry_reason
):
    from claude_agent_sdk import ResultMessage

    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        waits = []

        async def no_wait(delay):
            waits.append(delay)

        monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)
        attempts = 0

        async def rate_limited_then_success(prompt, options):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                yield ResultMessage(
                    subtype="error_api",
                    duration_ms=1,
                    duration_api_ms=1,
                    is_error=True,
                    num_turns=1,
                    session_id="limited-session",
                    total_cost_usd=0,
                    usage={"input_tokens": 0, "output_tokens": 0},
                    terminal_reason="api_error",
                    api_error_status=status,
                )
                return
            yield ResultMessage(
                subtype="success",
                duration_ms=1,
                duration_api_ms=1,
                is_error=False,
                num_turns=1,
                session_id="recovered-session",
                total_cost_usd=0,
                usage={"input_tokens": 1, "output_tokens": 1},
            )

        async with Session() as db:
            out = await investigator.run_via_sdk(
                db, case, [exc], "x", [], query_fn=rate_limited_then_success
            )

        assert attempts == 2
        assert waits == [1.0]
        assert "failure_code" not in out["trace"]
        assert out["trace"]["provider_retries"] == [
            {"turn": 1, "retry": 1, "reason": retry_reason, "wait_seconds": 1.0}
        ]

    run(go())


def test_sdk_stops_after_one_streamed_rate_limit_retry(monkeypatch, claude_sdk_stub):
    from claude_agent_sdk import ResultMessage

    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        waits = []

        async def no_wait(delay):
            waits.append(delay)

        monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)
        attempts = 0

        async def always_limited(prompt, options):
            nonlocal attempts
            attempts += 1
            yield ResultMessage(
                subtype="error_api",
                duration_ms=1,
                duration_api_ms=1,
                is_error=True,
                num_turns=1,
                session_id=f"limited-{attempts}",
                total_cost_usd=0,
                usage={"input_tokens": 0, "output_tokens": 0},
                terminal_reason="api_error",
                api_error_status=429,
            )

        async with Session() as db:
            out = await investigator.run_via_sdk(
                db, case, [exc], "x", [], query_fn=always_limited
            )

        assert attempts == 2
        assert waits == [1.0]
        assert out["result"] is None
        assert out["trace"]["failure_code"] == "provider_rate_limit"
        assert out["trace"]["provider_retries"] == [
            {"turn": 1, "retry": 1, "reason": "provider_rate_limit", "wait_seconds": 1.0}
        ]

    run(go())


@pytest.mark.parametrize("status", [429, 503])
def test_sdk_does_not_retry_after_completed_evidence_lookup(monkeypatch, claude_sdk_stub, status):
    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        seen = {}
        real_build = investigator.build_sdk_tools

        def capture(tools, specs, trace, captured, trusted_seen_ids=None):
            seen["trace"] = trace
            return real_build(tools, specs, trace, captured, trusted_seen_ids)

        monkeypatch.setattr(investigator, "build_sdk_tools", capture)
        attempts = 0

        async def fails_after_lookup(prompt, options):
            nonlocal attempts
            attempts += 1
            seen["trace"]["tool_calls"].append(
                {"tool": "list_transactions", "status": "completed"}
            )
            error = RuntimeError("provider failure after evidence")
            error.api_error_status = status
            raise error
            yield

        async with Session() as db:
            out = await investigator.run_via_sdk(
                db, case, [exc], "x", [], query_fn=fails_after_lookup
            )

        assert attempts == 1
        assert out["result"] is None
        assert out["trace"].get("provider_retries", []) == []
        assert out["trace"]["tool_calls"] == [
            {"tool": "list_transactions", "status": "completed"}
        ]

    run(go())


def test_sdk_stops_after_one_rate_limit_retry(monkeypatch, claude_sdk_stub):
    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
        waits = []

        async def no_wait(delay):
            waits.append(delay)

        monkeypatch.setattr(investigator.asyncio, "sleep", no_wait)
        attempts = 0

        async def always_limited(prompt, options):
            nonlocal attempts
            attempts += 1
            error = RuntimeError("rate limited")
            error.api_error_status = 429
            raise error
            yield

        try:
            async with Session() as db:
                out = await investigator.run_via_sdk(
                    db, case, [exc], "x", [], query_fn=always_limited
                )

            assert attempts == 2
            assert waits == [1.0]
            assert out["result"] is None
            assert out["trace"]["failure_code"] == "provider_rate_limit"
            assert out["trace"]["provider_retries"] == [
                {"turn": 1, "retry": 1, "reason": "provider_rate_limit", "wait_seconds": 1.0}
            ]
        finally:
            await Session.kw["bind"].dispose()

    run(go())


def test_run_via_sdk_records_terminal_turn_limit_diagnostics(monkeypatch, claude_sdk_stub):
    from claude_agent_sdk import ResultMessage

    async def go():
        Session, case, exc, _ = await seed()
        monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")

        async def exhausted(prompt, options):
            yield ResultMessage(
                subtype="error_max_turns",
                duration_ms=1,
                duration_api_ms=1,
                is_error=True,
                num_turns=8,
                session_id="s",
                total_cost_usd=0.03,
                usage={"input_tokens": 15, "output_tokens": 9},
            )

        async with Session() as db:
            out = await investigator.run_via_sdk(db, case, [exc], "x", ["A"], query_fn=exhausted)

        assert out["result"] is None
        assert out["trace"]["failure_code"] == "turn_limit"
        assert out["trace"]["sdk_subtype"] == "error_max_turns"
        assert out["trace"]["turns"] == 8
        assert out["trace"]["input_tokens"] == 15
        assert out["trace"]["output_tokens"] == 9
        assert out["trace"]["cost_usd"] == 0.03
        assert "turn limit" in out["trace"]["failure_summary"]

    run(go())


def test_provider_failure_diagnostics_are_actionable_without_raw_exception_text():
    error = RuntimeError("authorization failed; token=must-not-be-logged")
    error.api_error_status = 429
    error.subtype = "success"
    error.terminal_reason = "api_error"

    details = investigator.safe_failure_diagnostics(error)

    assert details == {
        "error": "RuntimeError",
        "failure_code": "provider_rate_limit",
        "failure_summary": "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.",
        "api_error_status": 429,
        "sdk_subtype": "success",
        "terminal_reason": "api_error",
    }
    assert "must-not-be-logged" not in str(details)


def test_provider_connection_failure_is_retryable_and_keeps_private_detail_out_of_trace():
    error = ConnectionError("endpoint=private.example token=secret")

    assert investigator._provider_retry_reason(error) == "provider_unavailable"
    assert investigator.safe_failure_diagnostics(error) == {
        "error": "ConnectionError",
        "failure_code": "provider_unavailable",
        "failure_summary": "Agent provider connection failed before findings were returned. Retry after checking agent service health.",
    }


def test_provider_sdk_timeout_is_classified_as_transient_timeout():
    class APITimeoutError(Exception):
        pass

    error = APITimeoutError("private timeout details")

    assert investigator._provider_retry_reason(error) == "timeout"
    assert investigator.safe_failure_diagnostics(error)["failure_code"] == "timeout"
