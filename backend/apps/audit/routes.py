"""Audit trail: search, integrity verification and export. The trail itself is append-only and hash-chained in the database."""

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import String, cast, func, literal_column, not_, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.audit.schemas import AuditEventSchema
from apps.csv_export import csv_row
from apps.search import contains_literal
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/audit")
MAX_EXPORT_EVENTS = 100000
EXPORT_PAGE_SIZE = 500
MAX_EVENT_TYPE_FILTERS = 50
ACTIVITY_ACTOR_GROUPS = {
    "reconciliation": ("reconciliation-engine",),
    "investigation": ("investigation-agent",),
    "assistant": ("nimbus-assistant",),
    "specialists": ("specialist:",),
    "policy": ("policy-engine",),
    "orchestrator": ("orchestrator", "specialist-orchestrator"),
    "resolution": ("resolution-agent",),
    "validation": ("validation-agent", "evidence-validation-fallback"),
    "store-days": ("store-day-agent",),
    "connectors": (
        "batch-scheduler",
        "shopify-connector",
        "shopify-webhook",
        "export-service",
    ),
}
ACTIVITY_ALERT_MARKERS = (
    "FAIL",
    "ERROR",
    "REJECT",
    "BREACH",
    "QUARANTIN",
    "UNAVAILABLE",
    "TIMED OUT",
    "TIMEOUT",
)

VERIFY_SQL = text("""
    WITH chain AS (
        SELECT seq, hash, prev_hash, lag(hash) OVER (ORDER BY seq) AS exp_prev,
               audit_event_hash(lag(hash) OVER (ORDER BY seq), a) AS exp_hash
        FROM audit_events a)
    SELECT count(*) AS checked,
           count(*) FILTER (WHERE hash IS DISTINCT FROM exp_hash OR prev_hash IS DISTINCT FROM exp_prev) AS bad,
           min(seq) FILTER (WHERE hash IS DISTINCT FROM exp_hash OR prev_hash IS DISTINCT FROM exp_prev) AS first_bad,
           (SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1) AS head,
           (SELECT max(seq) FROM audit_events) AS head_seq
    FROM chain
""")


def event(e: AuditEvent) -> dict:
    return {
        "seq": e.seq,
        "id": e.id,
        "created_at": e.created_at,
        "event_type": e.event_type,
        "actor": e.actor,
        "object_type": e.object_type,
        "object_id": e.object_id,
        "case_id": e.case_id,
        "description": e.action_description,
        "before": e.before_state,
        "after": e.after_state,
        "prev_hash": e.prev_hash,
        "hash": e.hash,
    }


def activity_event(e: AuditEvent) -> dict:
    """Return agent activity with safe, reviewable tool outcomes (never raw tool args)."""
    record = event(e)
    state = record.get("after")
    if not isinstance(state, dict) or e.event_type not in {
        "AGENT_RUN",
        "SPECIALIST_AGENT_RUN",
        "AGENT_EVIDENCE_FALLBACK",
    }:
        return record
    trace = state.get("trace") if isinstance(state.get("trace"), dict) else state
    calls = trace.get("tool_calls", [])
    if not isinstance(calls, list):
        calls = []
    safe_calls = []
    allowed_filters = {
        "source_system",
        "transaction_type",
        "reconciliation_status",
        "event_type",
        "register_id",
        "term",
        "section",
    }
    for call in calls[:50]:
        if not isinstance(call, dict) or not isinstance(call.get("tool"), str):
            continue
        summary = call.get("input_summary")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        if not (isinstance(summary, str) and summary.strip()):
            parts = []
            for key, value in args.items():
                if key not in allowed_filters or value is None:
                    continue
                if isinstance(value, list):
                    value = f"{len(value)} values"
                elif not isinstance(value, (str, int, float, bool)):
                    continue
                parts.append(f"{key.replace('_', ' ').capitalize()}: {str(value)[:80]}")
            summary = " · ".join(parts) or (
                "Case scoped; identifiers kept private" if args else None
            )
        safe_calls.append(
            {
                "tool": call["tool"],
                "input_summary": summary,
                "status": call.get("status") or ("failed" if call.get("error") else "completed"),
                "records_returned": call.get("records_returned"),
                "truncated": call.get("truncated") is True,
            }
        )
    result = state.get("result") if isinstance(state.get("result"), dict) else {}
    metadata = {}
    failure_code = trace.get("failure_code")
    if failure_code in {
        "timeout",
        "provider_auth",
        "provider_rate_limit",
        "provider_unavailable",
        "turn_limit",
        "provider_request",
        "provider_error",
        "runtime_error",
    }:
        metadata["failure_code"] = failure_code
    failure_summary = trace.get("failure_summary")
    if isinstance(failure_summary, str) and failure_summary.strip():
        metadata["failure_summary"] = failure_summary.strip()[:500]
    for key in ("model", "via"):
        value = state.get(key)
        if isinstance(value, str) and value.strip():
            metadata[key] = value.strip()[:120]
    for key in ("input_tokens", "output_tokens"):
        value = state.get(key)
        if isinstance(value, int) and value >= 0:
            metadata[key] = value
    cost = state.get("cost_usd")
    if isinstance(cost, (int, float)) and cost >= 0:
        metadata["cost_usd"] = cost
    record["after"] = {
        "kind": "evidence_fallback" if e.event_type == "AGENT_EVIDENCE_FALLBACK" else "agent_run",
        "summary": state.get("summary") or result.get("summary"),
        **metadata,
        "tool_calls": safe_calls,
        "result": {
            "summary": result.get("summary"),
            "hypotheses": result.get("hypotheses", []),
            "rejected_citations": result.get("rejected_citations", []),
        }
        if result
        else None,
    }
    return record


async def export_event_pages(db: AsyncSession, conds: list, head_seq: int):
    """Fetch keyset pages and release the database connection between client writes."""
    last_seq = 0
    while True:
        rows = (
            (
                await db.execute(
                    select(AuditEvent)
                    .where(*conds, AuditEvent.seq > last_seq, AuditEvent.seq <= head_seq)
                    .order_by(AuditEvent.seq)
                    .limit(EXPORT_PAGE_SIZE)
                )
            )
            .scalars()
            .all()
        )
        records = [event(row) for row in rows]
        if rows:
            last_seq = rows[-1].seq
        await db.commit()
        if not records:
            return
        yield records


async def prepare_export(db: AsyncSession, conds: list, format: str) -> tuple[int, str | None, int]:
    """Validate format and pin the bounded export to the current audit-chain head."""
    if format not in {"csv", "json"}:
        raise HTTPException(status_code=422, detail="format must be csv or json")
    head_event = (
        await db.execute(
            select(AuditEvent.seq, AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)
        )
    ).first()
    head_seq, head_hash = head_event if head_event else (0, None)
    count = (
        await db.execute(
            select(func.count()).select_from(AuditEvent).where(*conds, AuditEvent.seq <= head_seq)
        )
    ).scalar() or 0
    if count > MAX_EXPORT_EVENTS:
        raise HTTPException(
            status_code=413,
            detail=f"Export exceeds {MAX_EXPORT_EVENTS} events; narrow the filters",
        )
    await db.commit()
    return head_seq, head_hash, count


async def generate_csv(db: AsyncSession, conds: list, head_seq: int):
    """Stream a stable audit export as CSV pages."""
    columns = [
        "seq",
        "created_at",
        "event_type",
        "actor",
        "object_type",
        "object_id",
        "case_id",
        "description",
        "prev_hash",
        "hash",
    ]
    yield csv_row(columns)
    async for records in export_event_pages(db, conds, head_seq):
        for record in records:
            yield csv_row(record[column] for column in columns)


async def generate_json(
    db: AsyncSession, conds: list, head_seq: int, head_hash: str | None, count: int
):
    """Stream JSON metadata and paginated audit records without buffering the full export."""
    exported_at = datetime.now(UTC)
    yield json.dumps(
        {"exported_at": exported_at, "head_hash": head_hash, "count": count}, default=str
    )[:-1]
    yield ',"events":['
    first = True
    async for records in export_event_pages(db, conds, head_seq):
        for record in records:
            if not first:
                yield ","
            yield json.dumps(record, default=str)
            first = False
    yield "]}"


def export_response(
    db: AsyncSession, conds: list, format: str, head_seq: int, head_hash: str | None, count: int
) -> StreamingResponse:
    """Build a streaming response for the requested audit export format."""
    is_json = format == "json"
    generator = (
        generate_json(db, conds, head_seq, head_hash, count)
        if is_json
        else generate_csv(db, conds, head_seq)
    )
    filename = "audit-trail.json" if is_json else "audit-trail.csv"
    media_type = "application/json" if is_json else "text/csv"
    return StreamingResponse(
        generator,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("", response_model=list[AuditEventSchema])
async def list_recent_events(
    case_id: Annotated[str | None, Query(max_length=36)] = None,
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Compatibility endpoint for the dashboard's latest-event view."""
    query = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit)
    if case_id:
        query = query.where(AuditEvent.case_id == case_id)
    rows = (await db.execute(query)).scalars().all()
    return rows


@router.get("/recent")
async def recent_events(
    limit: int = Query(200, ge=1, le=500),
    before_seq: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Return a bounded newest-first page without scanning the full audit trail for counts."""
    query = select(AuditEvent)
    if before_seq is not None:
        query = query.where(AuditEvent.seq < before_seq)
    rows = list(
        (await db.execute(query.order_by(AuditEvent.seq.desc()).limit(limit + 1))).scalars().all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [event(row) for row in rows],
        "has_more": has_more,
        "next_before_seq": rows[-1].seq if has_more and rows else None,
    }


def conditions(event_type, actor, case_id, date_from, date_to, q):
    conds = []
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not be after date_to")
    if event_type:
        event_types = list(dict.fromkeys(value.strip() for value in event_type.split(",")))
        if len(event_types) > MAX_EVENT_TYPE_FILTERS or any(
            not value or len(value) > 100 for value in event_types
        ):
            raise HTTPException(
                status_code=422,
                detail="event_type must contain at most 50 non-empty values of 100 characters or fewer",
            )
        conds.append(AuditEvent.event_type.in_(event_types))
    if actor:
        conds.append(contains_literal(AuditEvent.actor, actor))
    if case_id:
        conds.append(AuditEvent.case_id == case_id)
    if date_from:
        conds.append(AuditEvent.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        if date_to == date.max:
            conds.append(AuditEvent.created_at <= datetime.max.replace(tzinfo=UTC))
        else:
            conds.append(
                AuditEvent.created_at
                < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
            )
    if q:
        conds.append(contains_literal(AuditEvent.action_description, q))
    return conds


def _activity_json_path(db: AsyncSession, path: tuple[str, ...]):
    if db.get_bind().dialect.name == "postgresql":
        value = cast(AuditEvent.after_state, JSONB)
        for key in path[:-1]:
            value = value.op("->", return_type=JSONB)(literal_column(f"'{key}'"))
        return value.op("->", return_type=JSONB)(literal_column(f"'{path[-1]}'"))
    return func.json_extract(AuditEvent.after_state, f"$.{'.'.join(path)}")


def _activity_json_text(db: AsyncSession, path: tuple[str, ...]):
    if db.get_bind().dialect.name == "postgresql":
        value = cast(AuditEvent.after_state, JSONB)
        for key in path[:-1]:
            value = value.op("->", return_type=JSONB)(literal_column(f"'{key}'"))
        return value.op("->>", return_type=String)(literal_column(f"'{path[-1]}'"))
    return func.json_extract(AuditEvent.after_state, f"$.{'.'.join(path)}")


def _activity_failure_conditions(db: AsyncSession) -> list:
    conditions = []
    for key in ("failure_code", "failure_summary"):
        conditions.extend(
            _activity_json_text(db, path).is_not(None)
            for path in ((key,), ("trace", key))
        )

    for path in (("tool_calls",), ("trace", "tool_calls")):
        if db.get_bind().dialect.name == "postgresql":
            calls = func.jsonb_array_elements(_activity_json_path(db, path)).table_valued(
                "value"
            )
            status = calls.c.value.op("->>", return_type=String)(literal_column("'status'"))
            error = calls.c.value.op("->>", return_type=String)(literal_column("'error'"))
        else:
            calls = func.json_each(
                AuditEvent.after_state, f"$.{'.'.join(path)}"
            ).table_valued("key", "value")
            status = func.json_extract(calls.c.value, "$.status")
            error = func.json_extract(calls.c.value, "$.error")
        conditions.append(
            select(1)
            .select_from(calls)
            .where(or_(func.lower(status) == "failed", error.is_not(None)))
            .exists()
        )

    for path in (("result", "rejected_citations"), ("trace", "result", "rejected_citations")):
        if db.get_bind().dialect.name == "postgresql":
            conditions.append(func.jsonb_array_length(_activity_json_path(db, path)) > 0)
        else:
            conditions.append(
                func.coalesce(
                    func.json_array_length(AuditEvent.after_state, f"$.{'.'.join(path)}"), 0
                )
                > 0
            )
    return conditions


def activity_conditions(
    agent: str, q: str | None, alerts_only: bool, db: AsyncSession | None = None
) -> list:
    conds = []
    if agent == "people":
        automated = [
            AuditEvent.actor.like(f"{prefix}%")
            for prefixes in ACTIVITY_ACTOR_GROUPS.values()
            for prefix in prefixes
        ]
        conds.extend((AuditEvent.actor != "system", not_(or_(*automated))))
    elif agent != "all":
        conds.append(
            or_(*(AuditEvent.actor.like(f"{prefix}%") for prefix in ACTIVITY_ACTOR_GROUPS[agent]))
        )
    if q:
        conds.append(
            or_(
                contains_literal(AuditEvent.actor, q),
                contains_literal(AuditEvent.event_type, q),
                contains_literal(AuditEvent.action_description, q),
            )
        )
    if alerts_only:
        conds.append(
            or_(
                *(AuditEvent.event_type.ilike(f"%{marker}%") for marker in ACTIVITY_ALERT_MARKERS),
                *(AuditEvent.action_description.ilike(f"%{marker}%") for marker in ACTIVITY_ALERT_MARKERS),
                *(_activity_failure_conditions(db) if db is not None else []),
            )
        )
    return conds


@router.get("/activity/page")
async def page_activity(
    agent: Literal[
        "all",
        "reconciliation",
        "investigation",
        "specialists",
        "policy",
        "orchestrator",
        "resolution",
        "validation",
        "connectors",
        "people",
    ] = "all",
    q: Annotated[str | None, Query(max_length=500)] = None,
    alerts_only: bool = False,
    limit: int = Query(200, ge=1, le=500),
    before_seq: int | None = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Browse Agent Activity with the same filters as its full audit export."""
    conds = activity_conditions(agent, q, alerts_only, db)
    if before_seq is not None:
        conds.append(AuditEvent.seq < before_seq)
    rows = list(
        (
            await db.execute(
                select(AuditEvent).where(*conds).order_by(AuditEvent.seq.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [activity_event(row) for row in rows],
        "has_more": has_more,
        "next_before_seq": rows[-1].seq if has_more and rows else None,
    }


@router.get("/page")
async def page(
    event_type: Annotated[str | None, Query(max_length=5100)] = None,
    actor: Annotated[str | None, Query(max_length=255)] = None,
    case_id: Annotated[str | None, Query(max_length=36)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: Annotated[str | None, Query(max_length=500)] = None,
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    conds = conditions(event_type, actor, case_id, date_from, date_to, q)
    total = (
        await db.execute(select(func.count()).select_from(AuditEvent).where(*conds))
    ).scalar() or 0
    rows = (
        (
            await db.execute(
                select(AuditEvent)
                .where(*conds)
                .order_by(AuditEvent.seq.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    types = (
        (await db.execute(select(AuditEvent.event_type).distinct().order_by(AuditEvent.event_type)))
        .scalars()
        .all()
    )
    return {
        "items": [event(e) for e in rows],
        "total": total,
        "page": page,
        "pages": max(1, -(-total // page_size)),
        "event_types": types,
    }


@router.get("/verify")
async def verify(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("finance", "it"))
):
    checked, bad, first_bad, head, head_seq = (await db.execute(VERIFY_SQL)).one()
    return {
        "checked": checked,
        "intact": bad == 0,
        "broken_events": bad,
        "first_broken_seq": first_bad,
        "head_hash": head,
        "head_seq": head_seq,
        "verified_at": datetime.now(UTC),
        "note": "Record the head hash with an external system (for example the ERP or a ledger) to detect wholesale replacement of the trail.",
    }


@router.get("/export")
async def export(
    format: str = "csv",
    event_type: Annotated[str | None, Query(max_length=5100)] = None,
    actor: Annotated[str | None, Query(max_length=255)] = None,
    case_id: Annotated[str | None, Query(max_length=36)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: Annotated[str | None, Query(max_length=500)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    conds = conditions(event_type, actor, case_id, date_from, date_to, q)
    head_seq, head_hash, count = await prepare_export(db, conds, format)
    return export_response(db, conds, format, head_seq, head_hash, count)


@router.get("/activity/export")
async def export_activity(
    agent: Literal[
        "all",
        "reconciliation",
        "investigation",
        "specialists",
        "policy",
        "orchestrator",
        "resolution",
        "validation",
        "connectors",
        "people",
    ] = "all",
    q: Annotated[str | None, Query(max_length=500)] = None,
    alerts_only: bool = False,
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("finance", "it")),
):
    """Export the complete Agent Activity filter result, pinned to the audit-chain head."""
    conds = activity_conditions(agent, q, alerts_only)
    head_seq, head_hash, count = await prepare_export(db, conds, "csv")
    return export_response(db, conds, "csv", head_seq, head_hash, count)
