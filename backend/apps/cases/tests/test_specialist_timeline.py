"""Case timeline returns useful specialist summaries without exposing tool traces."""

import asyncio

from apps.audit.models import AuditEvent
from apps.cases.evidence import (
    case_action_detail,
    case_timeline,
    specialist_activity,
    timeline_agent_run_ids,
)
from fastapi import Response
from models import Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_case_timeline_correlates_legacy_agent_events_to_their_run():
    events = [
        AuditEvent(id="plan-old", seq=1, event_type="SPECIALIST_ROUTING_PLAN"),
        AuditEvent(id="specialist-old", seq=2, event_type="SPECIALIST_AGENT_RUN"),
        AuditEvent(id="lead-old", seq=3, event_type="AGENT_RUN", after_state={}),
        AuditEvent(id="fallback-old", seq=4, event_type="AGENT_EVIDENCE_FALLBACK"),
        AuditEvent(id="completion-old", seq=5, event_type="INVESTIGATION_COMPLETED"),
        AuditEvent(
            id="lead-new",
            seq=6,
            event_type="AGENT_RUN",
            after_state={"agent_run_id": "explicit-run-id"},
        ),
    ]

    assert timeline_agent_run_ids(events) == {
        "plan-old": "lead-old",
        "specialist-old": "lead-old",
        "lead-old": "lead-old",
        "fallback-old": "lead-old",
        "completion-old": None,
        "lead-new": "explicit-run-id",
    }


def test_case_timeline_explains_duplicate_exclusion_without_payment_references():
    event = AuditEvent(
        id="duplicate-event",
        event_type="DUPLICATE_SALE_EXCLUDED",
        actor="store-day-agent",
        object_type="CanonicalTransaction",
        object_id="copy-transaction",
        case_id="case-1",
        action_description="Exact copy of transaction original-transaction excluded from totals; case closed",
        after_state={
            "original_transaction_id": "original-transaction",
            "copy_payment_reference": "sensitive-copy-reference",
            "original_payment_reference": "sensitive-original-reference",
            "matched_fields": [
                "transaction type",
                "currency and amount",
                "tender type and cashier",
                "item lines",
                "tender lines",
            ],
        },
    )

    assert case_action_detail(event) == {
        "kind": "duplicate_exclusion",
        "excluded_transaction_id": "copy-transaction",
        "retained_transaction_id": "original-transaction",
        "match_basis": [
            "transaction type",
            "currency and amount",
            "tender type and cashier",
            "item lines",
            "tender lines",
        ],
    }


def test_case_timeline_exposes_assignment_changes_but_not_other_case_fields():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case-assignment",
                        case_number="CASE-ASSIGNMENT",
                        case_type="Tax mismatch",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                db.add_all(
                    [
                        AuditEvent(
                            id="assignment-event",
                            seq=2,
                            event_type="CASE_UPDATED",
                            actor="manager@example.test",
                            object_type="Case",
                            object_id="case-assignment",
                            case_id="case-assignment",
                            action_description="Assign case CASE-ASSIGNMENT",
                            before_state={"assigned_to": "alice@example.test", "priority": "High"},
                            after_state={"assigned_to": "marcus@example.test", "priority": "High"},
                        ),
                        AuditEvent(
                            id="priority-event",
                            seq=1,
                            event_type="CASE_UPDATED",
                            actor="manager@example.test",
                            object_type="Case",
                            object_id="case-assignment",
                            case_id="case-assignment",
                            action_description="Priority case CASE-ASSIGNMENT",
                            before_state={"priority": "Normal"},
                            after_state={"priority": "High"},
                        ),
                    ]
                )
                await db.commit()

                rows = await case_timeline(
                    "case-assignment", db, {"role": "finance", "store_scoped": False}
                )

                assert rows[0]["action_detail"] == {
                    "kind": "assignment_change",
                    "previous_owner": "alice@example.test",
                    "new_owner": "marcus@example.test",
                }
                assert rows[1]["action_detail"] is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_timeline_returns_duplicate_resolution_links_and_match_basis():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case-duplicate",
                        case_number="CASE-DUPLICATE",
                        case_type="Duplicate Sales",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Closed",
                    )
                )
                db.add(
                    AuditEvent(
                        id="duplicate-event",
                        event_type="DUPLICATE_SALE_EXCLUDED",
                        actor="store-day-agent",
                        object_type="CanonicalTransaction",
                        object_id="copy-transaction",
                        case_id="case-duplicate",
                        action_description="Exact copy of original-transaction excluded from totals; case closed",
                        after_state={
                            "original_transaction_id": "original-transaction",
                            "matched_fields": [
                                "transaction type",
                                "currency and amount",
                                "tender type and cashier",
                                "item lines",
                                "tender lines",
                            ],
                        },
                    )
                )
                await db.commit()

                rows = await case_timeline(
                    "case-duplicate", db, {"role": "finance", "store_scoped": False}
                )

                assert rows[0]["action_detail"] == {
                    "kind": "duplicate_exclusion",
                    "excluded_transaction_id": "copy-transaction",
                    "retained_transaction_id": "original-transaction",
                    "match_basis": [
                        "transaction type",
                        "currency and amount",
                        "tender type and cashier",
                        "item lines",
                        "tender lines",
                    ],
                }
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_timeline_summarizes_specialist_plan_and_result_without_trace():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case-1",
                        case_number="CASE-1",
                        case_type="Reconciliation",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    )
                )
                db.add_all(
                    [
                        AuditEvent(
                            id="plan",
                            event_type="SPECIALIST_ROUTING_PLAN",
                            actor="specialist-orchestrator",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description="Specialists selected",
                            after_state={
                                "selected": [
                                    {
                                        "specialist": "duplicate_identity",
                                        "exception_types": ["DUPLICATE_SALES"],
                                        "status": "Completed",
                                    }
                                ],
                                "deferred_exception_types": ["BANK_VARIANCE"],
                                "deferred_specialist_reviews": [
                                    {
                                        "specialist": "shopify_commerce",
                                        "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
                                    }
                                ],
                                "budgeted_cost_usd": 0.2,
                            },
                        ),
                        AuditEvent(
                            id="run",
                            event_type="SPECIALIST_AGENT_RUN",
                            actor="specialist:duplicate_identity",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description="Duplicate identity completed a scoped investigation",
                            after_state={
                                "specialist": "duplicate_identity",
                                "exception_types": ["DUPLICATE_SALES"],
                                "trace": {
                                    "tool_calls": [
                                        {
                                            "tool": "list_transactions",
                                            "args": {"private": "hidden"},
                                            "status": "completed",
                                            "records_returned": 2,
                                            "truncated": True,
                                        },
                                        {
                                            "tool": "get_source_record",
                                            "args": {"private": "hidden"},
                                            "status": "failed",
                                        },
                                    ]
                                },
                                "result": {
                                    "summary": "The POS entries have matching fingerprints.",
                                    "hypotheses": [
                                        {
                                            "cause": "POS retransmission",
                                            "verdict": "supported",
                                            "reasoning": "Both records share the full identity fingerprint.",
                                            "cited_ids": ["tx-1", "tx-2"],
                                        }
                                    ],
                                    "contradictions": [],
                                    "missing_evidence": ["Processor settlement"],
                                },
                            },
                        ),
                        AuditEvent(
                            id="general",
                            event_type="AGENT_RUN",
                            actor="investigation-agent",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description="General investigation completed",
                            after_state={
                                "agent_run_id": "general",
                                "trace": {
                                    "tool_calls": [
                                        {
                                            "tool": "get_source_record",
                                            "args": {"private": "hidden"},
                                            "status": "completed",
                                            "records_returned": 1,
                                        }
                                    ]
                                },
                                "result": {
                                    "summary": "General result",
                                    "hypotheses": [
                                        {
                                            "cause": "POS source code differs from normalized Product code",
                                            "verdict": "inconclusive",
                                            "reasoning": "Confirm the source mapping before acting.",
                                            "cited_ids": ["source-1", "line-1"],
                                            "source_product_code": "SKU-NEW",
                                            "normalized_product_code": "D335774F58F-SKU-NEW",
                                            "private_payload": "must not be exposed",
                                        }
                                    ],
                                },
                            },
                        ),
                        AuditEvent(
                            id="completed",
                            event_type="INVESTIGATION_COMPLETED",
                            actor="investigation-agent",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description="Investigation completed",
                            after_state={
                                "investigation_id": "INV-12345678",
                                "agent_run_id": "general",
                            },
                        ),
                        AuditEvent(
                            id="no-result",
                            event_type="SPECIALIST_AGENT_RUN",
                            actor="specialist:shopify_commerce",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description="Shopify review returned no grounded result",
                            after_state={
                                "specialist": "shopify_commerce",
                                "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
                                "status": "Agent returned no grounded result",
                                "trace": {
                                    "tool_calls": [
                                        {
                                            "tool": "list_shopify_order_revisions",
                                            "status": "completed",
                                            "records_returned": 0,
                                        }
                                    ]
                                },
                                "result": None,
                            },
                        ),
                    ]
                )
                await db.commit()

                rows = await case_timeline("case-1", db, {"role": "finance", "store_scoped": False})

                plan = next(row for row in rows if row["id"] == "plan")
                assert plan["specialist_activity"] == {
                    "kind": "routing_plan",
                    "selected": [
                        {
                            "specialist": "duplicate_identity",
                            "exception_types": ["DUPLICATE_SALES"],
                            "status": "Completed",
                        }
                    ],
                    "deferred_exception_types": ["BANK_VARIANCE"],
                    "deferred_specialist_reviews": [
                        {
                            "specialist": "shopify_commerce",
                            "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
                        }
                    ],
                }
                specialist_run = next(row for row in rows if row["id"] == "run")
                assert specialist_run["specialist_activity"] == {
                    "kind": "specialist_run",
                    "specialist": "duplicate_identity",
                    "exception_types": ["DUPLICATE_SALES"],
                    "status": "Completed",
                    "summary": "The POS entries have matching fingerprints.",
                    "hypotheses": [
                        {
                            "cause": "POS retransmission",
                            "verdict": "supported",
                            "reasoning": "Both records share the full identity fingerprint.",
                            "cited_ids": ["tx-1", "tx-2"],
                        }
                    ],
                    "contradictions": [],
                    "missing_evidence": ["Processor settlement"],
                    "steps": ["list_transactions", "get_source_record"],
                    "step_statuses": [
                        {
                            "tool": "list_transactions",
                            "status": "completed",
                            "input_summary": "Case store and business date; filter values omitted",
                            "records_returned": 2,
                            "truncated": True,
                        },
                        {
                            "tool": "get_source_record",
                            "status": "failed",
                            "input_summary": "Case store and business date; filter values omitted",
                            "records_returned": None,
                        },
                    ],
                    "failed_steps": ["get_source_record"],
                }
                assert "trace" not in specialist_run["specialist_activity"]
                general = next(row for row in rows if row["id"] == "general")["specialist_activity"]
                assert general["kind"] == "agent_run"
                assert general["summary"] == "General result"
                general_timeline = next(row for row in rows if row["id"] == "general")
                assert general_timeline["agent_run_id"] == "general"
                assert general["hypotheses"] == [
                    {
                        "cause": "POS source code differs from normalized Product code",
                        "verdict": "inconclusive",
                        "reasoning": "Confirm the source mapping before acting.",
                        "cited_ids": ["source-1", "line-1"],
                        "source_product_code": "SKU-NEW",
                        "normalized_product_code": "D335774F58F-SKU-NEW",
                    }
                ]
                completed = next(row for row in rows if row["id"] == "completed")
                assert completed["investigation_id"] == "INV-12345678"
                assert completed["agent_run_id"] == "general"
                assert general["steps"] == ["get_source_record"]
                assert general["step_statuses"] == [
                    {
                        "tool": "get_source_record",
                        "status": "completed",
                        "input_summary": "Case store and business date; filter values omitted",
                        "records_returned": 1,
                    }
                ]
                assert "trace" not in general
                no_result = next(row for row in rows if row["id"] == "no-result")
                assert no_result["specialist_activity"] == {
                    "kind": "specialist_run",
                    "specialist": "shopify_commerce",
                    "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
                    "status": "Agent returned no grounded result",
                    "summary": "",
                    "hypotheses": [],
                    "contradictions": [],
                    "missing_evidence": [],
                    "steps": ["list_shopify_order_revisions"],
                    "step_statuses": [
                        {
                            "tool": "list_shopify_order_revisions",
                            "status": "completed",
                            "records_returned": 0,
                        }
                    ],
                    "failed_steps": [],
                }
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_timeline_exposes_safe_agent_failure_reason_without_raw_trace():
    event = AuditEvent(
        id="failed-agent-run",
        event_type="AGENT_RUN",
        actor="investigation-agent",
        object_type="Case",
        object_id="case-1",
        case_id="case-1",
        action_description="Investigation agent run failed",
        after_state={
            "trace": {
                "error": "ResultError",
                "failure_code": "provider_rate_limit",
                "failure_summary": "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.",
                "api_error_status": 429,
                "tool_calls": [],
            },
            "result": None,
        },
    )

    activity = specialist_activity(event)

    assert activity["failure_summary"] == (
        "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later."
    )
    assert "trace" not in activity
    assert "failure_code" not in activity


def test_automatic_batch_failure_event_is_reviewable_in_case_timeline():
    event = AuditEvent(
        id="automatic-failure",
        event_type="AGENT_RUN",
        actor="investigation-agent",
        object_type="Case",
        object_id="case-1",
        case_id="case-1",
        action_description="Automatic investigation stopped before producing findings",
        after_state={
            "status": "failed",
            "failure_code": "investigation_runtime_error",
            "failure_summary": "Automatic investigation stopped before producing findings. The case remains open for review.",
            "run_source": "automatic_batch",
            "business_date": "2026-10-01",
        },
    )

    activity = specialist_activity(event)

    assert activity["kind"] == "agent_run"
    assert activity["status"] == "failed"
    assert activity["failure_summary"] == (
        "Automatic investigation stopped before producing findings. The case remains open for review."
    )
    assert "failure_code" not in activity
    assert "run_source" not in activity


def test_case_timeline_preserves_provider_attempts_and_their_evidence_checks():
    event = AuditEvent(
        id="retried-agent-run",
        event_type="AGENT_RUN",
        actor="investigation-agent",
        object_type="Case",
        object_id="case-1",
        case_id="case-1",
        action_description="Investigation agent run failed",
        after_state={
            "trace": {
                "tool_calls": [],
                "provider_retries": [
                    {
                        "turn": 2,
                        "retry": 1,
                        "reason": "provider_rate_limit",
                        "wait_seconds": 1.0,
                        "provider": "messages-api",
                        "detail": "private provider detail",
                    }
                ],
                "provider_attempts": [
                    {
                        "provider": "claude-agent-sdk",
                        "result_returned": False,
                        "trace": {
                            "tool_calls": [
                                {
                                    "tool": "list_transactions",
                                    "status": "completed",
                                    "records_returned": 4,
                                }
                            ]
                        },
                    },
                    {
                        "provider": "messages-api",
                        "result_returned": False,
                        "trace": {
                            "error": "APIConnectionError",
                            "failure_summary": "Messages API unavailable.",
                            "tool_calls": [],
                        },
                    },
                ],
            },
            "result": None,
        },
    )

    activity = specialist_activity(event)

    assert activity["provider_attempts"] == [
        {
            "provider": "claude-agent-sdk",
            "result_returned": False,
            "tool_calls": 1,
        },
        {
            "provider": "messages-api",
            "result_returned": False,
            "tool_calls": 0,
            "failure_summary": "Messages API unavailable.",
        },
    ]
    assert activity["steps"] == ["list_transactions"]
    assert activity["provider_retries"] == [
        {
            "turn": 2,
            "retry": 1,
            "reason": "provider_rate_limit",
            "wait_seconds": 1.0,
            "provider": "messages-api",
        }
    ]
    assert "private provider detail" not in str(activity)
    assert activity["step_statuses"][0]["provider"] == "claude-agent-sdk"
    assert "trace" not in activity


def test_case_timeline_explains_legacy_provider_failure_without_raw_trace():
    event = AuditEvent(
        id="legacy-failed-agent-run",
        event_type="AGENT_RUN",
        actor="investigation-agent",
        object_type="Case",
        object_id="case-1",
        case_id="case-1",
        action_description="Investigation agent run failed",
        after_state={
            "trace": {"error": "ResultError", "tool_calls": []},
            "result": None,
        },
    )

    activity = specialist_activity(event)

    assert activity["failure_summary"] == (
        "The agent run ended before it submitted findings. No cause was asserted; "
        "the current recommendation remains in effect. Retry or continue manual review."
    )
    assert "ResultError" not in activity["failure_summary"]
    assert "trace" not in activity


def test_case_timeline_uses_stable_sequence_cursors_for_older_activity():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case-1",
                        case_number="CASE-1",
                        case_type="Reconciliation",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    )
                )
                db.add_all(
                    [
                        AuditEvent(
                            id=f"event-{seq}",
                            seq=seq,
                            event_type="CASE_NOTE_ADDED",
                            actor="finance",
                            object_type="Case",
                            object_id="case-1",
                            case_id="case-1",
                            action_description=f"Event {seq}",
                        )
                        for seq in range(1, 206)
                    ]
                )
                await db.commit()
                user = {"role": "finance", "store_scoped": False}

                first_response = Response()
                first = await case_timeline("case-1", db, user, first_response)
                assert len(first) == 100
                assert [row["seq"] for row in first] == list(range(205, 105, -1))
                assert first_response.headers["X-Has-More"] == "true"

                # New activity at the head must not shift this cursor page or duplicate rows.
                db.add(
                    AuditEvent(
                        id="event-206",
                        seq=206,
                        event_type="CASE_NOTE_ADDED",
                        actor="finance",
                        object_type="Case",
                        object_id="case-1",
                        case_id="case-1",
                        action_description="New event after page one",
                    )
                )
                await db.commit()
                second_response = Response()
                second = await case_timeline("case-1", db, user, second_response, before_seq=106)
                assert [row["seq"] for row in second] == list(range(105, 5, -1))
                assert second_response.headers["X-Has-More"] == "true"
                assert not {row["id"] for row in first} & {row["id"] for row in second}

                last_response = Response()
                last = await case_timeline("case-1", db, user, last_response, before_seq=6)
                assert [row["seq"] for row in last] == [5, 4, 3, 2, 1]
                assert last_response.headers["X-Has-More"] == "false"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_timeline_filters_agent_product_observations_before_serializing():
    event = AuditEvent(
        id="product-agent-run",
        event_type="AGENT_RUN",
        actor="investigation-agent",
        object_type="Case",
        object_id="case-1",
        case_id="case-1",
        action_description="Product evidence checked",
        after_state={
            "result": {
                "summary": "Source and catalog evidence reviewed.",
                "hypotheses": [],
                "contradictions": [],
                "missing_evidence": [],
            },
            "trace": {
                "tool_calls": [
                    {
                        "tool": "lookup_item_catalog",
                        "status": "completed",
                        "records_returned": 1,
                        "observation": {
                            "catalog_status": "applied_snapshot",
                            "catalog_revision": 12,
                            "items": [
                                {
                                    "item_code": "SKU-NEW",
                                    "status": "not_found_in_applied_snapshot",
                                    "catalog_snapshot_id": "CATALOG-12",
                                    "private_note": "must not leave the API",
                                }
                            ],
                            "private_debug": "must not leave the API",
                        },
                    },
                    {
                        "tool": "get_source_record",
                        "status": "completed",
                        "records_returned": 1,
                        "observation": {
                            "source_records": [
                                {
                                    "source_record_id": "POS-17",
                                    "source_system": "POS",
                                    "status": "Processed",
                                    "source_context": {
                                        "lines": [{"item_code": "SKU-NEW", "customer": "Private"}],
                                        "private_payload": "must not leave the API",
                                    },
                                    "raw_payload": "must not leave the API",
                                }
                            ],
                            "catalog_recheck": {
                                "catalog_status": "applied_snapshot",
                                "catalog_revision": 12,
                                "items": [{"item_code": "SKU-NEW", "status": "not_found"}],
                                "debug": "must not leave the API",
                            },
                        },
                    },
                    {
                        "tool": "list_transactions",
                        "status": "completed",
                        "observation": {"private_payload": "must not leave the API"},
                    },
                    {
                        "tool": "list_configured_transaction_rule_context",
                        "status": "completed",
                        "observation": {
                            "configured_transaction_rule_context": {
                                "status": "current_release_available",
                                "release_id": "release-12",
                                "case_scope": {
                                    "store_id": "S1",
                                    "business_date": "2026-10-01",
                                    "private_scope": "must not leave the API",
                                },
                                "findings": [
                                    {
                                        "exception_type": "SKU_NOT_FOUND",
                                        "current_rule_status": "matching_rule_id_and_error_code",
                                        "current_rules": [
                                            {
                                                "rule_id": "rule-1",
                                                "name": "Product lookup",
                                                "conditions": [
                                                    {"field": "item_code", "operator": "exists"}
                                                ],
                                                "private_rule_value": "must not leave the API",
                                            }
                                        ],
                                        "private_finding": "must not leave the API",
                                    }
                                ],
                                "private_debug": "must not leave the API",
                            }
                        },
                    },
                ]
            },
        },
    )

    activity = specialist_activity(event)
    catalog, source, other, configured_rule = activity["step_statuses"]
    assert catalog["observation"] == {
        "catalog_status": "applied_snapshot",
        "catalog_revision": 12,
        "items": [
            {
                "item_code": "SKU-NEW",
                "status": "not_found_in_applied_snapshot",
                "catalog_snapshot_id": "CATALOG-12",
            }
        ],
    }
    assert source["observation"]["source_records"][0]["source_context"] == {
        "lines": [{"item_code": "SKU-NEW"}]
    }
    assert source["observation"]["catalog_recheck"]["catalog_revision"] == 12
    assert "raw_payload" not in source["observation"]
    assert "observation" not in other
    rule_context = configured_rule["observation"]["configured_transaction_rule_context"]
    assert rule_context["case_scope"] == {"store_id": "S1", "business_date": "2026-10-01"}
    assert rule_context["findings"][0]["current_rules"][0]["conditions"] == [
        {"field": "item_code", "operator": "exists"}
    ]
    assert "must not leave the API" not in str(activity)
