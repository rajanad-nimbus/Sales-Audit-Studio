"""What the agents did (observability) and how good it was (evaluation), computed from the audit trail and decisions.

Nothing here changes behaviour. Runs come from AGENT_RUN and SPECIALIST_AGENT_RUN audit events; quality comes from what
people decided about the agents' recommendations, what was handled automatically and undone, and learned-rule outcomes.
"""

import re
from collections import Counter, defaultdict
from datetime import timedelta

from model_base import utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents.agent_tools import safe_tool_input_summary
from apps.agents.models import ApprovalPolicyUse, DecisionSignal, JudgmentRuleApplication
from apps.audit.models import AuditEvent
from apps.cases.models import Case

RUN_EVENTS = ("AGENT_RUN", "SPECIALIST_AGENT_RUN", "CHAT_RUN")
RUN_SOURCES = {"manual", "bulk_action", "automatic_batch", "assistant_chat"}
MIN_SAMPLE = 5  # decisions needed before a rate is called out as weak
SAFE_TERMINAL_REASONS = {
    "api_error",
    "max_turns",
    "completed",
    "aborted_streaming",
    "aborted_tools",
}
SAFE_FAILURE_CODES = {
    "timeout",
    "provider_auth",
    "provider_rate_limit",
    "provider_unavailable",
    "provider_request",
    "provider_error",
    "turn_limit",
    "runtime_error",
    "investigation_runtime_error",
}
SAFE_SDK_SUBTYPES = {
    "success",
    "error_max_turns",
    "error_during_execution",
    "error_claude_code",
    "error_api",
}
SAFE_PROVIDER_RETRY_REASONS = {
    "provider_rate_limit",
    "provider_unavailable",
    "timeout",
}
SAFE_ERROR_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,78}(?:Error|Exception)$")
SAFE_ERROR_LABELS = {"ResultMessage"}
SAFE_FAILURE_SUMMARIES = {
    "Agent reached its turn limit before submitting findings.",
    "The agent reached its turn limit before returning findings.",
    "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later.",
    "Investigation timed out before findings were returned. Retry after checking agent service health.",
    "Agent provider authorization failed (HTTP 401); no findings were returned. Check the agent connection.",
    "Agent provider authorization failed (HTTP 403); no findings were returned. Check the agent connection.",
    "Agent provider ended the run before findings were submitted. Retry or review agent service health.",
    "Messages API unavailable.",
    "SDK timed out before findings.",
    "Agent provider connection failed before findings were returned. Retry after checking agent service health.",
    "Agent provider request timed out (HTTP 408); no findings were returned. Retry later.",
    "Automatic investigation stopped before producing findings. The case remains open for review.",
    "Automatic evidence recheck stopped before producing findings. The case remains open for review.",
    "Agent stopped at its turn limit before returning findings. Review the completed checks, then continue the case manually or ask the IT Admin to review the run limit.",
}
FAILURE_SUMMARY_BY_CODE = {
    "timeout": "Agent run timed out before returning findings. Review completed evidence and service health before retrying.",
    "provider_auth": "Agent provider authorization failed. Check the configured provider connection; no findings were returned.",
    "provider_rate_limit": "Agent provider rate limit reached. Retry after the limit window; no findings were returned.",
    "provider_unavailable": "Agent provider is unavailable. Keep the case open and retry after service recovery.",
    "provider_request": "Agent provider rejected the request. Check the model and provider configuration; no findings were returned.",
    "provider_error": "Agent provider stopped before submitting findings. Review the run trace and service health before retrying.",
    "turn_limit": "Agent stopped at its turn limit before returning findings. Review the completed checks, then continue the case manually or ask the IT Admin to review the run limit.",
    "runtime_error": "Agent runtime stopped before returning findings. Review completed evidence and the run trace before retrying.",
    "investigation_runtime_error": "Automatic investigation stopped before returning findings. The case remains open for review.",
}
GENERIC_FAILURE_SUMMARY = (
    "Provider stopped before returning findings. Review the case and retry when the agent service is available."
)


def _agent(event: AuditEvent) -> str:
    if event.event_type == "CHAT_RUN":
        return "nimbus-assistant"
    return event.actor if event.event_type == "SPECIALIST_AGENT_RUN" else "investigation-agent"


def _run_source(event: AuditEvent) -> str:
    if event.event_type == "CHAT_RUN":
        return "assistant_chat"
    after = event.after_state if isinstance(event.after_state, dict) else {}
    source = after.get("run_source")
    return source if isinstance(source, str) and source in RUN_SOURCES else "not_recorded"


def _ok(event: AuditEvent) -> bool:
    after = event.after_state or {}
    if event.event_type == "CHAT_RUN":
        return bool(after.get("ok"))
    if event.event_type == "SPECIALIST_AGENT_RUN":
        return after.get("status") not in (None, "failed", "unavailable") and bool(
            after.get("result")
        )
    return bool(after.get("result"))


def _trace(event: AuditEvent) -> dict:
    after = event.after_state or {}
    return after.get("trace") if event.event_type == "SPECIALIST_AGENT_RUN" else after


def _provider_calls(trace: dict) -> list[dict]:
    attempts = trace.get("provider_attempts")
    if not isinstance(attempts, list):
        attempts = []
    if not attempts:
        return [call for call in (trace.get("tool_calls") or []) if isinstance(call, dict)]
    calls = []
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        provider_trace = attempt.get("trace") or {}
        if not isinstance(provider_trace, dict):
            continue
        provider = attempt.get("provider")
        calls.extend(
            {**call, **({"provider": provider} if isinstance(provider, str) else {})}
            for call in (provider_trace.get("tool_calls") or [])
            if isinstance(call, dict)
        )
    return calls


def _safe_tool_calls(trace: dict) -> list[dict]:
    """Project tool traces without returning raw filters, identifiers, or error strings."""
    safe_calls = []
    for call in _provider_calls(trace):
        tool = call.get("tool") if isinstance(call.get("tool"), str) else None
        raw_status = call.get("status")
        status = (
            raw_status
            if isinstance(raw_status, str) and raw_status in {"completed", "failed"}
            else "unknown"
        )
        row = {
            "provider": call.get("provider") if isinstance(call.get("provider"), str) else None,
            "tool": tool,
            "input_summary": (
                call.get("input_summary")
                if isinstance(call.get("input_summary"), str)
                else safe_tool_input_summary(tool or "", call.get("args"))
            ),
            "status": status,
        }
        count = call.get("records_returned")
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            row["records_returned"] = count
        if isinstance(call.get("truncated"), bool):
            row["truncated"] = call["truncated"]
        safe_calls.append(row)
    return safe_calls


def _tool_call_failed(call: dict) -> bool:
    return call.get("status") == "failed" or bool(call.get("error"))


def _terminal_reason(trace: dict) -> str | None:
    reason = trace.get("terminal_reason")
    if isinstance(reason, str) and reason in SAFE_TERMINAL_REASONS:
        return reason
    subtype = trace.get("sdk_subtype")
    if isinstance(subtype, str) and subtype in SAFE_SDK_SUBTYPES:
        return subtype.removeprefix("error_")
    failure_code = trace.get("failure_code")
    if isinstance(failure_code, str) and failure_code in SAFE_FAILURE_CODES:
        return failure_code
    error_type = trace.get("error_type") or trace.get("error")
    if isinstance(error_type, str) and SAFE_ERROR_TYPE.fullmatch(error_type):
        return error_type
    return "runtime_error" if error_type or failure_code or reason else None


def _safe_error_label(trace: dict) -> str | None:
    for value in (trace.get("error_type"), trace.get("error")):
        if isinstance(value, str) and (
            SAFE_ERROR_TYPE.fullmatch(value) or value in SAFE_ERROR_LABELS
        ):
            return value
    return None


def _safe_failure_code(trace: dict) -> str | None:
    code = trace.get("failure_code")
    if isinstance(code, str) and code in SAFE_FAILURE_CODES:
        return code
    return "runtime_error" if code else None


def _safe_failure_summary(trace: dict) -> str | None:
    summary = trace.get("failure_summary")
    if isinstance(summary, str) and summary in SAFE_FAILURE_SUMMARIES:
        return summary
    code = _safe_failure_code(trace)
    if code in FAILURE_SUMMARY_BY_CODE:
        return FAILURE_SUMMARY_BY_CODE[code]
    if _terminal_reason(trace) == "max_turns":
        return FAILURE_SUMMARY_BY_CODE["turn_limit"]
    if summary or trace.get("failure_code") or trace.get("error") or trace.get("error_type"):
        return GENERIC_FAILURE_SUMMARY


def _safe_failure_type(trace: dict) -> str | None:
    """Expose only a plain exception class name, never provider/database error text."""
    value = trace.get("failure_type")
    if isinstance(value, str) and SAFE_ERROR_TYPE.fullmatch(value):
        return value
    return None


def _safe_failure_phase(trace: dict) -> str | None:
    value = trace.get("failure_phase")
    return value if value in {"initial_investigation", "evidence_resumption"} else None
    return None


def _provider_attempts(trace: dict) -> list[dict]:
    attempts = trace.get("provider_attempts")
    if not isinstance(attempts, list):
        return []
    summaries = []
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        attempt_trace = attempt.get("trace")
        attempt_trace = attempt_trace if isinstance(attempt_trace, dict) else {}
        calls = attempt_trace.get("tool_calls") or []
        summaries.append(
            {
                "provider": attempt.get("provider"),
                "result_returned": bool(attempt.get("result_returned")),
                "tool_calls": len([call for call in calls if isinstance(call, dict)]),
                "failure_summary": _safe_failure_summary(attempt_trace),
                "terminal_reason": _terminal_reason(attempt_trace),
            }
        )
    return summaries


def _provider_retries(trace: dict) -> list[dict]:
    """Expose bounded retry metadata while dropping raw provider details."""
    retries = trace.get("provider_retries")
    if not isinstance(retries, list):
        return []
    safe = []
    for item in retries:
        if not isinstance(item, dict):
            continue
        turn, retry = item.get("turn"), item.get("retry")
        wait = item.get("wait_seconds")
        if (
            not isinstance(turn, int)
            or isinstance(turn, bool)
            or turn < 1
            or not isinstance(retry, int)
            or isinstance(retry, bool)
            or retry != 1
            or item.get("reason") not in SAFE_PROVIDER_RETRY_REASONS
            or not isinstance(wait, (int, float))
            or isinstance(wait, bool)
            or not 0 <= wait <= 30
        ):
            continue
        safe.append(
            {
                "turn": turn,
                "retry": retry,
                "reason": item["reason"],
                "wait_seconds": float(wait),
                **(
                    {"provider": item["provider"]}
                    if item.get("provider") in {"claude-agent-sdk", "messages-api"}
                    else {"provider": trace["via"]}
                    if trace.get("via") in {"claude-agent-sdk", "messages-api"}
                    else {}
                ),
            }
        )
    return safe


def _usage_recorded(trace: dict) -> bool:
    marker = trace.get("usage_recorded")
    if isinstance(marker, bool):
        return marker
    # Older run records have no explicit marker. Positive token counts still prove usage;
    # defaulted zeroes do not prove that the provider reported usage.
    return any(
        isinstance(trace.get(key), int)
        and not isinstance(trace.get(key), bool)
        and trace[key] > 0
        for key in ("input_tokens", "output_tokens")
    )


def _row(event: AuditEvent, numbers: dict[str, str]) -> dict:
    t = _trace(event) or {}
    calls = _provider_calls(t)
    attempts = t.get("provider_attempts")
    attempt_traces = (
        [
            attempt.get("trace")
            for attempt in attempts
            if isinstance(attempt, dict) and isinstance(attempt.get("trace"), dict)
        ]
        if isinstance(attempts, list)
        else []
    )
    measured_traces = attempt_traces or [t]
    usage_recorded = any(_usage_recorded(trace) for trace in measured_traces)
    return {
        "id": event.id,
        "at": event.created_at,
        "case_id": event.case_id,
        "case_number": numbers.get(event.case_id),
        "agent": _agent(event),
        "run_source": _run_source(event),
        "model": t.get("model"),
        "via": t.get("via"),
        "ok": _ok(event),
        "turns": sum(trace.get("turns") or 0 for trace in measured_traces) or t.get("turns"),
        "tool_calls": len(calls),
        "failed_tool_calls": sum(_tool_call_failed(call) for call in calls),
        "input_tokens": sum(trace.get("input_tokens") or 0 for trace in measured_traces),
        "output_tokens": sum(trace.get("output_tokens") or 0 for trace in measured_traces),
        "usage_recorded": usage_recorded,
        "cost_usd": sum(
            float(trace["cost_usd"])
            for trace in measured_traces
            if trace.get("cost_usd") is not None
        )
        or t.get("cost_usd"),
        "terminal_reason": _terminal_reason(t),
        "latency_ms": t.get("latency_ms"),
        "prompt_versions": (event.after_state or {}).get("prompt_versions") or {},
    }


def _ran(event: AuditEvent) -> bool:
    """A specialist that was unavailable never ran; it is not a failed run."""
    status = (event.after_state or {}).get("status") or ""
    return not (
        event.event_type == "SPECIALIST_AGENT_RUN" and status.startswith("Agent unavailable")
    )


async def _events(db: AsyncSession, days: int) -> list[AuditEvent]:
    since = utcnow() - timedelta(days=days)
    found = list(
        (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type.in_(RUN_EVENTS), AuditEvent.created_at >= since)
                .order_by(AuditEvent.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [e for e in found if _ran(e)]


async def _case_numbers(db: AsyncSession, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    rows = (await db.execute(select(Case.id, Case.case_number).where(Case.id.in_(ids)))).all()
    return {i: n for i, n in rows}


def _bucket() -> dict:
    return {
        "runs": 0,
        "failed": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "tool_calls": 0,
        "failed_tool_calls": 0,
    }


def _add(bucket: dict, row: dict) -> None:
    bucket["runs"] += 1
    bucket["failed"] += 0 if row["ok"] else 1
    bucket["input_tokens"] += row["input_tokens"]
    bucket["output_tokens"] += row["output_tokens"]
    bucket["cost_usd"] += float(row["cost_usd"] or 0)
    bucket["tool_calls"] += row["tool_calls"]
    bucket["failed_tool_calls"] += row["failed_tool_calls"]


async def observability(
    db: AsyncSession, days: int = 14, recent: int = 30, offset: int = 0
) -> dict:
    events = await _events(db, days)
    shown = events[offset : offset + recent]
    numbers = await _case_numbers(db, {e.case_id for e in shown})
    recent_rows = [_row(e, numbers) for e in shown]
    rows = [_row(e, {}) for e in events]
    total, by_day, by_agent, by_model, by_source = (
        _bucket(),
        defaultdict(_bucket),
        defaultdict(_bucket),
        defaultdict(_bucket),
        defaultdict(_bucket),
    )
    tools, failed_tools, reasons, versions = Counter(), Counter(), Counter(), Counter()
    for e, r in zip(events, rows, strict=True):
        _add(total, r)
        _add(by_day[r["at"].date().isoformat()], r)
        _add(by_agent[r["agent"]], r)
        _add(by_model[r["model"] or "unknown"], r)
        _add(by_source[r["run_source"]], r)
        for call in _provider_calls(_trace(e) or {}):
            if isinstance(call, dict):
                tools[call.get("tool") or call.get("name") or "unknown"] += 1
                if _tool_call_failed(call):
                    failed_tools[call.get("tool") or call.get("name") or "unknown"] += 1
        if not r["ok"] and r["terminal_reason"]:
            # SDK terminal states such as ``api_error`` hide the actual safe
            # provider failure code (for example, a rate limit). Prefer the
            # classified cause when present so the aggregate helps operators
            # decide what to fix; retain the terminal state for legacy traces.
            failure_reason = _safe_failure_code(_trace(e) or {}) or r["terminal_reason"]
            reasons[str(failure_reason)] += 1
        for name, v in r["prompt_versions"].items():
            versions[f"{name}@v{v}"] += 1
    return {
        "days": days,
        "totals": {
            **total,
            "success_rate": (1 - total["failed"] / total["runs"]) if total["runs"] else None,
        },
        "by_day": [{"date": d, **b} for d, b in sorted(by_day.items())],
        "by_agent": [{"agent": a, **b} for a, b in sorted(by_agent.items())],
        "by_model": [{"model": m, **b} for m, b in sorted(by_model.items())],
        "by_source": [
            {"run_source": source, **bucket} for source, bucket in sorted(by_source.items())
        ],
        "tools": [
            {"tool": t, "calls": n, "failed": failed_tools[t]}
            for t, n in tools.most_common(12)
        ],
        "failure_reasons": [{"reason": k, "count": n} for k, n in reasons.most_common(8)],
        "recent": recent_rows,
        "recent_offset": offset,
        "recent_limit": recent,
        "recent_has_more": offset + len(shown) < len(events),
    }


async def run_detail(db: AsyncSession, run_id: str) -> dict | None:
    e = (
        await db.execute(
            select(AuditEvent).where(AuditEvent.id == run_id, AuditEvent.event_type.in_(RUN_EVENTS))
        )
    ).scalar_one_or_none()
    if not e:
        return None
    numbers = await _case_numbers(db, {e.case_id})
    after = e.after_state or {}
    result = after.get("result") or {}
    return {
        **_row(e, numbers),
        "summary": result.get("summary"),
        "hypotheses": result.get("hypotheses") or [],
        "missing_evidence": result.get("missing_evidence") or [],
        "tool_trace": _safe_tool_calls(_trace(e) or {}),
        "provider_attempts": _provider_attempts(_trace(e) or {}),
        "provider_retries": _provider_retries(_trace(e) or {}),
        "error": _safe_error_label(_trace(e) or {}),
        "failure_code": _safe_failure_code(_trace(e) or {}),
        "failure_summary": _safe_failure_summary(_trace(e) or {}),
        "failure_type": _safe_failure_type(_trace(e) or {}),
        "failure_phase": _safe_failure_phase(_trace(e) or {}),
    }


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


async def evaluation(db: AsyncSession, days: int = 90) -> dict:
    since = utcnow() - timedelta(days=days)
    signals = list(
        (await db.execute(select(DecisionSignal).where(DecisionSignal.decided_at >= since)))
        .scalars()
        .all()
    )
    approved = [s for s in signals if s.decision == "Approved"]
    by_type: dict[str, list[DecisionSignal]] = defaultdict(list)
    by_conf: dict[str, list[DecisionSignal]] = defaultdict(list)
    by_week: dict[str, list[DecisionSignal]] = defaultdict(list)
    for s in signals:
        by_type[s.exception_type].append(s)
        by_conf[s.confidence].append(s)
        y, w, _ = s.decided_at.date().isocalendar()
        by_week[f"{y}-W{w:02d}"].append(s)

    def block(items: list[DecisionSignal]) -> dict:
        ok = sum(1 for s in items if s.decision == "Approved")
        return {
            "decisions": len(items),
            "approved": ok,
            "rejected": sum(1 for s in items if s.decision == "Rejected"),
            "other": sum(1 for s in items if s.decision not in ("Approved", "Rejected")),
            "agreement": _rate(ok, len(items)),
        }

    scenarios = sorted(
        ({"exception_type": t, **block(v)} for t, v in by_type.items()),
        key=lambda x: -x["decisions"],
    )
    attention = [
        {**s, "why": f"People accepted only {round(s['agreement'] * 100)}% of recommendations"}
        for s in scenarios
        if s["decisions"] >= MIN_SAMPLE and (s["agreement"] or 0) < 0.6
    ]
    uses = list(
        (await db.execute(select(ApprovalPolicyUse).where(ApprovalPolicyUse.used_at >= since)))
        .scalars()
        .all()
    )
    apps = list(
        (
            await db.execute(
                select(JudgmentRuleApplication).where(JudgmentRuleApplication.applied_at >= since)
            )
        )
        .scalars()
        .all()
    )
    decided = [a for a in apps if a.outcome]
    events = await _events(db, days)
    chats = [e.after_state or {} for e in events if e.event_type == "CHAT_RUN"]
    hyps = [
        h
        for e in events
        if e.event_type in {"AGENT_RUN", "SPECIALIST_AGENT_RUN"}
        for h in ((e.after_state or {}).get("result") or {}).get("hypotheses", [])
        if isinstance(h, dict)
    ]
    supported = [h for h in hyps if h.get("verdict") == "supported"]
    return {
        "days": days,
        "recommendations": {
            **block(signals),
            "high_confidence_approved": block(by_conf.get("High", [])).get("agreement"),
            "approved_total": len(approved),
        },
        "by_scenario": scenarios,
        "by_confidence": [{"confidence": c, **block(v)} for c, v in sorted(by_conf.items())],
        "trend": [{"week": w, **block(v)} for w, v in sorted(by_week.items())],
        "needs_attention": attention,
        "automation": {
            "handled": len(uses),
            "undone": sum(1 for u in uses if u.undone_at),
            "undo_rate": _rate(sum(1 for u in uses if u.undone_at), len(uses)),
        },
        "learned_rules": {
            "applied": len(apps),
            "decided": len(decided),
            "accepted": sum(1 for a in decided if a.outcome == "accepted"),
            "acceptance": _rate(sum(1 for a in decided if a.outcome == "accepted"), len(decided)),
        },
        "assistant": {
            "answers": len(chats),
            "model_answered": sum(1 for c in chats if c.get("ok")),
            "fallback_rate": _rate(sum(1 for c in chats if not c.get("ok")), len(chats)),
        },
        "findings": {
            "hypotheses": len(hyps),
            "supported": len(supported),
            "supported_with_citations": sum(1 for h in supported if h.get("cited_ids")),
            "citation_rate": _rate(sum(1 for h in supported if h.get("cited_ids")), len(supported)),
        },
    }
