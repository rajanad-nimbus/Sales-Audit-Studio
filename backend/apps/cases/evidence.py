"""Case evidence and collaboration endpoints."""

import uuid
from typing import Annotated

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from integrations.ontology import nimbus
from model_base import utcnow
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import (
    Case,
    CaseNote,
    EvidenceConflict,
    EvidenceRequest,
    EvidenceSnapshot,
    Recommendation,
)
from apps.cases.schemas import (
    CaseNoteCreate,
    EvidenceConflictResolve,
    EvidenceOverride,
)
from apps.cases.service import locked_scoped_case
from apps.security import scope
from apps.security.authentication import require_role

router = APIRouter()
MAX_CASE_HISTORY_ITEMS = 200
MAX_EVIDENCE_PAGE_SIZE = 200
MAX_TIMELINE_PAGE_SIZE = 200
DEFAULT_TIMELINE_PAGE_SIZE = 100
PRODUCT_SOURCE_FIELDS = {
    "receipt_id",
    "transaction_id",
    "line_id",
    "item_code",
    "product_code",
    "sku",
    "product_id",
    "record_type",
    "amount",
    "item_status",
    "item_status_effect",
    "product_status",
    "status_code",
    "register_id",
    "cashier_id",
    "store_id",
    "store_code",
    "mapping_status",
    "source_mapping",
}
PRODUCT_SOURCE_CONTAINERS = {"item", "items", "line", "lines", "product", "products", "details"}


def _safe_product_catalog_observation(observation: dict) -> dict:
    safe = {
        key: observation[key]
        for key in (
            "catalog_status",
            "catalog_source",
            "catalog_revision",
            "effective_date_support",
            "truncated",
        )
        if isinstance(observation.get(key), (str, int, float, bool))
    }
    items = []
    for item in (
        observation.get("items", [])[:50] if isinstance(observation.get("items"), list) else []
    ):
        if not isinstance(item, dict):
            continue
        safe_item = {
            key: item[key]
            for key in (
                "item_code",
                "status",
                "name",
                "updated_at",
                "updated_after_case_detection",
                "effective_date_support",
                "valid_on_business_date",
                "catalog_reference_id",
                "catalog_snapshot_id",
            )
            if isinstance(item.get(key), (str, int, float, bool))
        }
        for key in ("source_record_ids", "transaction_line_ids"):
            values = item.get(key)
            if isinstance(values, list):
                safe_item[key] = [value[:240] for value in values[:50] if isinstance(value, str)]
        items.append(safe_item)
    safe["items"] = items
    return safe


def _safe_product_source_record(observation: dict) -> dict:
    safe = {
        key: value[:240] if isinstance(value, str) else value
        for key, value in observation.items()
        if key in {"source_record_id", "source_system", "status", "truncated"}
        and isinstance(value, (str, bool))
    }

    def filter_context(value, depth: int = 0):
        if depth > 5:
            return None
        if isinstance(value, dict):
            result = {}
            for key, child in value.items():
                normalized = str(key).lower()
                if normalized in PRODUCT_SOURCE_FIELDS and isinstance(
                    child, (str, int, float, bool)
                ):
                    result[str(key)[:80]] = child[:240] if isinstance(child, str) else child
                elif normalized in PRODUCT_SOURCE_CONTAINERS and isinstance(child, (dict, list)):
                    nested = filter_context(child, depth + 1)
                    if nested:
                        result[str(key)[:80]] = nested
            return result
        if isinstance(value, list):
            return [
                item
                for entry in value[:20]
                if (item := filter_context(entry, depth + 1)) is not None
            ]
        return None

    context = filter_context(observation.get("source_context"))
    if context:
        safe["source_context"] = context
    return safe


def _safe_product_source_observation(observation: dict) -> dict:
    safe = {}
    records = observation.get("source_records")
    if isinstance(records, list):
        safe["source_records"] = [
            _safe_product_source_record(record)
            for record in records[:25]
            if isinstance(record, dict)
        ]
    if observation.get("source_record_id"):
        safe.update(_safe_product_source_record(observation))
    catalog_recheck = observation.get("catalog_recheck")
    if isinstance(catalog_recheck, dict):
        safe["catalog_recheck"] = _safe_product_catalog_observation(catalog_recheck)
    return safe


def _safe_transaction_rule_observation(observation: dict) -> dict | None:
    context = observation.get("configured_transaction_rule_context")
    if not isinstance(context, dict):
        return None
    safe = {
        key: context[key][:500] if isinstance(context[key], str) else context[key]
        for key in ("status", "release_id", "reason", "historical_revision_warning")
        if isinstance(context.get(key), str)
    }
    case_scope = context.get("case_scope")
    if isinstance(case_scope, dict):
        safe["case_scope"] = {
            key: case_scope[key][:80]
            for key in ("store_id", "business_date")
            if isinstance(case_scope.get(key), str)
        }
    findings = []
    for finding in (
        context.get("findings", [])[:50] if isinstance(context.get("findings"), list) else []
    ):
        if not isinstance(finding, dict):
            continue
        safe_finding = {
            key: finding[key][:240] if isinstance(finding[key], str) else finding[key]
            for key in (
                "exception_source_record_id",
                "exception_type",
                "detection_origin",
                "detected_rule_id",
                "detected_rule_name",
                "current_rule_status",
            )
            if isinstance(finding.get(key), str)
        }
        rules = []
        for rule in (
            finding.get("current_rules", [])[:50]
            if isinstance(finding.get("current_rules"), list)
            else []
        ):
            if not isinstance(rule, dict):
                continue
            safe_rule = {
                key: rule[key][:240] if isinstance(rule[key], str) else rule[key]
                for key in (
                    "source_record_id",
                    "rule_id",
                    "name",
                    "error_code",
                    "record_type",
                    "match_mode",
                    "evaluation_scope",
                    "start_date",
                    "end_date",
                    "execution_order",
                    "stop_processing",
                    "owner",
                    "revision",
                    "enabled",
                    "status",
                )
                if isinstance(rule.get(key), (str, int, float, bool))
            }
            safe_rule["location_traits"] = (
                [
                    value[:120]
                    for value in rule.get("location_traits", [])[:50]
                    if isinstance(value, str)
                ]
                if isinstance(rule.get("location_traits"), list)
                else []
            )
            safe_rule["conditions"] = (
                [
                    {
                        key: condition[key][:240]
                        if isinstance(condition[key], str)
                        else condition[key]
                        for key in ("field", "operator", "value")
                        if isinstance(condition.get(key), (str, int, float, bool))
                    }
                    for condition in rule.get("conditions", [])[:50]
                    if isinstance(condition, dict)
                ]
                if isinstance(rule.get("conditions"), list)
                else []
            )
            rules.append(safe_rule)
        safe_finding["current_rules"] = rules
        findings.append(safe_finding)
    safe["findings"] = findings
    return safe


def _safe_tool_observation(tool: str, observation: dict) -> dict | None:
    if tool == "lookup_item_catalog":
        return _safe_product_catalog_observation(observation)
    if tool == "get_source_record":
        return _safe_product_source_observation(observation)
    if tool == "list_configured_transaction_rule_context":
        context = _safe_transaction_rule_observation(observation)
        return {"configured_transaction_rule_context": context} if context else None
    return None


def _safe_failure_summary(trace: dict) -> str:
    """Explain known agent failures without exposing raw exception text."""
    summary = trace.get("failure_summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()

    status = trace.get("api_error_status")
    if isinstance(status, int) and 100 <= status <= 599:
        if status in (401, 403):
            return "The agent service could not authorize this run. No finding was returned; check the agent connection or continue manual review."
        if status == 429:
            return "The agent service reached its request limit. No finding was returned; retry later or continue manual review."
        if status >= 500:
            return "The agent service returned an error. No finding was returned; retry when service recovers or continue manual review."

    error = trace.get("error")
    error = error if isinstance(error, str) else None
    terminal_reason = trace.get("terminal_reason")
    if error in {"TimeoutError", "TimeoutExpired"}:
        return "The investigation timed out before findings were returned. No cause was asserted; the current recommendation remains in effect. Retry or continue manual review."
    if terminal_reason == "max_turns" or trace.get("sdk_subtype") == "error_max_turns":
        return "The investigation reached its step limit before findings were submitted. No cause was asserted; the current recommendation remains in effect. Retry or continue manual review."
    if error == "SDK unavailable":
        return "The agent service was unavailable for this run. No finding was returned; retry when it is available or continue manual review."
    if error == "ResultError" or terminal_reason == "api_error":
        return "The agent run ended before it submitted findings. No cause was asserted; the current recommendation remains in effect. Retry or continue manual review."
    if error:
        return "The agent run stopped before findings were returned. No cause was asserted; the current recommendation remains in effect. Review the source records or retry."
    return ""


def _safe_provider_retries(trace: dict) -> list[dict]:
    retries = trace.get("provider_retries")
    if not isinstance(retries, list):
        return []
    safe = []
    for item in retries:
        if not isinstance(item, dict):
            continue
        turn, retry, wait = item.get("turn"), item.get("retry"), item.get("wait_seconds")
        if (
            not isinstance(turn, int)
            or isinstance(turn, bool)
            or turn < 1
            or not isinstance(retry, int)
            or isinstance(retry, bool)
            or retry != 1
            or item.get("reason") != "provider_rate_limit"
            or not isinstance(wait, (int, float))
            or isinstance(wait, bool)
            or not 0 <= wait <= 30
        ):
            continue
        safe.append(
            {
                "turn": turn,
                "retry": retry,
                "reason": "provider_rate_limit",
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


def specialist_activity(event: AuditEvent) -> dict | None:
    """Expose case-scoped agent activity without raw tool arguments."""
    state = event.after_state if isinstance(event.after_state, dict) else {}

    def strings(value) -> list[str]:
        return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []

    def string(value, default: str = "") -> str:
        return value if isinstance(value, str) else default

    if event.event_type == "SPECIALIST_ROUTING_PLAN":
        selected = state.get("selected")
        deferred = state.get("deferred_exception_types")
        deferred_reviews = state.get("deferred_specialist_reviews")
        return {
            "kind": "routing_plan",
            "selected": [
                {
                    "specialist": string(row.get("specialist"), "Unknown specialist"),
                    "exception_types": strings(row.get("exception_types")),
                    "status": string(row.get("status"), "Planned"),
                }
                for row in selected
                if isinstance(row, dict)
            ]
            if isinstance(selected, list)
            else [],
            "deferred_exception_types": strings(deferred),
            "deferred_specialist_reviews": [
                {
                    "specialist": string(row.get("specialist"), "Unknown specialist"),
                    "exception_types": strings(row.get("exception_types")),
                }
                for row in deferred_reviews
                if isinstance(row, dict)
            ]
            if isinstance(deferred_reviews, list)
            else [],
        }
    if event.event_type not in {
        "SPECIALIST_AGENT_RUN",
        "AGENT_RUN",
        "AGENT_EVIDENCE_FALLBACK",
    }:
        return None

    result = state.get("result")
    result = result if isinstance(result, dict) else {}
    hypotheses = result.get("hypotheses")
    trace = state.get("trace") if isinstance(state.get("trace"), dict) else state
    failure_summary = _safe_failure_summary(trace)
    provider_attempts = trace.get("provider_attempts")
    provider_attempts = provider_attempts if isinstance(provider_attempts, list) else []
    tool_calls = []
    if provider_attempts:
        for attempt in provider_attempts:
            if not isinstance(attempt, dict):
                continue
            attempt_trace = attempt.get("trace")
            if not isinstance(attempt_trace, dict):
                continue
            provider = attempt.get("provider")
            tool_calls.extend(
                {
                    **call,
                    **({"provider": provider} if isinstance(provider, str) else {}),
                }
                for call in (attempt_trace.get("tool_calls") or [])
                if isinstance(call, dict)
            )
    else:
        tool_calls = trace.get("tool_calls")
    from apps.agents.agent_tools import TOOL_SPECS, safe_tool_input_summary

    def input_summary(call):
        summary = call.get("input_summary")
        if not isinstance(summary, str) or not summary.strip():
            summary = safe_tool_input_summary(call["tool"], call.get("args"))
        return {"input_summary": summary} if summary else {}

    def attempt_summary(attempt):
        attempt_trace = attempt.get("trace")
        attempt_trace = attempt_trace if isinstance(attempt_trace, dict) else {}
        return {
            "provider": string(attempt.get("provider"), "Unknown provider"),
            "result_returned": bool(attempt.get("result_returned")),
            "tool_calls": len(
                [call for call in (attempt_trace.get("tool_calls") or []) if isinstance(call, dict)]
            ),
            **(
                {"failure_summary": string(attempt_trace["failure_summary"])}
                if attempt_trace.get("failure_summary")
                else {}
            ),
        }

    allowed_tools = {spec["name"] for spec in TOOL_SPECS}
    fallback = event.event_type == "AGENT_EVIDENCE_FALLBACK"
    tool_calls = tool_calls if isinstance(tool_calls, list) else []
    return {
        "kind": (
            "evidence_fallback"
            if fallback
            else "specialist_run"
            if event.event_type == "SPECIALIST_AGENT_RUN"
            else "agent_run"
        ),
        "specialist": string(state.get("specialist"), "Unknown specialist")
        if event.event_type == "SPECIALIST_AGENT_RUN"
        else "Evidence validation fallback"
        if fallback
        else "Investigation agent",
        "exception_types": strings(state.get("exception_types")),
        "status": string(state.get("status"), "Completed" if result else "No result returned"),
        "summary": string(state.get("summary")) if fallback else string(result.get("summary")),
        **({"failure_summary": failure_summary} if failure_summary else {}),
        **(
            {"provider_retries": _safe_provider_retries(trace)}
            if _safe_provider_retries(trace)
            else {}
        ),
        **(
            {
                "provider_attempts": [
                    attempt_summary(attempt)
                    for attempt in provider_attempts
                    if isinstance(attempt, dict)
                ]
            }
            if provider_attempts
            else {}
        ),
        "hypotheses": [
            {
                "cause": string(hypothesis.get("cause"), "Unknown cause"),
                "verdict": string(hypothesis.get("verdict"), "inconclusive"),
                "reasoning": string(hypothesis.get("reasoning")),
                "cited_ids": strings(hypothesis.get("cited_ids")),
                **(
                    {
                        "source_product_code": string(hypothesis.get("source_product_code")),
                        "normalized_product_code": string(
                            hypothesis.get("normalized_product_code")
                        ),
                    }
                    if hypothesis.get("cause")
                    == "POS source code differs from normalized Product code"
                    and isinstance(hypothesis.get("source_product_code"), str)
                    and isinstance(hypothesis.get("normalized_product_code"), str)
                    else {}
                ),
            }
            for hypothesis in hypotheses
            if isinstance(hypothesis, dict)
        ]
        if isinstance(hypotheses, list)
        else [],
        "contradictions": strings(result.get("contradictions")),
        "missing_evidence": strings(result.get("missing_evidence")),
        "steps": [
            call["tool"]
            for call in tool_calls
            if isinstance(call, dict) and call.get("tool") in allowed_tools
        ][:50],
        "step_statuses": [
            {
                "tool": call["tool"],
                **input_summary(call),
                **(
                    {"provider": string(call["provider"])}
                    if isinstance(call.get("provider"), str)
                    else {}
                ),
                "status": string(
                    call.get("status"), "failed" if call.get("error") else "completed"
                ),
                "records_returned": call.get("records_returned"),
                **({"truncated": True} if call.get("truncated") is True else {}),
                **(
                    {"observation": safe_observation}
                    if isinstance(call.get("observation"), dict)
                    and (
                        safe_observation := _safe_tool_observation(
                            call["tool"], call["observation"]
                        )
                    )
                    else {}
                ),
            }
            for call in tool_calls
            if isinstance(call, dict) and call.get("tool") in allowed_tools
        ][:50],
        "failed_steps": [
            call["tool"]
            for call in tool_calls
            if isinstance(call, dict)
            and call.get("tool") in allowed_tools
            and (call.get("error") or call.get("status") == "failed")
        ][:50],
    }


def case_action_detail(event: AuditEvent) -> dict | None:
    """Expose a small, safe explanation for deterministic agent actions."""
    if event.event_type != "DUPLICATE_SALE_EXCLUDED":
        return None
    state = event.after_state if isinstance(event.after_state, dict) else {}
    original_id = state.get("original_transaction_id")
    matched_fields = state.get("matched_fields")
    if (
        not isinstance(original_id, str)
        or not original_id.strip()
        or not isinstance(matched_fields, list)
        or not matched_fields
        or not all(isinstance(value, str) and value.strip() for value in matched_fields)
    ):
        return None
    return {
        "kind": "duplicate_exclusion",
        "excluded_transaction_id": event.object_id,
        "retained_transaction_id": original_id,
        "match_basis": matched_fields,
    }


@router.get("/api/cases/{case_id}/evidence")
async def case_evidence(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    response: Response = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_EVIDENCE_PAGE_SIZE)] = 100,
):
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    total = (
        await db.execute(
            select(func.count())
            .select_from(EvidenceSnapshot)
            .where(EvidenceSnapshot.case_id == case_id)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(EvidenceSnapshot)
                .where(EvidenceSnapshot.case_id == case_id)
                .order_by(EvidenceSnapshot.retrieved_at.desc(), EvidenceSnapshot.id.desc())
                .offset(skip)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
        response.headers["X-Has-More"] = str(skip + len(rows) < total).lower()
    return [
        {
            "id": row.id,
            "evidence_type": row.evidence_type,
            "status": row.evidence_status,
            "source_system": row.source_system,
            "retrieved_at": row.retrieved_at,
            "source_record_ids": (row.evidence_data or {}).get("source_record_ids", []),
            "source_details": (row.evidence_data or {}).get("source_details", []),
            "findings": (row.evidence_data or {}).get("findings", []),
            "reason": (row.evidence_data or {}).get("reason"),
            "reviewer_rationale": (
                (row.evidence_data or {}).get("rationale")
                if row.evidence_type == "Corrected detail recheck"
                else None
            ),
            "next_action": (row.evidence_data or {}).get("next_action"),
            "stale_reason": (row.evidence_data or {}).get("stale_reason"),
            "stale_at": (row.evidence_data or {}).get("stale_at"),
            "recheck_summary": corrected_detail_recheck_summary(row),
        }
        for row in rows
    ]


def corrected_detail_recheck_summary(row: EvidenceSnapshot) -> dict | None:
    """Expose only the safe outcome fields needed to explain a corrected-detail closure."""
    if row.evidence_type != "Corrected detail recheck":
        return None
    data = row.evidence_data if isinstance(row.evidence_data, dict) else {}
    count = data.get("transactions_checked")
    if (
        data.get("all_linked_transactions_passed") is not True
        or isinstance(count, bool)
        or not isinstance(count, int)
        or not 1 <= count <= 500
    ):
        return None
    result = {
        "all_linked_transactions_passed": True,
        "transactions_checked": count,
        "error_code": data.get("error_code") if isinstance(data.get("error_code"), str) else None,
        "store_day_audit_version": None,
        "product_codes_checked": [],
    }
    version = data.get("store_day_audit_version")
    if isinstance(version, int) and not isinstance(version, bool) and version > 0:
        result["store_day_audit_version"] = version
    codes = data.get("product_codes_checked")
    if isinstance(codes, list):
        result["product_codes_checked"] = sorted(
            {code.strip()[:100] for code in codes if isinstance(code, str) and code.strip()}
        )[:50]
    return result


@router.get("/api/cases/{case_id}/evidence-conflicts")
async def case_evidence_conflicts(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    conflicts = (
        (
            await db.execute(
                select(EvidenceConflict)
                .where(EvidenceConflict.case_id == case_id)
                .order_by(EvidenceConflict.created_at.desc(), EvidenceConflict.id.desc())
                .limit(MAX_CASE_HISTORY_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": row.id,
            "investigation_id": row.investigation_id,
            "requirement": row.requirement,
            "conflict_type": row.conflict_type,
            "cause": row.cause,
            "left_evidence": row.left_evidence,
            "right_evidence": row.right_evidence,
            "status": row.status,
            "selected_side": row.selected_side,
            "resolution_reason": row.resolution_reason,
            "resolved_by": row.resolved_by,
            "resolved_at": row.resolved_at,
            "created_at": row.created_at,
        }
        for row in conflicts
    ]


@router.post("/api/cases/{case_id}/evidence-conflicts/{conflict_id}/resolve")
async def resolve_case_evidence_conflict(
    case_id: str,
    conflict_id: str,
    body: EvidenceConflictResolve,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst")),
):
    case = await locked_scoped_case(db, case_id, user)
    conflict = (
        await db.execute(
            select(EvidenceConflict)
            .where(
                EvidenceConflict.id == conflict_id,
                EvidenceConflict.case_id == case_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if conflict is None:
        raise HTTPException(status_code=404, detail="Evidence conflict not found")
    if conflict.status != "Open":
        raise HTTPException(status_code=409, detail=f"Evidence conflict is {conflict.status}")
    evidence = conflict.left_evidence if body.side == "left" else conflict.right_evidence
    if not isinstance(evidence, dict) or not evidence.get("verdict"):
        raise HTTPException(status_code=409, detail="The selected evidence finding is unavailable")

    actor = user["user"] or "sales.auditor"
    conflict.status = "Resolved"
    conflict.selected_side = body.side
    conflict.resolution_reason = body.rationale
    conflict.resolved_by = actor
    conflict.resolved_at = utcnow()
    nimbus.audit(
        db,
        "CASE_EVIDENCE_CONFLICT_RESOLVED",
        case_id,
        "EvidenceConflict",
        conflict.id,
        f"{actor} resolved an evidence conflict by selecting the {body.side} finding",
        actor=actor,
        after={
            "conflict_id": conflict.id,
            "investigation_id": conflict.investigation_id,
            "cause": conflict.cause,
            "selected_side": body.side,
            "selected_verdict": evidence["verdict"],
            "rationale": body.rationale,
        },
    )
    open_conflicts = await db.scalar(
        select(func.count())
        .select_from(EvidenceConflict)
        .where(EvidenceConflict.case_id == case_id, EvidenceConflict.status == "Open")
    )
    if not open_conflicts and case.evidence_completeness == 100:
        case.investigation_status, case.status = "Ready for Decision", "In Review"
    await db.commit()
    return {
        "id": conflict.id,
        "status": conflict.status,
        "selected_side": conflict.selected_side,
        "investigation_status": case.investigation_status,
    }


@router.get("/api/cases/{case_id}/timeline")
async def case_timeline(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
    response: Response = None,
    before_seq: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_TIMELINE_PAGE_SIZE)] = DEFAULT_TIMELINE_PAGE_SIZE,
):
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    query = select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.seq.desc())
    if before_seq is not None:
        query = query.where(AuditEvent.seq < before_seq)
    rows = (await db.execute(query.limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    if response is not None:
        response.headers["X-Has-More"] = str(has_more).lower()
    return [
        {
            "id": row.id,
            "seq": row.seq,
            "investigation_id": (
                row.after_state.get("investigation_id")
                if isinstance(row.after_state, dict)
                else None
            ),
            "agent_run_id": (
                row.after_state.get("agent_run_id") if isinstance(row.after_state, dict) else None
            ),
            "event_type": row.event_type,
            "actor": row.actor,
            "description": row.action_description,
            "specialist_activity": specialist_activity(row),
            "action_detail": case_action_detail(row),
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/api/cases/{case_id}/collaboration")
async def case_collaboration(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    case = (
        await db.execute(
            scope.restrict(select(Case).where(Case.id == case_id), user, Case.store_id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    notes = (
        (
            await db.execute(
                select(CaseNote)
                .where(CaseNote.case_id == case_id)
                .order_by(CaseNote.created_at.desc(), CaseNote.id.desc())
                .limit(MAX_CASE_HISTORY_ITEMS + 1)
            )
        )
        .scalars()
        .all()
    )
    notes_truncated = len(notes) > MAX_CASE_HISTORY_ITEMS
    notes = notes[:MAX_CASE_HISTORY_ITEMS]
    requests = (
        (
            await db.execute(
                select(EvidenceRequest)
                .where(EvidenceRequest.case_id == case_id)
                .order_by(EvidenceRequest.created_at.desc(), EvidenceRequest.id.desc())
                .limit(MAX_CASE_HISTORY_ITEMS + 1)
            )
        )
        .scalars()
        .all()
    )
    requests_truncated = len(requests) > MAX_CASE_HISTORY_ITEMS
    requests = requests[:MAX_CASE_HISTORY_ITEMS]
    return {
        "notes": [
            {"id": n.id, "author": n.author, "body": n.body, "created_at": n.created_at}
            for n in notes
        ],
        "notes_truncated": notes_truncated,
        "evidence_requests_truncated": requests_truncated,
        "evidence_requests": [
            {
                "id": r.id,
                "requirement": r.requirement,
                "requested_from": r.requested_from,
                "requested_by": r.requested_by,
                "status": r.status,
                "created_at": r.created_at,
                "response": r.response,
                "reference": r.reference,
                "fulfilled_by": r.fulfilled_by,
                "fulfilled_at": r.fulfilled_at,
                "rejection_reason": r.rejection_reason,
                "override_reason": r.override_reason,
                "override_financial_impact": str(r.override_financial_impact)
                if r.override_financial_impact is not None
                else None,
                "override_requested_by": r.override_requested_by,
                "override_requested_at": r.override_requested_at,
                "override_approved_by": r.override_approved_by,
                "override_approved_at": r.override_approved_at,
            }
            for r in requests
        ],
    }


@router.post("/api/cases/{case_id}/notes")
async def add_case_note(
    case_id: str,
    body: CaseNoteCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    await locked_scoped_case(db, case_id, user)
    note = CaseNote(
        id=str(uuid.uuid4()),
        case_id=case_id,
        author=user["user"] or "ontology.user",
        body=body.body.strip(),
    )
    db.add(note)
    nimbus.audit(
        db, "CASE_NOTE_ADDED", case_id, "CaseNote", note.id, "Case note added", actor=note.author
    )
    await db.commit()
    return {"id": note.id, "author": note.author, "body": note.body, "created_at": note.created_at}


async def apply_evidence_override(db, case, req, actor):
    req.status, req.override_approved_by, req.override_approved_at = "Overridden", actor, utcnow()
    case.status, case.investigation_status = "Closed", "Evidence Overridden"
    for old in (
        (
            await db.execute(
                select(Recommendation).where(
                    Recommendation.case_id == case.id, Recommendation.status == "Proposed"
                )
            )
        )
        .scalars()
        .all()
    ):
        old.status = "Superseded"
    nimbus.audit(
        db,
        "EVIDENCE_OVERRIDE_APPROVED",
        case.id,
        "EvidenceRequest",
        req.id,
        f"Evidence gap overridden by {actor}: {req.override_reason}",
        actor=actor,
        after={"financial_impact": str(req.override_financial_impact)},
    )


@router.post("/api/cases/{case_id}/evidence-requests/{request_id}/override")
async def override_evidence_request(
    case_id: str,
    request_id: str,
    body: EvidenceOverride,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    case = await locked_scoped_case(db, case_id, user)
    req = (
        await db.execute(
            select(EvidenceRequest).where(
                EvidenceRequest.id == request_id, EvidenceRequest.case_id == case_id
            )
        )
    ).scalar_one_or_none()
    if not req or not case or req.status not in ("Open", "Rejected"):
        raise HTTPException(status_code=409, detail="Open or rejected evidence request not found")
    if case.status in {"Resolving", "Pending Validation", "Closed"}:
        raise HTTPException(
            status_code=409, detail=f"Evidence override is not allowed while case is {case.status}"
        )
    if not body.rationale.strip() or body.financial_impact < 0:
        raise HTTPException(
            status_code=422, detail="A rationale and non-negative financial impact are required"
        )
    actor = user["user"] or "ontology.user"
    (
        req.override_reason,
        req.override_financial_impact,
        req.override_requested_by,
        req.override_requested_at,
    ) = body.rationale.strip(), body.financial_impact, actor, utcnow()
    limits = nimbus.policy_limits()
    if body.financial_impact > limits.autonomy_limit or (
        body.financial_impact > 0 and case.currency != limits.limit_currency
    ):
        req.status = "Override Pending"
        nimbus.audit(
            db,
            "EVIDENCE_OVERRIDE_REQUESTED",
            case_id,
            "EvidenceRequest",
            req.id,
            "Evidence override awaiting second Finance approver",
            actor=actor,
        )
        await db.commit()
        return {"id": req.id, "status": req.status, "requires_second_approver": True}
    await apply_evidence_override(db, case, req, actor)
    await db.commit()
    return {"id": req.id, "status": req.status, "requires_second_approver": False}


@router.post("/api/cases/{case_id}/evidence-requests/{request_id}/override/approve")
async def approve_evidence_override(
    case_id: str,
    request_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    case = await locked_scoped_case(db, case_id, user)
    req = (
        await db.execute(
            select(EvidenceRequest).where(
                EvidenceRequest.id == request_id, EvidenceRequest.case_id == case_id
            )
        )
    ).scalar_one_or_none()
    actor = user["user"] or "ontology.user"
    if not req or not case or req.status != "Override Pending":
        raise HTTPException(status_code=409, detail="Pending evidence override not found")
    if case.status in {"Resolving", "Pending Validation", "Closed"}:
        raise HTTPException(
            status_code=409, detail=f"Evidence override is not allowed while case is {case.status}"
        )
    if req.override_requested_by == actor:
        raise HTTPException(status_code=403, detail="A different Finance approver is required")
    await apply_evidence_override(db, case, req, actor)
    await db.commit()
    return {"id": req.id, "status": req.status}


from apps.cases.lineage_routes import case_reconciliation as case_reconciliation
