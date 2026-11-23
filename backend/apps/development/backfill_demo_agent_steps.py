"""Backfill read-only evidence checks where a demo agent returned no structured finding."""

import asyncio
import uuid

from database import async_session
from integrations.ontology.nimbus import audit
from integrations.ontology.ontology_integration import integration
from sqlalchemy import select

from apps.agents import agent_settings
from apps.agents.investigation_service import run_evidence_fallback
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cases.models import Exception as AuditException
from apps.development.export_demo_activity import main as export_activity


def _tool_calls(event: AuditEvent) -> list[dict]:
    state = event.after_state if isinstance(event.after_state, dict) else {}
    trace = state.get("trace") if isinstance(state.get("trace"), dict) else state
    calls = trace.get("tool_calls")
    return [call for call in calls if isinstance(call, dict)] if isinstance(calls, list) else []


def _has_structured_result(event: AuditEvent) -> bool:
    state = event.after_state if isinstance(event.after_state, dict) else {}
    trace = state.get("trace") if isinstance(state.get("trace"), dict) else state
    result = state.get("result", trace.get("result", state.get("structured_result")))
    return isinstance(result, dict) and bool(result)


def _call_outcome_complete(call: dict) -> bool:
    status = str(call.get("status") or "").lower()
    count = call.get("records_returned")
    outcome_recorded = status in {"failed", "not_applicable"} or (
        type(count) is int and count >= 0
    )
    input_recorded = isinstance(call.get("args"), dict) or bool(call.get("input_summary"))
    return input_recorded and outcome_recorded


def _fallback_trace_complete(event: AuditEvent) -> bool:
    state = event.after_state if isinstance(event.after_state, dict) else {}
    calls = _tool_calls(event)
    if not calls:
        return "no configured evidence tools" in str(state.get("status", "")).lower()
    return all(_call_outcome_complete(call) for call in calls)


def _needs_trace_enrichment(events: list[AuditEvent]) -> bool:
    """Add a real read-only fallback when saved demo tool outcomes are incomplete."""
    fallbacks = [event for event in events if event.event_type == "AGENT_EVIDENCE_FALLBACK"]
    if fallbacks and _fallback_trace_complete(fallbacks[-1]):
        return False
    calls = [
        call
        for event in events
        for call in _tool_calls(event)
        if isinstance(call.get("tool"), str)
    ]
    return bool(calls) and any(not _call_outcome_complete(call) for call in calls)


def _needs_product_table_recheck(
    events: list[AuditEvent], exception_types: set[str]
) -> bool:
    fallbacks = [event for event in events if event.event_type == "AGENT_EVIDENCE_FALLBACK"]
    requires_product_check = any(
        any(term in exception_type.upper() for term in ("SKU", "ITEM", "PRODUCT"))
        for exception_type in exception_types
    )
    if not fallbacks or not requires_product_check:
        return False
    state = fallbacks[-1].after_state if isinstance(fallbacks[-1].after_state, dict) else {}
    catalog_calls = [
        call for call in _tool_calls(fallbacks[-1]) if call.get("tool") == "lookup_item_catalog"
    ]
    if not catalog_calls:
        return True
    catalog_was_not_applicable = all(
        str(call.get("status") or "").lower() == "not_applicable" for call in catalog_calls
    )
    if catalog_was_not_applicable:
        return False
    has_observation = any(isinstance(call.get("observation"), dict) for call in catalog_calls)
    summary = state.get("summary")
    return not has_observation or "No cause finding was made." not in str(summary or "")


def _needs_evidence_fallback(
    events: list[AuditEvent], exception_types: set[str] | None = None
) -> bool:
    if _needs_product_table_recheck(events, exception_types or set()):
        return True
    if _needs_trace_enrichment(events):
        return True
    if any(event.event_type == "AGENT_EVIDENCE_FALLBACK" for event in events):
        return False
    has_calls = any(_tool_calls(event) for event in events)
    has_result = any(_has_structured_result(event) for event in events)
    return not has_calls or not has_result


def _fallback_summary(
    events: list[AuditEvent],
    *,
    product_table_recheck: bool = False,
    trace_enrichment: bool = False,
) -> str:
    if product_table_recheck:
        return (
            "No cause finding was made. The Product lookup below shows current status, setup "
            "timing, and whether effective-date history is available. The case's existing "
            "recommendation and required human decision remain authoritative."
        )
    if trace_enrichment:
        return (
            "A saved demo run omitted one or more lookup inputs or result counts. This read-only, "
            "case-scoped evidence pass recorded safe input summaries and current lookup outcomes; "
            "it made no new cause "
            "finding. The case's existing deterministic recommendation and required human decision "
            "remain authoritative."
        )
    has_calls = any(_tool_calls(event) for event in events)
    reason = (
        "Model tool calls were recorded, but no structured finding was returned"
        if has_calls
        else "No model agent returned tool steps"
    )
    return (
        f"{reason} for this case. The evidence-validation fallback ran the listed read-only, case-scoped "
        "lookups; it made no cause finding. The case's existing deterministic recommendation and required "
        "human decision remain authoritative."
    )


async def main():
    added = 0
    await integration.refresh()
    async with async_session() as db:
        config = await agent_settings.load(db)
        cases = (
            (
                await db.execute(
                    select(Case)
                    .where(
                        Case.case_number.like("DEMO-SC-%"),
                        select(AuditEvent.id)
                        .where(
                            AuditEvent.case_id == Case.id,
                            AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
                            AuditEvent.actor == "demo.seed",
                        )
                        .exists(),
                    )
                    .order_by(Case.case_number)
                )
            )
            .scalars()
            .all()
        )
        for case in cases:
            events = (
                (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.case_id == case.id,
                            AuditEvent.event_type.in_(
                                (
                                    "AGENT_RUN",
                                    "SPECIALIST_AGENT_RUN",
                                    "AGENT_EVIDENCE_FALLBACK",
                                )
                            ),
                        )
                        .order_by(AuditEvent.seq, AuditEvent.created_at, AuditEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            exceptions = (
                (await db.execute(select(AuditException).where(AuditException.case_id == case.id)))
                .scalars()
                .all()
            )
            exception_types = {str(item.exception_type).upper() for item in exceptions}
            product_table_recheck = _needs_product_table_recheck(events, exception_types)
            if not _needs_evidence_fallback(events, exception_types):
                continue
            trace_enrichment = _needs_trace_enrichment(events) and not product_table_recheck
            steps = await run_evidence_fallback(db, case, exceptions, enabled_tools=config["tools"])
            description = (
                "Read-only Product table lookup reran after the earlier evidence fallback omitted product data"
                if product_table_recheck
                else "Read-only case-scoped evidence pass recorded missing lookup outcomes"
                if trace_enrichment
                else "Read-only evidence validation fallback ran because the agent returned no structured finding"
            )
            audit(
                db,
                "AGENT_EVIDENCE_FALLBACK",
                case.id,
                "Case",
                case.id,
                description,
                actor="evidence-validation-fallback",
                after={
                    "exception_types": sorted(exception_types),
                    "status": "Completed" if steps else "No configured evidence tools available",
                    "summary": _fallback_summary(
                        events,
                        product_table_recheck=product_table_recheck,
                        trace_enrichment=trace_enrichment,
                    ),
                    "trace": {"tool_calls": steps},
                    "fallback_run_id": str(uuid.uuid4()),
                },
            )
            await db.commit()
            added += 1
            print(f"BACKFILLED {case.case_number} {len(steps)} checks", flush=True)
    await export_activity()
    print(f"Backfilled {added} demo cases with evidence validation steps.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
