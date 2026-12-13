"""Observability (runs, tokens, tools, failures) and evaluation (how people judged the agents' recommendations)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from apps.agents.models import DecisionSignal
from apps.agents.observability import _safe_failure_summary
from apps.agents.observability_routes import router
from apps.audit.models import AuditEvent
from apps.security import authentication as auth
from database import get_db
from fastapi import FastAPI
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def event(kind, after, actor="investigation-agent"):
    return AuditEvent(
        id=str(uuid.uuid4()),
        event_type=kind,
        actor=actor,
        object_type="Case",
        object_id="c",
        action_description="run",
        after_state=after,
        created_at=datetime.now(UTC),
    )


def signal(decision, exception_type="TRAN_OUT_BAL", confidence="High"):
    return DecisionSignal(
        id=str(uuid.uuid4()),
        human_decision_id=str(uuid.uuid4()),
        case_id="c",
        recommendation_id="r",
        exception_type=exception_type,
        store_id="1",
        amount=1,
        disposition_type="Adjust",
        action_class="Financial",
        confidence=confidence,
        decision=decision,
        actor="a",
        decided_at=datetime.now(UTC),
    )


@pytest.mark.parametrize(
    ("failure_code", "expected"),
    [
        ("timeout", "Agent run timed out"),
        ("provider_auth", "Agent provider authorization failed"),
        ("provider_rate_limit", "Agent provider rate limit reached"),
        ("provider_unavailable", "Agent provider is unavailable"),
        ("provider_request", "Agent provider rejected the request"),
        ("provider_error", "Agent provider stopped before submitting findings"),
        ("turn_limit", "Agent stopped at its turn limit"),
        ("runtime_error", "Agent runtime stopped before returning findings"),
        ("investigation_runtime_error", "Automatic investigation stopped before returning findings"),
    ],
)
def test_failure_summary_is_actionable_for_each_safe_failure_code(failure_code, expected):
    summary = _safe_failure_summary(
        {"failure_code": failure_code, "failure_summary": "private-provider-token=do-not-show"}
    )

    assert expected in summary
    assert "private-provider-token" not in summary


@pytest.mark.parametrize(
    "summary",
    [
        "Agent provider connection failed before findings were returned. Retry after checking agent service health.",
        "Agent provider request timed out (HTTP 408); no findings were returned. Retry later.",
    ],
)
def test_transient_provider_failure_details_remain_actionable_and_sanitized(summary):
    assert _safe_failure_summary(
        {"failure_code": "provider_unavailable", "failure_summary": summary}
    ) == summary


def test_max_turn_terminal_reason_selects_a_specific_summary_without_a_failure_code():
    summary = _safe_failure_summary(
        {
            "terminal_reason": "max_turns",
            "failure_summary": "Provider stopped before returning findings.",
        }
    )

    assert "turn limit" in summary
    assert "agent service is available" not in summary


def with_api(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(router)
            who = {"role": "finance"}

            async def identity():
                return {"user": "u", "role": who["role"]}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                await scenario(client, sessions)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_runs_are_summarised_by_agent_model_tool_and_failure_with_a_drill_down():
    async def scenario(client, sessions):
        good = event(
            "AGENT_RUN",
            {
                "model": "m1",
                "via": "claude-agent-sdk",
                "run_source": "bulk_action",
                "turns": 3,
                "input_tokens": 100,
                "output_tokens": 20,
                "cost_usd": 0.1,
                "tool_calls": [
                    {
                        "tool": "list_transactions",
                        "args": {
                            "source_system": "POS",
                            "payment_reference": "private-payment-token",
                        },
                        "status": "completed",
                        "records_returned": 4,
                        "truncated": True,
                    },
                    {
                        "tool": "get_source_record",
                        "args": {"source_record_id": "private-source-id"},
                        "status": "failed",
                        "error": "TimeoutError private-provider-detail",
                    },
                ],
                "result": {
                    "summary": "ok",
                    "hypotheses": [{"verdict": "supported", "cited_ids": ["t1"]}],
                },
                "prompt_versions": {"investigator_system": 2},
            },
        )
        bad = event(
            "AGENT_RUN",
            {
                "model": "m2",
                "error": "ResultMessage",
                "sdk_subtype": "error_max_turns",
                "failure_code": "turn_limit",
                "failure_summary": "Provider stopped before returning findings.",
                "failure_phase": "initial_investigation",
                "failure_type": "IntegrityError",
                "latency_ms": 90500,
                "provider_attempts": [
                    {
                        "provider": "claude-agent-sdk",
                        "result_returned": False,
                        "trace": {
                            "terminal_reason": "max_turns",
                            "failure_summary": "Provider stopped before returning findings.",
                        },
                    }
                ],
                "turns": 8,
                "result": None,
            },
        )
        spec = event(
            "SPECIALIST_AGENT_RUN",
            {
                "status": "Completed",
                "trace": {"model": "m1", "tool_calls": []},
                "result": {"hypotheses": []},
            },
            actor="specialist:tax_pricing",
        )
        async with sessions() as db:
            db.add_all([good, bad, spec])
            await db.commit()
        data = (await client.get("/api/agent/observability")).json()
        assert data["totals"]["runs"] == 3 and data["totals"]["failed"] == 1
        assert data["totals"]["input_tokens"] == 100
        assert data["totals"]["failed_tool_calls"] == 1
        assert {row["tool"]: row["calls"] for row in data["tools"]} == {
            "list_transactions": 1,
            "get_source_record": 1,
        }
        assert {row["tool"]: row["failed"] for row in data["tools"]} == {
            "list_transactions": 0,
            "get_source_record": 1,
        }
        assert {a["agent"] for a in data["by_agent"]} == {
            "investigation-agent",
            "specialist:tax_pricing",
        }
        assert {m["model"] for m in data["by_model"]} == {"m1", "m2"}
        assert {row["run_source"]: row["runs"] for row in data["by_source"]} == {
            "bulk_action": 1,
            "not_recorded": 2,
        }
        assert data["failure_reasons"] == [{"reason": "turn_limit", "count": 1}]
        assert next(row for row in data["recent"] if row["id"] == good.id)["run_source"] == (
            "bulk_action"
        )
        failed_row = next(row for row in data["recent"] if row["id"] == bad.id)
        assert failed_row["terminal_reason"] == "max_turns"
        assert failed_row["latency_ms"] == 90500
        detail = (await client.get(f"/api/agent/runs/{good.id}")).json()
        assert detail["run_source"] == "bulk_action"
        assert detail["summary"] == "ok" and len(detail["tool_trace"]) == 2
        assert detail["failed_tool_calls"] == 1
        assert detail["tool_trace"][0]["records_returned"] == 4
        assert detail["tool_trace"][0]["truncated"] is True
        assert detail["tool_trace"][0]["input_summary"] == (
            "Case store and business date; Source system: POS"
        )
        assert "args" not in detail["tool_trace"][0]
        assert detail["tool_trace"][1]["input_summary"] == (
            "Case store and business date; Selected source record; identifier kept private"
        )
        assert "error" not in detail["tool_trace"][1]
        assert "private-payment-token" not in str(detail)
        assert "private-source-id" not in str(detail)
        assert "private-provider-detail" not in str(detail)
        failed_detail = (await client.get(f"/api/agent/runs/{bad.id}")).json()
        assert failed_detail["failure_code"] == "turn_limit"
        assert failed_detail["failure_phase"] == "initial_investigation"
        assert failed_detail["failure_type"] == "IntegrityError"
        assert failed_detail["terminal_reason"] == "max_turns"
        assert failed_detail["turns"] == 8
        assert failed_detail["latency_ms"] == 90500
        assert failed_detail["usage_recorded"] is False
        assert "turn limit" in failed_detail["failure_summary"]
        assert "agent service is available" not in failed_detail["failure_summary"]
        assert "turn limit" in failed_detail["provider_attempts"][0]["failure_summary"]
        assert detail["usage_recorded"] is True
        assert detail["prompt_versions"] == {"investigator_system": 2}
        assert (await client.get("/api/agent/runs/nope")).status_code == 404

    with_api(scenario)


def test_failure_context_rejects_unapproved_phase_and_untrusted_exception_text():
    from apps.agents.observability import _safe_failure_phase, _safe_failure_type

    assert _safe_failure_phase({"failure_phase": "evidence_resumption"}) == "evidence_resumption"
    assert _safe_failure_phase({"failure_phase": "private phase"}) is None
    assert _safe_failure_type({"failure_type": "IntegrityError"}) == "IntegrityError"
    assert _safe_failure_type({"failure_type": "IntegrityError: secret"}) is None


def test_malformed_tool_status_is_safely_projected_as_unknown():
    async def scenario(client, sessions):
        run = event(
            "AGENT_RUN",
            {
                "tool_calls": [
                    {
                        "tool": "list_transactions",
                        "args": {"store_id": "private-store-id"},
                        "status": ["completed", "failed"],
                        "records_returned": 0,
                    }
                ],
                "result": {"summary": "No transactions found."},
            },
        )
        async with sessions() as db:
            db.add(run)
            await db.commit()

        response = await client.get(f"/api/agent/runs/{run.id}")
        assert response.status_code == 200
        detail = response.json()
        assert detail["tool_trace"][0]["status"] == "unknown"
        assert detail["tool_trace"][0]["records_returned"] == 0
        assert "private-store-id" not in str(detail)

    with_api(scenario)


def test_unclassified_provider_error_text_is_not_exposed_as_a_failure_reason():
    async def scenario(client, sessions):
        private_error = "private-token=do-not-show"
        failed = event(
            "AGENT_RUN",
            {
                "error": private_error,
                "failure_code": private_error,
                "failure_summary": private_error,
                "provider_attempts": [
                    {
                        "provider": "messages-api",
                        "result_returned": False,
                        "trace": {"failure_summary": private_error},
                    }
                ],
                "result": None,
            },
        )
        async with sessions() as db:
            db.add(failed)
            await db.commit()

        data = (await client.get("/api/agent/observability")).json()
        assert data["failure_reasons"] == [{"reason": "runtime_error", "count": 1}]
        row = data["recent"][0]
        assert row["terminal_reason"] == "runtime_error"
        assert private_error not in str(data)

        detail = (await client.get(f"/api/agent/runs/{failed.id}")).json()
        assert detail["terminal_reason"] == "runtime_error"
        assert detail["failure_code"] == "runtime_error"
        assert detail["failure_summary"] == (
            "Agent runtime stopped before returning findings. Review completed evidence and the run trace before retrying."
        )
        assert detail["provider_attempts"][0]["failure_summary"] == (
            "Provider stopped before returning findings. Review the case and retry when the agent service is available."
        )
        assert private_error not in str(detail)

    with_api(scenario)


def test_failure_summary_groups_provider_api_errors_by_safe_failure_code():
    async def scenario(client, sessions):
        limited = event(
            "AGENT_RUN",
            {
                "terminal_reason": "api_error",
                "failure_code": "provider_rate_limit",
                "failure_summary": "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.",
                "result": None,
            },
        )
        async with sessions() as db:
            db.add(limited)
            await db.commit()

        data = (await client.get("/api/agent/observability")).json()
        assert data["failure_reasons"] == [{"reason": "provider_rate_limit", "count": 1}]

    with_api(scenario)


def test_observability_pages_older_runs_without_changing_period_aggregates():
    async def scenario(client, sessions):
        created = [
            event("AGENT_RUN", {"result": {"summary": f"run {index}"}})
            for index in range(5)
        ]
        anchor = datetime.now(UTC)
        for index, row in enumerate(created):
            row.created_at = anchor - timedelta(minutes=index)
        async with sessions() as db:
            db.add_all(created)
            await db.commit()

        first = (await client.get("/api/agent/observability", params={"limit": 2})).json()
        second = (
            await client.get(
                "/api/agent/observability", params={"limit": 2, "offset": 2}
            )
        ).json()
        final = (
            await client.get(
                "/api/agent/observability", params={"limit": 2, "offset": 4}
            )
        ).json()
        invalid_limit = await client.get(
            "/api/agent/observability", params={"limit": 101}
        )
        invalid_offset = await client.get(
            "/api/agent/observability", params={"offset": -1}
        )

        assert [row["id"] for row in first["recent"]] == [row.id for row in created[:2]]
        assert [row["id"] for row in second["recent"]] == [row.id for row in created[2:4]]
        assert [row["id"] for row in final["recent"]] == [created[4].id]
        assert first["recent_has_more"] is True
        assert second["recent_has_more"] is True
        assert final["recent_has_more"] is False
        assert (first["recent_offset"], first["recent_limit"]) == (0, 2)
        assert first["totals"] == second["totals"] == final["totals"]
        assert invalid_limit.status_code == invalid_offset.status_code == 422

    with_api(scenario)


def test_retried_provider_attempts_keep_original_tool_calls_visible():
    async def scenario(client, sessions):
        retried = event(
            "AGENT_RUN",
            {
                "result": None,
                "failure_summary": "Messages API unavailable.",
                "provider_retries": [
                    {
                        "turn": 2,
                        "retry": 1,
                        "reason": "provider_rate_limit",
                        "wait_seconds": 1.0,
                        "provider": "claude-agent-sdk",
                        "provider_detail": "never return this field",
                    },
                    {
                        "turn": 3,
                        "retry": 1,
                        "reason": "provider_unavailable",
                        "wait_seconds": 2.0,
                        "provider": "messages-api",
                    },
                    {
                        "turn": 4,
                        "retry": 1,
                        "reason": "timeout",
                        "wait_seconds": 1.0,
                        "provider": "messages-api",
                    },
                    {
                        "turn": 5,
                        "retry": 1,
                        "reason": "sensitive provider response",
                        "wait_seconds": 1.0,
                        "provider": "messages-api",
                    },
                ],
                "provider_attempts": [
                    {
                        "provider": "claude-agent-sdk",
                        "result_returned": False,
                        "trace": {
                            "input_tokens": 11,
                            "output_tokens": 7,
                            "cost_usd": 0.02,
                            "turns": 3,
                            "tool_calls": [
                                {
                                    "tool": "list_transactions",
                                    "status": "completed",
                                    "records_returned": 4,
                                },
                                {
                                    "tool": "list_transaction_details",
                                    "status": "completed",
                                    "records_returned": 19,
                                },
                            ],
                        },
                    },
                    {
                        "provider": "messages-api",
                        "result_returned": False,
                        "trace": {
                            "input_tokens": 5,
                            "output_tokens": 4,
                            "cost_usd": 0.01,
                            "turns": 2,
                            "error": "APIConnectionError",
                            "failure_summary": "Messages API unavailable.",
                            "tool_calls": [],
                        },
                    },
                ],
            },
        )
        async with sessions() as db:
            db.add(retried)
            await db.commit()

        data = (await client.get("/api/agent/observability")).json()
        recent = next(row for row in data["recent"] if row["id"] == retried.id)
        assert recent["tool_calls"] == 2
        assert (recent["input_tokens"], recent["output_tokens"]) == (16, 11)
        assert recent["cost_usd"] == 0.03
        assert recent["turns"] == 5
        assert {row["tool"] for row in data["tools"]} >= {
            "list_transactions",
            "list_transaction_details",
        }
        detail = (await client.get(f"/api/agent/runs/{retried.id}")).json()
        assert [attempt["provider"] for attempt in detail["provider_attempts"]] == [
            "claude-agent-sdk",
            "messages-api",
        ]
        assert [attempt["tool_calls"] for attempt in detail["provider_attempts"]] == [2, 0]
        assert detail["provider_retries"] == [
            {
                "turn": 2,
                "retry": 1,
                "reason": "provider_rate_limit",
                "wait_seconds": 1.0,
                "provider": "claude-agent-sdk",
            },
            {
                "turn": 3,
                "retry": 1,
                "reason": "provider_unavailable",
                "wait_seconds": 2.0,
                "provider": "messages-api",
            },
            {
                "turn": 4,
                "retry": 1,
                "reason": "timeout",
                "wait_seconds": 1.0,
                "provider": "messages-api",
            }
        ]
        assert "provider_detail" not in str(detail)
        assert [call["provider"] for call in detail["tool_trace"]] == [
            "claude-agent-sdk",
            "claude-agent-sdk",
        ]

    with_api(scenario)


def test_evaluation_reports_agreement_calibration_and_flags_weak_scenarios():
    async def scenario(client, sessions):
        async with sessions() as db:
            db.add_all(
                [signal("Approved") for _ in range(8)]
                + [signal("Approved", "TENDER_MISMATCH", "Low")]
                + [signal("Rejected", "TENDER_MISMATCH", "Low") for _ in range(5)]
            )
            db.add_all(
                [
                    event(
                        "AGENT_RUN",
                        {
                            "result": {
                                "hypotheses": [
                                    {"verdict": "supported", "cited_ids": ["lead-evidence"]},
                                    {"verdict": "supported", "cited_ids": []},
                                ]
                            }
                        },
                    ),
                    event(
                        "SPECIALIST_AGENT_RUN",
                        {
                            "result": {
                                "hypotheses": [
                                    {"verdict": "supported", "cited_ids": ["specialist-evidence"]},
                                    {"verdict": "contradicted", "cited_ids": ["other-evidence"]},
                                ]
                            }
                        },
                        actor="specialist:tax_pricing",
                    ),
                    event(
                        "AGENT_EVIDENCE_FALLBACK",
                        {
                            "result": {
                                "hypotheses": [
                                    {"verdict": "supported", "cited_ids": ["fallback-evidence"]}
                                ]
                            }
                        },
                        actor="evidence-validation-fallback",
                    ),
                ]
            )
            await db.commit()
        data = (await client.get("/api/agent/evaluation")).json()
        assert data["recommendations"]["decisions"] == 14
        assert data["recommendations"]["agreement"] == round(9 / 14, 3)
        assert data["recommendations"]["high_confidence_approved"] == 1.0
        weak = data["needs_attention"]
        assert [w["exception_type"] for w in weak] == ["TENDER_MISMATCH"]
        assert data["by_scenario"][0]["exception_type"] == "TRAN_OUT_BAL"
        assert data["findings"] == {
            "hypotheses": 4,
            "supported": 3,
            "supported_with_citations": 2,
            "citation_rate": round(2 / 3, 3),
        }

    with_api(scenario)


def test_nimbus_assistant_answers_appear_as_runs_and_in_the_evaluation():
    async def scenario(client, sessions):
        async with sessions() as db:
            db.add_all(
                [
                    event(
                        "CHAT_RUN",
                        {
                            "ok": True,
                            "model": "m1",
                            "via": "anthropic-api",
                            "input_tokens": 50,
                            "output_tokens": 10,
                            "latency_ms": 900,
                        },
                        actor="nimbus-assistant",
                    ),
                    event("CHAT_RUN", {"ok": False, "model": "m1"}, actor="nimbus-assistant"),
                ]
            )
            await db.commit()
        data = (await client.get("/api/agent/observability")).json()
        assert [a["agent"] for a in data["by_agent"]] == ["nimbus-assistant"]
        assert data["by_source"] == [
            {
                "run_source": "assistant_chat",
                "runs": 2,
                "failed": 1,
                "input_tokens": 50,
                "output_tokens": 10,
                "cost_usd": 0.0,
                "tool_calls": 0,
                "failed_tool_calls": 0,
            }
        ]
        assert data["totals"]["runs"] == 2 and data["totals"]["failed"] == 1
        assert data["recent"][0]["latency_ms"] in (900, None)
        ev = (await client.get("/api/agent/evaluation")).json()
        assert ev["assistant"] == {"answers": 2, "model_answered": 1, "fallback_rate": 0.5}

    with_api(scenario)
