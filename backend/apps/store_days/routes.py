"""Store-day lifecycle and versioned sales-audit totals."""

import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import islice
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from integrations.ontology.nimbus import audit
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import Case, EvidenceRequest, ExceptionTransaction
from apps.cases.models import Exception as ExceptionRow
from apps.cash.models import ACHAdjustment, CashControl, CashDeposit
from apps.controls.foundation.models import FoundationReference
from apps.csv_export import csv_row
from apps.ingest import reconciliation
from apps.ingest.audit_rules import first_failing_stop_rule_key
from apps.ingest.manifests import iter_manifests, validate_business_date
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.ingest.sequence import find_gaps, find_sequences, missing_numbers
from apps.ingest.shopify.day_totals import RECORD_PREFIX as SHOPIFY_DAY_TOTAL_PREFIX
from apps.search import contains_literal
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days import variances
from apps.store_days.automation import store_has_earlier_unclosed_day
from apps.store_days.closures import (
    ClosureRequestBody,
    ClosureReviewBody,
    ReopenRequest,
    close_store_day,
    reject_store_day_closure,
    reopen_store_day,
    request_store_day_closure,
)
from apps.store_days.freshness import lock_configuration, lock_store_day_identity
from apps.store_days.models import AuditTotal, StoreDay, StoreDayClosureRequest
from apps.store_days.periods import latest_close, reopen_guards
from apps.store_days.readiness import (
    case_blocks_close,
    data_quality,
    late_stores,
    open_case_counts,
    operational_close_holding_back,
    readiness,
)
from apps.store_days.rule_evaluation import (
    add_configured_totals,
    evaluate_configured_rules,
    prepare_rule_evaluation,
    raise_first_rule_error,
)
from apps.store_days.service import (
    OPTIONAL_COMPARISON_TOTALS,
    REQUIRED_COMPARISON_TOTALS,
    comparison_blockers,
    get_day,
    store_day_view,
    total_view,
)
from apps.totals.calculation import calculate_store_day, effective_definitions, effective_level
from apps.totals.currency import single_currency
from apps.totals.models import AuditTotalDefinition, SalesAuditErrorDefinition
from apps.totals.over_short import TOTAL_NAME as OVER_SHORT_TOTAL
from apps.totals.over_short import calculate as calculate_over_short
from apps.totals.over_short import missing_accounted_for
from apps.transactions.models import CanonicalTransaction

router = APIRouter(prefix="/api/store-days", tags=["Store days"])
MAX_STORE_DAY_EXPORT = 50_000
STORE_DAY_EXPORT_CHUNK = 250
MAX_STORE_DAY_HISTORY_ITEMS = 200
MAX_STORE_DAY_ERROR_EXPORT = 50_000
STORE_DAY_HISTORY_PAGE_SIZE = 100
STORE_DAY_AGENT_ACTIVITY_LIMIT = 200


def store_day_agent_activity(events: list[AuditEvent]) -> tuple[list[dict], bool]:
    """Project persisted Store Day automation events into reviewer-readable steps."""
    steps: list[dict] = []
    truncated = len(events) > STORE_DAY_AGENT_ACTIVITY_LIMIT
    for event in reversed(events[:STORE_DAY_AGENT_ACTIVITY_LIMIT]):
        state = event.after_state or {}
        common = {
            "event_type": event.event_type,
            "actor": event.actor,
            "occurred_at": event.created_at,
            "audit_version": state.get("audit_version"),
            "reason": None,
            "source_boundary": None,
            "rule_name": None,
            "total_name": None,
            "comparison": None,
            "threshold": None,
            "threshold_currency": None,
            "dimensions": [],
        }
        if event.event_type == "STORE_DAY_OPENED":
            steps.append(
                {
                    **common,
                    "id": event.id,
                    "step": "Store Day opened",
                    "outcome": "Opened",
                    "reason": state.get("trigger"),
                }
            )
        elif event.event_type == "STORE_DAY_RETOTALED":
            steps.append(
                {
                    **common,
                    "id": event.id,
                    "step": "Totals recalculated",
                    "outcome": "Recalculated",
                    "reason": state.get("reason"),
                }
            )
        elif event.event_type == "STORE_DAY_RULE_EVALUATION":
            results = state.get("rule_results") or []
            if not results:
                steps.append(
                    {
                        **common,
                        "id": event.id,
                        "step": "Audit rules evaluated",
                        "outcome": "No configured rules",
                    }
                )
            for index, result in enumerate(results):
                dimensions = result.get("dimensions") or []
                steps.append(
                    {
                        **common,
                        "id": f"{event.id}:{result.get('rule_id', index)}",
                        "step": f"Audit rule: {result.get('name') or 'Unnamed rule'}",
                        "outcome": result.get("status", "Not evaluated"),
                        "reason": result.get("reason"),
                        "rule_name": result.get("name"),
                        "total_name": result.get("total_name"),
                        "comparison": result.get("comparison"),
                        "threshold": result.get("threshold"),
                        "threshold_currency": result.get("threshold_currency"),
                        "dimensions": [
                            {
                                "dimension": dimension.get("dimension"),
                                "observed": dimension.get("observed"),
                                "breached": bool(dimension.get("breached")),
                            }
                            for dimension in dimensions
                        ],
                    }
                )
        elif event.event_type == "STORE_DAY_CLOSED":
            steps.append(
                {
                    **common,
                    "id": event.id,
                    "step": "Operational close",
                    "outcome": "Closed",
                    "source_boundary": state.get("source_boundary"),
                }
            )
        elif event.event_type == "STORE_DAY_AGENT_REVIEW_REQUIRED":
            outcome = {
                "source_boundary_pending": "Awaiting source boundary",
                "automatic_close_disabled": "Awaiting Finance",
                "person_reopened_day": "Left under human control",
                "totals_not_ready": "Waiting for current totals",
                "earlier_store_day_open": "Earlier Store Day open",
                "readiness_incomplete": "Readiness incomplete",
            }.get(state.get("reason_code"), "Review required")
            steps.append(
                {
                    **common,
                    "id": event.id,
                    "step": "Agent review",
                    "outcome": outcome,
                    "reason": state.get("reason"),
                    "source_boundary": state.get("source_boundary"),
                }
            )
    return steps, truncated


def comparison_status(
    calculated_present: bool,
    declared_present: bool,
    calculated_amount: Decimal,
    declared_amount: Decimal,
) -> str:
    if not calculated_present and not declared_present:
        return "MISSING_BOTH"
    if not calculated_present:
        return "MISSING_CALCULATED"
    if not declared_present:
        return "MISSING_DECLARED"
    return "MATCHED" if calculated_amount == declared_amount else "VALUE_MISMATCH"


__all__ = [
    "ClosureRequestBody",
    "ClosureReviewBody",
    "ReopenRequest",
    "close_store_day",
    "reject_store_day_closure",
    "reopen_store_day",
    "request_store_day_closure",
    "reconciliation",
]


class OpenStoreDayBody(BaseModel):
    store_id: str = Field(min_length=1, max_length=50)
    business_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class DeleteStoreDayBody(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    confirmation: str = Field(min_length=1, max_length=120)


class RetotalStoreDayBody(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/{store_id}/{business_date}/delete")
async def delete_empty_store_day(
    store_id: str,
    business_date: str,
    body: DeleteStoreDayBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
):
    """Remove an accidental empty day placeholder while retaining its audit event."""
    if scope.scoped(user):
        raise HTTPException(status_code=403, detail="Removing a Store Day requires full access")
    if body.confirmation != f"{store_id}/{business_date}":
        raise HTTPException(status_code=422, detail="Store Day confirmation does not match")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required")

    await lock_configuration(db)
    await lock_store_day_identity(db, store_id, business_date)
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status not in {"Open", "Auditing", "Reopened"} or day.audit_version != 0:
        raise HTTPException(
            status_code=409,
            detail="Only an unclosed Store Day with no calculated totals can be removed",
        )

    blockers = []
    checks = (
        (
            "transactions",
            CanonicalTransaction.store_id == store_id,
            CanonicalTransaction.business_date == business_date,
        ),
        (
            "register events",
            RegisterEvent.store_id == store_id,
            RegisterEvent.business_date == business_date,
        ),
        ("cases", Case.store_id == store_id, Case.business_date == business_date),
        (
            "cash controls",
            CashControl.store_id == store_id,
            CashControl.business_date == business_date,
        ),
        (
            "cash deposits",
            CashDeposit.store_id == store_id,
            CashDeposit.business_date == business_date,
        ),
        (
            "ACH adjustments",
            ACHAdjustment.record_type == "Store",
            ACHAdjustment.store_id == store_id,
            ACHAdjustment.business_date == business_date,
        ),
    )
    for label, *conditions in checks:
        model = {
            "transactions": CanonicalTransaction,
            "register events": RegisterEvent,
            "cases": Case,
            "cash controls": CashControl,
            "cash deposits": CashDeposit,
            "ACH adjustments": ACHAdjustment,
        }[label]
        count = await db.scalar(select(func.count()).select_from(model).where(*conditions))
        if count:
            blockers.append(f"{count} {label}")

    day_start = datetime.combine(date.fromisoformat(business_date), time.min, tzinfo=UTC)
    source_control_rows = await db.execute(
        select(SourceRecord.source_system, SourceRecord.payload).where(
            or_(
                SourceRecord.source_system.in_(("POSControl", "OMSControl")),
                and_(
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.source_record_id.like(f"{SHOPIFY_DAY_TOTAL_PREFIX}-%"),
                ),
            ),
            SourceRecord.status.in_(("Archived", "Processed", "Superseded")),
            SourceRecord.source_event_time >= day_start,
            SourceRecord.source_event_time < day_start + timedelta(days=1),
        )
    )
    source_controls = 0
    for source, payload in source_control_rows:
        try:
            record = json.loads(payload)
        except (ValueError, TypeError):
            continue
        if not isinstance(record, dict):
            continue
        if (
            record.get("store_id") != store_id
            or str(record.get("business_date", ""))[:10] != business_date
        ):
            continue
        if source in {"POSControl", "OMSControl"} or record.get("record_type") == "DayTotal":
            source_controls += 1
    if source_controls:
        blockers.append(f"{source_controls} source control record(s)")

    dependent_checks = (
        ("calculated totals", AuditTotal),
        ("closure requests", StoreDayClosureRequest),
        ("variance explanations", variances.VarianceExplanation),
    )
    for label, model in dependent_checks:
        count = await db.scalar(
            select(func.count()).select_from(model).where(model.store_day_id == day.id)
        )
        if count:
            blockers.append(f"{count} {label}")
    if blockers:
        raise HTTPException(
            status_code=409,
            detail="This Store Day contains business or audit records and cannot be removed: "
            + ", ".join(blockers),
        )

    day_id = day.id
    before = {"store_id": day.store_id, "business_date": day.business_date, "status": day.status}
    audit(
        db,
        "STORE_DAY_DELETED",
        None,
        "StoreDay",
        day_id,
        f"Empty Store Day {store_id}/{business_date} removed: {reason}",
        actor=user.get("user") or "ontology.user",
        after={"before": before, "deleted": True, "reason": reason},
    )
    await db.delete(day)
    await db.commit()
    return {"deleted": True, "store_id": store_id, "business_date": business_date}


async def open_store_day_record(
    db: AsyncSession, store_id: str, business_date: str, actor: str
) -> StoreDay:
    """Create the controlled audit unit for one store and business date. Does not commit.

    The store-day agent opens days as data arrives; this is the manual path for a day it has not
    reached. Re-total then calculates against it.
    """
    await lock_configuration(db)
    store_id = store_id.strip()
    if not store_id or len(store_id) > 50:
        raise HTTPException(
            status_code=422, detail="store_id must contain 1 to 50 non-whitespace characters"
        )
    try:
        validate_business_date(business_date)
        date = datetime.fromisoformat(business_date).date()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if date > datetime.now(UTC).date():
        raise HTTPException(
            status_code=422, detail="A Store Day cannot be opened for a future date"
        )
    await lock_store_day_identity(db, store_id, business_date)
    known = (
        await db.execute(
            select(FoundationReference.id)
            .where(
                FoundationReference.category == "Store",
                FoundationReference.code == store_id,
                FoundationReference.active.is_(True),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if not known:
        known = (
            await db.execute(
                select(CanonicalTransaction.id)
                .where(CanonicalTransaction.store_id == store_id)
                .limit(1)
            )
        ).scalar_one_or_none()
    if not known:
        raise HTTPException(
            status_code=422, detail=f"Unknown store {store_id}. Add it to the store master first."
        )
    earlier = await store_has_earlier_unclosed_day(db, store_id, business_date)
    if earlier:
        earlier_date, earlier_status = earlier
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot open {business_date}: earlier store day {earlier_date} "
                f"is still {earlier_status} while store days are worked in order"
            ),
        )
    if (
        await db.execute(
            select(StoreDay.id).where(
                StoreDay.store_id == store_id, StoreDay.business_date == business_date
            )
        )
    ).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="That Store Day is already open")
    day = StoreDay(
        id=str(uuid.uuid4()), store_id=store_id, business_date=business_date, status="Open"
    )
    db.add(day)
    audit(
        db,
        "STORE_DAY_OPENED",
        None,
        "StoreDay",
        day.id,
        f"Store day {store_id}/{business_date} opened",
        actor=actor,
    )
    await db.flush()
    return day


@router.post("")
async def open_store_day(
    body: OpenStoreDayBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "analyst")),
):
    day = await open_store_day_record(
        db, body.store_id, body.business_date, user["user"] or "ontology.user"
    )
    await db.commit()
    await db.refresh(day)
    return store_day_view(day)


def day_filters(store_id, status, date_from, date_to, q, stale=None) -> list:
    """Filters shared by the list and its summary, so the counts always match the rows."""
    filters = []
    for value in (date_from, date_to):
        if value:
            try:
                validate_business_date(value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
    if store_id:
        filters.append(StoreDay.store_id == store_id)
    if status:
        filters.append(StoreDay.status == status)
    if date_from:
        filters.append(StoreDay.business_date >= date_from)
    if date_to:
        filters.append(StoreDay.business_date <= date_to)
    if q and q.strip():
        filters.append(contains_literal(StoreDay.store_id, q))
    if stale is not None:
        filters.append(StoreDay.totals_stale.is_(stale))
    return filters


MAX_READINESS_FILTER_SCAN = 100_000
READINESS_FILTER_CHUNK = 250


def readiness_matches(
    view: dict,
    data_status: str | None,
    audit_status: str | None,
    overall_status: str | None,
    source_status: str | None = None,
) -> bool:
    legacy_source_status = (
        data_status
        if data_status
        in {"Complete", "Incomplete", "Not reconciled", "No control total", "No data"}
        else None
    )
    return (
        (
            data_status is None
            or (
                view["ingest"]["state"] == legacy_source_status
                if legacy_source_status
                else view["data_status"] == data_status
            )
        )
        and (source_status is None or view["ingest"]["state"] == source_status)
        and (audit_status is None or view["audit"]["audit_status"] == audit_status)
        and (overall_status is None or view["audit"]["overall_status"] == overall_status)
    )


async def iter_readiness_filtered_days(
    db: AsyncSession, base, data_status, audit_status, overall_status, source_status=None
):
    """Yield matching days in list order; only used when a derived readiness filter is active."""
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    if total > MAX_READINESS_FILTER_SCAN:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Readiness filtering would scan {total:,} store days; limit is "
                f"{MAX_READINESS_FILTER_SCAN:,}. Narrow the date, store, or search filters."
            ),
        )
    for offset in range(0, total, READINESS_FILTER_CHUNK):
        query = (
            base.order_by(StoreDay.business_date.desc(), StoreDay.store_id)
            .offset(offset)
            .limit(READINESS_FILTER_CHUNK)
        )
        days = (await db.execute(query)).scalars().all()
        views = await readiness(db, days)
        for day in days:
            view = views[day.id]
            if readiness_matches(view, data_status, audit_status, overall_status, source_status):
                yield day, view


def readiness_csv_row(day: StoreDay, view: dict) -> str:
    ingest, audit_view, export_view = view["ingest"], view["audit"], view["export"]
    return csv_row(
        (
            day.store_id,
            day.business_date,
            day.status,
            view["data_status"],
            ingest["state"],
            ingest["detail"],
            ingest["transactions"],
            ingest["day_close"]["state"],
            audit_view["audit_status"],
            audit_view["detail"],
            audit_view["open_cases"],
            audit_view["unexplained_variances"],
            audit_view["missing_transactions"],
            day.audit_version,
            str(view["ready_to_close"]).lower(),
            export_view["state"],
            export_view["records"],
            export_view["pending"],
            str(day.totals_stale).lower(),
            day.closed_at,
            day.closed_by,
        )
    )


@router.get("")
async def list_store_days(
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    status: Annotated[str | None, Query(max_length=32)] = None,
    data_status: Annotated[
        Literal[
            "Ready for Import",
            "Loading",
            "Partially Loaded",
            "Fully Loaded",
            "Purged",
            "Complete",
            "Incomplete",
            "Not reconciled",
            "No control total",
            "No data",
        ]
        | None,
        Query(),
    ] = None,
    source_status: Annotated[
        Literal["Complete", "Incomplete", "Not reconciled", "No control total", "No data"] | None,
        Query(),
    ] = None,
    audit_status: Annotated[
        Literal[
            "Unaudited",
            "Re-Totalling/Auditing Required",
            "Store Errors Pending",
            "HQ Errors Pending",
            "Totaled",
            "Audited",
        ]
        | None,
        Query(),
    ] = None,
    overall_status: Annotated[
        Literal["Sales Audit in Progress", "Sales Audit Complete"] | None, Query()
    ] = None,
    date_from: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    date_to: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    q: Annotated[str | None, Query(max_length=50)] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    response: Response = None,
    format: Literal["json", "csv"] = "json",
):
    """One page of store days, newest first. The filters run in the database, not the browser.

    There is no total: counting every store day is a scan. ``X-Has-More`` says whether another page
    follows, and ``/summary`` gives exact counts by status for the same filters.
    """
    filters = day_filters(store_id, status, date_from, date_to, q)
    base = scope.restrict(select(StoreDay).where(*filters), user, StoreDay.store_id)
    readiness_filter = (
        data_status is not None
        or source_status is not None
        or audit_status is not None
        or overall_status is not None
    )
    if format == "csv":
        total = (
            sum(
                1
                async for _day, _view in iter_readiness_filtered_days(
                    db, base, data_status, audit_status, overall_status, source_status
                )
            )
            if readiness_filter
            else (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        )
        if total > MAX_STORE_DAY_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Export contains {total:,} store days; limit is {MAX_STORE_DAY_EXPORT:,}. "
                    "Narrow the filters."
                ),
            )
        columns = (
            "store_id",
            "business_date",
            "lifecycle_status",
            "data_status",
            "source_reconciliation_status",
            "data_detail",
            "transaction_count",
            "day_close_status",
            "audit_status",
            "audit_detail",
            "open_cases",
            "unexplained_variances",
            "missing_transaction_numbers",
            "audit_version",
            "operational_close_ready",
            "export_status",
            "export_records",
            "export_pending",
            "totals_stale",
            "closed_at",
            "closed_by",
        )

        async def generate():
            yield csv_row(columns)
            if readiness_filter:
                async for day, view in iter_readiness_filtered_days(
                    db, base, data_status, audit_status, overall_status, source_status
                ):
                    yield readiness_csv_row(day, view)
                return
            for offset in range(0, total, STORE_DAY_EXPORT_CHUNK):
                query = (
                    base.order_by(StoreDay.business_date.desc(), StoreDay.store_id)
                    .offset(offset)
                    .limit(STORE_DAY_EXPORT_CHUNK)
                )
                days = (await db.execute(query)).scalars().all()
                views = await readiness(db, days)
                for day in days:
                    view = views[day.id]
                    yield readiness_csv_row(day, view)

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="store-days.csv"'},
        )

    if readiness_filter:
        start = (page - 1) * limit
        found = []
        async for day, view in iter_readiness_filtered_days(
            db, base, data_status, audit_status, overall_status, source_status
        ):
            if len(found) < start:
                continue
            found.append((day, view))
            if len(found) >= limit + 1:
                break
        filtered_rows = found[:limit]
        rows = [day for day, _view in filtered_rows]
        filtered_views = {day.id: view for day, view in filtered_rows}
        has_more = len(found) > limit
    else:
        query = (
            base.order_by(StoreDay.business_date.desc(), StoreDay.store_id)
            .offset((page - 1) * limit)
            .limit(limit + 1)
        )
        found = list((await db.execute(query)).scalars().all())
        rows = found[:limit]
        has_more = len(found) > limit
        filtered_views = {}
    if response is not None:
        response.headers["X-Has-More"] = "true" if has_more else "false"
    views = filtered_views or await readiness(db, rows)
    return [{**store_day_view(row), "readiness": views[row.id]} for row in rows]


@router.get("/summary")
async def store_day_summary(
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    date_from: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    date_to: Annotated[str | None, Query(min_length=10, max_length=10)] = None,
    q: Annotated[str | None, Query(max_length=50)] = None,
    data_status: Annotated[
        Literal[
            "Ready for Import",
            "Loading",
            "Partially Loaded",
            "Fully Loaded",
            "Purged",
            "Complete",
            "Incomplete",
            "Not reconciled",
            "No control total",
            "No data",
        ]
        | None,
        Query(),
    ] = None,
    source_status: Annotated[
        Literal["Complete", "Incomplete", "Not reconciled", "No control total", "No data"] | None,
        Query(),
    ] = None,
    audit_status: Annotated[
        Literal[
            "Unaudited",
            "Re-Totalling/Auditing Required",
            "Store Errors Pending",
            "HQ Errors Pending",
            "Totaled",
            "Audited",
        ]
        | None,
        Query(),
    ] = None,
    overall_status: Annotated[
        Literal["Sales Audit in Progress", "Sales Audit Complete"] | None, Query()
    ] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Exact counts for the same filters as the list: by lifecycle status, and totals out of date."""
    base = day_filters(store_id, None, date_from, date_to, q)
    if (
        data_status is not None
        or source_status is not None
        or audit_status is not None
        or overall_status is not None
    ):
        query = scope.restrict(select(StoreDay).where(*base), user, StoreDay.store_id)
        by_status: dict[str, int] = {}
        total = stale = 0
        async for day, _view in iter_readiness_filtered_days(
            db, query, data_status, audit_status, overall_status, source_status
        ):
            total += 1
            by_status[day.status] = by_status.get(day.status, 0) + 1
            stale += int(day.totals_stale)
        return {
            "total": total,
            "by_status": by_status,
            "totals_stale": stale,
        }
    by_status = (
        await db.execute(
            scope.restrict(
                select(StoreDay.status, func.count()).where(*base).group_by(StoreDay.status),
                user,
                StoreDay.store_id,
            )
        )
    ).all()
    stale = (
        await db.execute(
            scope.restrict(
                select(func.count())
                .select_from(StoreDay)
                .where(*base, StoreDay.totals_stale.is_(True)),
                user,
                StoreDay.store_id,
            )
        )
    ).scalar_one()
    counts = {status: count for status, count in by_status}
    return {
        "total": sum(counts.values()),
        "by_status": counts,
        "totals_stale": stale,
    }


@router.get("/status-history")
async def store_day_status_history_overview(
    business_date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Aggregate seven days of open Store Day status for the current user's store scope."""
    today = datetime.now(UTC).date()
    try:
        end_day = validate_business_date(business_date or (today - timedelta(days=1)).isoformat())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    end_date = date.fromisoformat(end_day)
    start_day = (end_date - timedelta(days=6)).isoformat()
    base = scope.restrict(
        select(StoreDay).where(
            StoreDay.status != "Closed",
            StoreDay.business_date >= start_day,
            StoreDay.business_date <= end_day,
        ),
        user,
        StoreDay.store_id,
    )
    grouped: dict[str, dict[str, int]] = {}
    async for day, view in iter_readiness_filtered_days(db, base, None, None, None):
        counts = grouped.setdefault(
            day.business_date,
            {
                "open_days": 0,
                "not_audited_days": 0,
                "not_loaded_days": 0,
                "partially_loaded_days": 0,
            },
        )
        counts["open_days"] += 1
        counts["not_audited_days"] += int(view["audit"]["audit_status"] != "Audited")
        counts["not_loaded_days"] += int(view["data_status"] == "Ready for Import")
        counts["partially_loaded_days"] += int(view["data_status"] == "Partially Loaded")
    # Keep every date in the seven-day window. The Oracle report is a daily trend;
    # omitting zero-open days would make gaps look like missing report data.
    items = []
    for offset in range(7):
        day = (end_date - timedelta(days=6 - offset)).isoformat()
        items.append(
            {
                "business_date": day,
                **grouped.get(
                    day,
                    {
                        "open_days": 0,
                        "not_audited_days": 0,
                        "not_loaded_days": 0,
                        "partially_loaded_days": 0,
                    },
                ),
            }
        )
    return {
        "start_date": start_day,
        "end_date": end_day,
        "items": items,
        "open_days": sum(item["open_days"] for item in items),
        "not_audited_days": sum(item["not_audited_days"] for item in items),
        "not_loaded_days": sum(item["not_loaded_days"] for item in items),
        "partially_loaded_days": sum(item["partially_loaded_days"] for item in items),
    }


async def close_summary(db: AsyncSession, user: dict, business_date: str, expected: int) -> dict:
    """How one business date's store days stand: closed by the agent, by a person, or still open."""
    from apps.store_days.automation import AGENT

    automatic = case((StoreDay.closed_by == AGENT, 1), else_=0)
    closed = (StoreDay.status == "Closed").label(
        "closed"
    )  # group by the label: two bound copies break GROUP BY
    rows = await db.execute(
        scope.restrict(
            select(closed, func.sum(automatic), func.count())
            .where(StoreDay.business_date == business_date)
            .group_by(closed),
            user,
            StoreDay.store_id,
        )
    )
    summary = {"closed_automatically": 0, "closed_by_person": 0, "open": 0}
    for closed, by_agent, count in rows:
        if closed:
            summary["closed_automatically"] += by_agent or 0
            summary["closed_by_person"] += count - (by_agent or 0)
        else:
            summary["open"] += count
    summary["not_opened"] = max(0, expected - sum(summary.values()))
    return summary


@router.get("/attention")
async def store_days_needing_attention(
    business_date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    stuck_after_days: Annotated[int, Query(ge=1, le=90)] = 3,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    late_page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    late_page_size: Annotated[int, Query(ge=10, le=500)] = 100,
    format: Literal["json", "csv"] = "json",
    queue: Literal["late", "stuck"] = "late",
):
    """Late stores for one business date (a page of them), and open days that have stopped moving."""
    today = datetime.now(UTC).date()
    try:
        expected_date = validate_business_date(
            business_date or (today - timedelta(days=1)).isoformat()
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if format == "csv" and queue == "late":
        _expected_stores, late_rows = await late_stores(db, user, expected_date)
        if len(late_rows) > MAX_STORE_DAY_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Export contains {len(late_rows):,} late stores; "
                    f"limit is {MAX_STORE_DAY_EXPORT:,}. Use a narrower store access scope."
                ),
            )
        columns = (
            "store_id",
            "business_date",
            "store_day_open",
            "data_status",
            "transaction_count",
            "detail",
        )

        async def generate_late():
            yield csv_row(columns)
            for row in late_rows:
                yield csv_row(
                    (
                        row["store_id"],
                        row["business_date"],
                        str(row["store_day_open"]).lower(),
                        row["state"],
                        row["transactions"],
                        row["detail"],
                    )
                )

        return StreamingResponse(
            generate_late(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="store-days-late.csv"'},
        )

    if format == "csv" and queue == "stuck":
        cutoff = (today - timedelta(days=stuck_after_days)).isoformat()
        stuck_query = scope.restrict(
            select(StoreDay).where(
                StoreDay.status != "Closed",
                StoreDay.business_date <= cutoff,
            ),
            user,
            StoreDay.store_id,
        )
        total = (
            await db.execute(select(func.count()).select_from(stuck_query.subquery()))
        ).scalar_one()
        if total > MAX_STORE_DAY_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Export contains {total:,} stuck store days; "
                    f"limit is {MAX_STORE_DAY_EXPORT:,}. Increase the day threshold."
                ),
            )
        columns = (
            "store_id",
            "business_date",
            "lifecycle_status",
            "days_open",
            "holding_back",
            "data_status",
            "data_detail",
            "transaction_count",
            "audit_status",
            "audit_detail",
            "open_cases",
            "unexplained_variances",
            "missing_transaction_numbers",
            "audit_version",
            "export_status",
            "export_pending",
        )

        async def generate_stuck():
            yield csv_row(columns)
            for offset in range(0, total, STORE_DAY_EXPORT_CHUNK):
                days = (
                    (
                        await db.execute(
                            stuck_query.order_by(StoreDay.business_date, StoreDay.store_id)
                            .offset(offset)
                            .limit(STORE_DAY_EXPORT_CHUNK)
                        )
                    )
                    .scalars()
                    .all()
                )
                views = await readiness(db, days)
                for day in days:
                    view = views[day.id]
                    audit_view = view["audit"]
                    reasons = operational_close_holding_back(view) or [
                        "Operationally ready for Store Day Agent close"
                        if view["ready_to_close"]
                        else f"Status {day.status}"
                    ]
                    yield csv_row(
                        (
                            day.store_id,
                            day.business_date,
                            day.status,
                            (today - datetime.fromisoformat(day.business_date).date()).days,
                            " · ".join(reasons),
                            view["ingest"]["state"],
                            view["ingest"]["detail"],
                            view["ingest"]["transactions"],
                            audit_view["audit_status"],
                            audit_view["detail"],
                            audit_view["open_cases"],
                            audit_view["unexplained_variances"],
                            audit_view["missing_transactions"],
                            day.audit_version,
                            view["export"]["state"],
                            view["export"]["pending"],
                        )
                    )

        return StreamingResponse(
            generate_stuck(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="store-days-stuck.csv"'},
        )

    expected_stores, late = await late_stores(db, user, expected_date)

    cutoff = (today - timedelta(days=stuck_after_days)).isoformat()
    candidates = (
        (
            await db.execute(
                scope.restrict(
                    select(StoreDay).where(
                        StoreDay.status != "Closed", StoreDay.business_date <= cutoff
                    ),
                    user,
                    StoreDay.store_id,
                )
                .order_by(StoreDay.business_date, StoreDay.store_id)
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    truncated = len(candidates) > limit
    candidates = list(candidates[:limit])
    views = await readiness(db, candidates)
    stuck = []
    for day in candidates:
        view = views[day.id]
        reasons = operational_close_holding_back(view) or [
            "Operationally ready for Store Day Agent close"
            if view["ready_to_close"]
            else f"Status {day.status}"
        ]
        stuck.append(
            {
                **store_day_view(day),
                "days_open": (today - datetime.fromisoformat(day.business_date).date()).days,
                "readiness": view,
                "holding_back": reasons,
            }
        )
    return {
        "business_date": expected_date,
        "expected_stores": expected_stores,
        "close_summary": await close_summary(db, user, expected_date, expected_stores),
        "late_stores": late[(late_page - 1) * late_page_size : late_page * late_page_size],
        "late_total": len(late),
        "late_page": late_page,
        "late_page_size": late_page_size,
        "stuck_after_days": stuck_after_days,
        "stuck_store_days": stuck,
        "stuck_truncated": truncated,
    }


@router.get("/stores")
async def store_selector(
    db: AsyncSession = Depends(get_db), user: dict = Depends(require_role("finance", "it"))
):
    stores = union(
        select(CanonicalTransaction.store_id.label("store_id")).where(
            CanonicalTransaction.store_id.is_not(None),
        ),
        select(StoreDay.store_id.label("store_id")).where(StoreDay.store_id.is_not(None)),
    ).subquery()
    query = scope.restrict(select(stores.c.store_id), user, stores.c.store_id)
    return (await db.execute(query.order_by(stores.c.store_id))).scalars().all()


BRIEF_ITEMS = 5


@router.get("/{store_id}/{business_date}/brief")
async def store_day_brief(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """What an open row of the list needs to show: what holds the day back, without loading it all.

    Small and bounded however busy the day was: a few variances, a few cases, and counts.
    """
    scope.require_store(user, store_id)
    day = await get_day(db, store_id, business_date)
    current = (
        AuditTotal.store_day_id == day.id,
        AuditTotal.audit_version == day.audit_version,
    )
    varying = (
        (
            await db.execute(
                select(AuditTotal)
                .where(
                    *current,
                    AuditTotal.variance_amount.is_not(None),
                    AuditTotal.variance_amount != 0,
                )
                .order_by(func.abs(AuditTotal.variance_amount).desc(), AuditTotal.id)
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    evaluations = await variances.evaluate(db, day, list(varying))
    unresolved = [t for t in varying if not evaluations[t.id]["resolved"]]
    comparison = (
        (
            await db.execute(
                select(AuditTotal).where(
                    *current,
                    AuditTotal.level == "Store",
                    AuditTotal.total_name.in_(
                        REQUIRED_COMPARISON_TOTALS | OPTIONAL_COMPARISON_TOTALS
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    comparison_evaluations = await variances.evaluate(db, day, list(comparison))
    # Only cases that hold the day back count, as in the list; an informational case does not
    open_cases = (await open_case_counts(db, [(store_id, business_date)])).get(
        (store_id, business_date), 0
    )
    top_cases = (
        (
            await db.execute(
                select(Case)
                .where(
                    Case.store_id == store_id,
                    Case.business_date == business_date,
                    Case.status != "Closed",
                )
                .order_by(Case.total_exposure.desc(), Case.case_number)
                .limit(BRIEF_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    blockers = ([f"{open_cases} open case(s)"] if open_cases else []) + comparison_blockers(
        day, list(comparison), set(variances.unresolved(comparison_evaluations))
    )
    gaps = await find_gaps(db, business_date, store_id=store_id)
    return {
        "store_day": store_day_view(day),
        "readiness": (await readiness(db, [day], {(store_id, business_date): open_cases}))[day.id],
        "blockers": blockers,
        "variances": {
            "with_variance": len(varying),
            "unexplained": len(unresolved),
            "top_unexplained": [
                {
                    "name": t.total_name,
                    "level": t.level,
                    "dimension": t.dimension_key,
                    "rollup_key": t.rollup_key,
                    "variance": t.variance_amount,
                    "currency": t.currency,
                    "outcome": evaluations[t.id]["outcome"],
                }
                for t in unresolved[:BRIEF_ITEMS]
            ],
        },
        "cases": {
            "open": open_cases,
            "top": [
                {
                    "id": c.id,
                    "case_number": c.case_number,
                    "case_type": c.case_type,
                    "status": c.status,
                    "exposure": c.total_exposure,
                    "currency": c.currency,
                }
                for c in top_cases
            ],
        },
        "registers_with_gaps": len(gaps.get((store_id, business_date), {})),
    }


@router.get("/{store_id}/{business_date}/sequence-gaps")
async def store_day_sequence_gaps(
    store_id: str,
    business_date: str,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 100,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Return a bounded page of missing transaction numbers for one store day."""
    scope.require_store(user, store_id)
    day = await get_day(db, store_id, business_date)
    observed_sequences = (await find_sequences(db, business_date, store_id=store_id)).get(
        (store_id, business_date), {}
    )
    gaps = {
        register: missing
        for register, numbers in observed_sequences.items()
        if (missing := missing_numbers(numbers))
    }
    decisions = (
        (
            await db.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.object_type == "RegisterSequenceGap",
                    AuditEvent.object_id == day.id,
                    AuditEvent.event_type.in_(
                        ["REGISTER_SEQUENCE_GAP_DISMISSED", "REGISTER_SEQUENCE_GAP_RESTORED"]
                    ),
                )
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            )
        )
        .scalars()
        .all()
    )
    latest_decisions = {}
    for event in decisions:
        state = event.after_state or {}
        key = (state.get("register_id"), state.get("transaction_number"))
        if key[0] and key[1] is not None:
            latest_decisions.setdefault(key, event)
    dismissed = {
        key: event
        for key, event in latest_decisions.items()
        if event.event_type == "REGISTER_SEQUENCE_GAP_DISMISSED"
    }
    active_counts = {
        register: sum((register, number) not in dismissed for number in numbers)
        for register, numbers in gaps.items()
    }
    total = sum(len(numbers) for numbers in gaps.values())
    ordered = (
        (register, number, dismissed.get((register, number)))
        for register, numbers in sorted(gaps.items())
        for number in numbers
    )
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    selected = list(islice(ordered, start, start + page_size))
    registers: dict[str, dict] = {}
    for register, number, decision in selected:
        group = registers.setdefault(
            register,
            {
                "register_id": register,
                "missing": [],
                "count": active_counts[register],
                "dismissed": [],
            },
        )
        if decision is None:
            group["missing"].append(number)
        else:
            group["dismissed"].append(
                {
                    "number": number,
                    "reason": (decision.after_state or {}).get("reason"),
                    "actor": decision.actor,
                    "decided_at": decision.created_at,
                }
            )
    return {
        "store_id": store_id,
        "business_date": business_date,
        "summary": {
            "active_gaps": sum(active_counts.values()),
            "dismissed_gaps": total - sum(active_counts.values()),
            "total_gaps": total,
            "observed_registers": len(observed_sequences),
            "observed_numbers": sum(len(numbers) for numbers in observed_sequences.values()),
            "checked_registers": sum(len(numbers) >= 2 for numbers in observed_sequences.values()),
            "uncheckable_registers": sum(
                len(numbers) < 2 for numbers in observed_sequences.values()
            ),
        },
        "registers": [registers[key] for key in sorted(registers)],
        "pagination": {"page": page, "page_size": page_size, "total": total, "pages": pages},
    }


async def _intraday_audit_available(db: AsyncSession, day) -> bool:
    from apps.jobs import store_day_jobs

    return await store_day_jobs.jobs_pipeline(db) and await store_day_jobs.is_open_trickle_day(
        db, day.store_id, day.business_date
    )


@router.get("/{store_id}/{business_date}")
async def get_store_day(
    store_id: str,
    business_date: str,
    version: Annotated[int | None, Query(ge=1)] = None,
    history_page: Annotated[int, Query(ge=1, le=10000)] = 1,
    history_page_size: Annotated[int, Query(ge=1, le=STORE_DAY_HISTORY_PAGE_SIZE)] = 100,
    history_q: Annotated[str | None, Query(max_length=200)] = None,
    history_event_type: Annotated[str | None, Query(max_length=100)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    scope.require_store(user, store_id)
    day = await get_day(db, store_id, business_date)
    selected_version = version if version is not None else day.audit_version
    totals = (
        (
            await db.execute(
                select(AuditTotal)
                .where(
                    AuditTotal.store_day_id == day.id, AuditTotal.audit_version == selected_version
                )
                .order_by(
                    AuditTotal.level,
                    AuditTotal.total_name,
                    AuditTotal.dimension_key,
                    AuditTotal.rollup_key,
                )
            )
        )
        .scalars()
        .all()
    )
    total_definition_ids = {total.definition_id for total in totals if total.definition_id}
    total_definitions = (
        {
            definition.id: definition
            for definition in (
                await db.execute(
                    select(AuditTotalDefinition).where(
                        AuditTotalDefinition.id.in_(total_definition_ids)
                    )
                )
            )
            .scalars()
            .all()
        }
        if total_definition_ids
        else {}
    )
    versions = (
        (
            await db.execute(
                select(AuditTotal.audit_version)
                .where(AuditTotal.store_day_id == day.id)
                .distinct()
                .order_by(AuditTotal.audit_version.desc())
                .limit(MAX_STORE_DAY_HISTORY_ITEMS + 1)
            )
        )
        .scalars()
        .all()
    )
    versions_truncated = len(versions) > MAX_STORE_DAY_HISTORY_ITEMS
    versions = versions[:MAX_STORE_DAY_HISTORY_ITEMS]
    case_query = select(Case).where(Case.store_id == store_id, Case.business_date == business_date)
    case_counts = (
        await db.execute(
            select(
                func.count(Case.id),
                func.coalesce(
                    func.sum(
                        case((and_(Case.status != "Closed", case_blocks_close()), 1), else_=0)
                    ),
                    0,
                ),
            ).where(Case.store_id == store_id, Case.business_date == business_date)
        )
    ).one()
    # Only cases that hold the day back count, as in the list
    case_count, open_case_count = case_counts
    cases = (
        (
            await db.execute(
                case_query.order_by(Case.created_at.desc(), Case.id.desc()).limit(
                    MAX_STORE_DAY_HISTORY_ITEMS + 1
                )
            )
        )
        .scalars()
        .all()
    )
    cases_truncated = len(cases) > MAX_STORE_DAY_HISTORY_ITEMS
    cases = cases[:MAX_STORE_DAY_HISTORY_ITEMS]
    blockers = []
    if open_case_count:
        blockers.append(f"{open_case_count} open case(s)")
    current_totals = (
        totals
        if selected_version == day.audit_version
        else (
            await db.execute(
                select(AuditTotal).where(
                    AuditTotal.store_day_id == day.id, AuditTotal.audit_version == day.audit_version
                )
            )
        )
        .scalars()
        .all()
    )
    current_evaluations = await variances.evaluate(db, day, list(current_totals))
    blockers.extend(
        comparison_blockers(day, current_totals, set(variances.unresolved(current_evaluations)))
    )
    evaluations = (
        current_evaluations
        if selected_version == day.audit_version
        else await variances.evaluate(db, day, list(totals))
    )
    day_readiness = (await readiness(db, [day], {(store_id, business_date): open_case_count}))[
        day.id
    ]
    if day_readiness["audit"].get("missing_transactions", 0):
        blockers.append(
            f"{day_readiness['audit']['missing_transactions']} unresolved transaction number gap(s)"
        )
    quality = data_quality(day, day_readiness["ingest"]["state"], selected_version)
    unexplained = sum(
        1 for total in current_totals if not current_evaluations[total.id]["resolved"]
    )
    reopen_events = (
        (
            await db.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.object_type == "StoreDay",
                    AuditEvent.object_id == day.id,
                    AuditEvent.event_type == "STORE_DAY_REOPENED",
                )
                .order_by(AuditEvent.seq.desc(), AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .limit(MAX_STORE_DAY_HISTORY_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    reopen_blocked_by = await reopen_guards(db, day) if day.status == "Closed" else []
    period = await latest_close(db)
    requests = (
        (
            await db.execute(
                select(StoreDayClosureRequest)
                .where(StoreDayClosureRequest.store_day_id == day.id)
                .order_by(
                    StoreDayClosureRequest.created_at.desc(), StoreDayClosureRequest.id.desc()
                )
                .limit(MAX_STORE_DAY_HISTORY_ITEMS + 1)
            )
        )
        .scalars()
        .all()
    )
    requests_truncated = len(requests) > MAX_STORE_DAY_HISTORY_ITEMS
    requests = requests[:MAX_STORE_DAY_HISTORY_ITEMS]
    history_filters = [
        AuditEvent.object_type.in_(["StoreDay", "RegisterSequenceGap"]),
        AuditEvent.object_id == day.id,
    ]
    if history_event_type:
        history_filters.append(AuditEvent.event_type == history_event_type)
    if history_q and history_q.strip():
        term = history_q.strip()
        history_filters.append(
            contains_literal(AuditEvent.action_description, term)
            | contains_literal(AuditEvent.actor, term)
            | contains_literal(AuditEvent.event_type, term)
        )
    history_base = select(AuditEvent).where(*history_filters).order_by(None)
    history_types = (
        (
            await db.execute(
                select(AuditEvent.event_type)
                .where(
                    AuditEvent.object_type.in_(["StoreDay", "RegisterSequenceGap"]),
                    AuditEvent.object_id == day.id,
                )
                .distinct()
                .order_by(AuditEvent.event_type)
            )
        )
        .scalars()
        .all()
    )
    history_total = (
        await db.execute(select(func.count()).select_from(history_base.subquery()))
    ).scalar_one()
    history = (
        (
            await db.execute(
                history_base.order_by(AuditEvent.seq.desc())
                .offset((history_page - 1) * history_page_size)
                .limit(history_page_size)
            )
        )
        .scalars()
        .all()
    )
    agent_events = (
        (
            await db.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.object_type == "StoreDay",
                    AuditEvent.object_id == day.id,
                    AuditEvent.actor.in_(["store-day-agent", "store-day-rules"]),
                    AuditEvent.event_type.in_(
                        [
                            "STORE_DAY_OPENED",
                            "STORE_DAY_RETOTALED",
                            "STORE_DAY_RULE_EVALUATION",
                            "STORE_DAY_CLOSED",
                            "STORE_DAY_AGENT_REVIEW_REQUIRED",
                        ]
                    ),
                )
                .order_by(AuditEvent.seq.desc(), AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .limit(STORE_DAY_AGENT_ACTIVITY_LIMIT + 1)
            )
        )
        .scalars()
        .all()
    )
    agent_activity, agent_activity_truncated = store_day_agent_activity(agent_events)
    # Cases closed over an evidence gap leave the open-case blocker, so list them here to keep them visible.
    overrides = (
        await db.execute(
            select(EvidenceRequest, Case)
            .join(Case, Case.id == EvidenceRequest.case_id)
            .where(
                Case.store_id == store_id,
                Case.business_date == business_date,
                EvidenceRequest.status.in_(["Overridden", "Override Pending"]),
            )
            .order_by(EvidenceRequest.created_at.desc(), EvidenceRequest.id.desc())
            .limit(MAX_STORE_DAY_HISTORY_ITEMS + 1)
        )
    ).all()
    overrides_truncated = len(overrides) > MAX_STORE_DAY_HISTORY_ITEMS
    overrides = overrides[:MAX_STORE_DAY_HISTORY_ITEMS]
    evidence_overrides = [
        {
            "case_id": c.id,
            "case_number": c.case_number,
            "requirement": r.requirement,
            "status": r.status,
            "reason": r.override_reason,
            "financial_impact": str(r.override_financial_impact),
            "currency": c.currency,
            "requested_by": r.override_requested_by,
            "approved_by": r.override_approved_by,
        }
        for r, c in overrides
    ]
    return {
        "store_day": store_day_view(day),
        "selected_version": selected_version,
        "versions": versions,
        "versions_truncated": versions_truncated,
        "case_count": case_count,
        "cases_truncated": cases_truncated,
        "closure_requests_truncated": requests_truncated,
        "evidence_overrides_truncated": overrides_truncated,
        "close_blockers": blockers,
        "evidence_overrides": evidence_overrides,
        "totals": [
            {
                **total_view(total, total_definitions.get(total.definition_id)),
                **evaluations[total.id],
                "data_quality": quality["state"],
            }
            for total in totals
        ],
        "data_quality": quality,
        "readiness": day_readiness,
        "unexplained_variances": unexplained,
        "reopen_blocked_by": reopen_blocked_by,
        "intraday_audit_available": await _intraday_audit_available(db, day),
        "period_closed_through": period.period_end if period else None,
        "reopens": [
            {
                "id": event.id,
                "reopened_by": event.actor,
                "reopened_at": event.created_at,
                "reason": (event.after_state or {}).get("reason")
                or event.action_description.removeprefix("Store day reopened: "),
                "closed_by": (event.after_state or {}).get("closed_by"),
                "closed_at": (event.after_state or {}).get("closed_at"),
                "audit_version": (event.after_state or {}).get("audit_version"),
            }
            for event in reopen_events
        ],
        "cases": [
            {
                "id": case.id,
                "case_number": case.case_number,
                "case_type": case.case_type,
                "status": case.status,
                "exposure": case.total_exposure,
                "currency": case.currency,
            }
            for case in cases
        ],
        "closure_requests": [
            {
                "id": item.id,
                "requested_by": item.requested_by,
                "evidence_basis": item.evidence_basis,
                "status": item.status,
                "reviewed_by": item.reviewed_by,
                "reviewed_at": item.reviewed_at,
                "review_reason": item.review_reason,
                "created_at": item.created_at,
            }
            for item in requests
        ],
        "agent_activity": agent_activity,
        "agent_activity_truncated": agent_activity_truncated,
        "history": [
            {
                "id": event.id,
                "event_type": event.event_type,
                "actor": event.actor,
                "description": event.action_description,
                "created_at": event.created_at,
            }
            for event in history
        ],
        "history_pagination": {
            "total": history_total,
            "page": history_page,
            "page_size": history_page_size,
            "pages": max(1, -(-history_total // history_page_size)),
        },
        "history_event_types": history_types,
    }


@router.get("/{store_id}/{business_date}/status-history")
async def store_day_status_history(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Show Store Day data/audit status across the selected date and prior six days."""
    scope.require_store(user, store_id)
    try:
        selected_day = date.fromisoformat(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid business date") from exc
    start_day = selected_day - timedelta(days=6)
    days = (
        (
            await db.execute(
                select(StoreDay)
                .where(
                    StoreDay.store_id == store_id,
                    StoreDay.business_date >= start_day.isoformat(),
                    StoreDay.business_date <= selected_day.isoformat(),
                )
                .order_by(StoreDay.business_date)
            )
        )
        .scalars()
        .all()
    )
    views = await readiness(db, days)
    items = []
    for day in days:
        view = views[day.id]
        data_status = view["data_status"]
        audit_status = view["audit"]["audit_status"] or "Unaudited"
        items.append(
            {
                "business_date": day.business_date,
                "data_status": data_status,
                "data_status_detail": view["data_status_detail"],
                "audit_status": audit_status,
                "not_loaded": data_status == "Ready for Import",
                "partially_loaded": data_status == "Partially Loaded",
                "not_audited": audit_status != "Audited",
            }
        )
    return {
        "store_id": store_id,
        "business_date": selected_day.isoformat(),
        "start_date": start_day.isoformat(),
        "end_date": selected_day.isoformat(),
        "items": items,
        "not_loaded_days": sum(item["not_loaded"] for item in items),
        "partially_loaded_days": sum(item["partially_loaded"] for item in items),
        "not_audited_days": sum(item["not_audited"] for item in items),
    }


@router.get("/{store_id}/{business_date}/error-history")
async def store_day_error_history(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Summarize error-code occurrences for this and the prior six business days."""
    scope.require_store(user, store_id)
    try:
        selected_day = date.fromisoformat(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid business date") from exc
    start_day = selected_day - timedelta(days=6)
    rows = (
        await db.execute(
            select(
                Case.business_date,
                ExceptionRow.exception_type,
                func.count(ExceptionRow.id).label("occurrences"),
            )
            .join(ExceptionRow, ExceptionRow.case_id == Case.id)
            .where(
                Case.store_id == store_id,
                Case.business_date >= start_day.isoformat(),
                Case.business_date <= selected_day.isoformat(),
            )
            .group_by(Case.business_date, ExceptionRow.exception_type)
            .order_by(Case.business_date, ExceptionRow.exception_type)
        )
    ).all()
    return {
        "store_id": store_id,
        "business_date": selected_day.isoformat(),
        "start_date": start_day.isoformat(),
        "end_date": selected_day.isoformat(),
        "items": [
            {"business_date": day, "code": code, "occurrences": count} for day, code, count in rows
        ],
    }


@router.get("/{store_id}/{business_date}/errors")
async def store_day_errors(
    store_id: str,
    business_date: str,
    status: Literal["open", "all"] = "open",
    q: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    format: Literal["json", "csv"] = "json",
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """List transaction audit exceptions tied to one store day, newest first."""
    scope.require_store(user, store_id)
    try:
        validate_business_date(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filters = [Case.store_id == store_id, Case.business_date == business_date]
    if status == "open":
        filters.append(Case.status != "Closed")
    term = (q or "").strip()
    if term:
        filters.append(
            contains_literal(ExceptionRow.exception_type, term)
            | contains_literal(ExceptionRow.exception_family, term)
            | contains_literal(ExceptionRow.detection_rule_name, term)
            | contains_literal(Case.case_number, term)
            | contains_literal(Case.status, term)
        )
    query = select(ExceptionRow, Case).join(Case, Case.id == ExceptionRow.case_id).where(*filters)
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    error_definitions = {
        row.code: row
        for row in (
            await db.execute(
                select(SalesAuditErrorDefinition).where(
                    SalesAuditErrorDefinition.code.in_(
                        select(ExceptionRow.exception_type)
                        .join(Case, Case.id == ExceptionRow.case_id)
                        .where(*filters)
                    )
                )
            )
        ).scalars()
    }

    def item_view(
        exception: ExceptionRow, case: Case, transaction_ids: list[str] | None = None
    ) -> dict:
        definition = error_definitions.get(exception.exception_type)
        transaction_ids = transaction_ids or []
        return {
            "id": exception.id,
            "code": exception.exception_type,
            "family": exception.exception_family,
            "detection_origin": exception.detection_origin,
            "detection_rule_id": exception.detection_rule_id,
            "detection_rule_name": exception.detection_rule_name,
            "severity": exception.severity,
            "confidence": exception.confidence,
            "close_impact": exception.close_impact,
            "close_blocker_reason": exception.close_blocker_reason,
            "status": exception.status,
            "override_authority": definition.override_authority if definition else "HQ",
            "amount": str(exception.exception_amount),
            "exposure": str(exception.estimated_exposure),
            "currency": case.currency,
            "created_at": exception.created_at.isoformat(),
            "case_id": case.id,
            "case_number": case.case_number,
            "case_status": case.status,
            "transaction_ids": transaction_ids,
            "correctable_transaction_id": (
                transaction_ids[0] if len(transaction_ids) == 1 else None
            ),
            "override_reason": exception.override_reason,
            "override_requested_by": exception.override_requested_by,
            "override_requested_at": exception.override_requested_at.isoformat()
            if exception.override_requested_at
            else None,
            "override_approved_by": exception.override_approved_by,
            "override_approved_at": exception.override_approved_at.isoformat()
            if exception.override_approved_at
            else None,
        }

    ordered = query.order_by(ExceptionRow.created_at.desc(), ExceptionRow.id)
    if format == "csv":
        if total > MAX_STORE_DAY_ERROR_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"Export contains {total:,} errors; limit is "
                    f"{MAX_STORE_DAY_ERROR_EXPORT:,}. Narrow the filters."
                ),
            )

        async def generate():
            columns = (
                "error_id",
                "code",
                "family",
                "detection_origin",
                "detection_rule_id",
                "detection_rule_name",
                "severity",
                "confidence",
                "status",
                "close_impact",
                "close_blocker_reason",
                "amount",
                "exposure",
                "currency",
                "created_at",
                "case_number",
                "case_status",
                "override_reason",
                "override_requested_by",
                "override_requested_at",
                "override_approved_by",
                "override_approved_at",
            )
            yield csv_row(columns)
            result = await db.stream(ordered.execution_options(yield_per=1000))
            try:
                async for exception, case in result:
                    item = item_view(exception, case)
                    yield csv_row(
                        (
                            item["id"],
                            item["code"],
                            item["family"],
                            item["detection_origin"],
                            item["detection_rule_id"],
                            item["detection_rule_name"],
                            item["severity"],
                            item["confidence"],
                            item["status"],
                            item["close_impact"],
                            item["close_blocker_reason"],
                            item["amount"],
                            item["exposure"],
                            item["currency"],
                            item["created_at"],
                            item["case_number"],
                            item["case_status"],
                            item["override_reason"],
                            item["override_requested_by"],
                            item["override_requested_at"],
                            item["override_approved_by"],
                            item["override_approved_at"],
                        )
                    )
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="store-day-audit-errors.csv"'},
        )

    rows = (await db.execute(ordered.offset((page - 1) * page_size).limit(page_size))).all()
    exception_ids = [exception.id for exception, _case in rows]
    transaction_ids_by_exception: dict[str, list[str]] = {}
    if exception_ids:
        linked_rows = await db.execute(
            select(ExceptionTransaction.exception_id, CanonicalTransaction.id)
            .join(
                CanonicalTransaction,
                CanonicalTransaction.id == ExceptionTransaction.transaction_id,
            )
            .where(
                ExceptionTransaction.exception_id.in_(exception_ids),
                CanonicalTransaction.transaction_type.in_(("Sale", "Return")),
            )
            .order_by(ExceptionTransaction.exception_id, CanonicalTransaction.id)
        )
        for exception_id, transaction_id in linked_rows:
            transaction_ids_by_exception.setdefault(exception_id, []).append(transaction_id)
    return {
        "items": [
            item_view(exception, case, transaction_ids_by_exception.get(exception.id, []))
            for exception, case in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
    }


@router.post("/{store_id}/{business_date}/intraday-audit", status_code=202)
async def request_intraday_audit(
    store_id: str,
    business_date: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Audit an open trickle-polled day now with the deterministic rules; the day stays open."""
    from apps.jobs import store_day_jobs

    scope.require_store(user, store_id)
    if not await store_day_jobs.jobs_pipeline(db):
        raise HTTPException(status_code=409, detail="Intra-day audit needs the jobs pipeline")
    if not await store_day_jobs.is_open_trickle_day(db, store_id, business_date):
        raise HTTPException(
            status_code=409, detail="Intra-day audit is only for open trickle store days"
        )
    outcome = await store_day_jobs.enqueue_intraday_audit(db, store_id, business_date)
    await db.commit()
    return {"outcome": outcome}


@router.post("/{store_id}/{business_date}/retotal")
async def retotal_store_day_endpoint(
    store_id: str,
    business_date: str,
    body: RetotalStoreDayBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Create an immutable totals version; the user must explain why it is needed."""
    return await _retotal_store_day(
        store_id,
        business_date,
        db,
        user,
        reason=body.reason,
    )


async def retotal_store_day(
    store_id: str,
    business_date: str,
    db: AsyncSession,
    user: dict,
    *,
    reason: str = "Internal recalculation; caller did not supply a user reason.",
):
    """Commit a totals version for an internal caller; HTTP users use the required-reason route."""
    return await _retotal_store_day(store_id, business_date, db, user, reason=reason)


async def _retotal_store_day(
    store_id: str,
    business_date: str,
    db: AsyncSession,
    user: dict,
    *,
    reason: str,
):
    scope.require_store(user, store_id)
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required")
    result = await retotal_day(
        db, store_id, business_date, user["user"] or "ontology.user", reason=reason
    )
    await db.commit()
    return result


async def retotal_day(
    db: AsyncSession,
    store_id: str,
    business_date: str,
    actor: str,
    *,
    reason: str = "Reason not supplied by caller.",
) -> dict:
    """Create an immutable new totals version from archived canonical records. Does not commit."""
    await lock_configuration(db)
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status == "Closed":
        raise HTTPException(
            status_code=409, detail="Reopen the store day with a rationale before re-totaling"
        )
    declared = Decimal("0")
    manifest_currencies: set[str] = set()
    async for manifest in iter_manifests(db, business_date, ("Archived", "Processed")):
        payload = json.loads(manifest.payload)
        if (
            payload.get("store_id") == store_id
            and str(payload.get("business_date", ""))[:10] == business_date
        ):
            manifest_currencies.add(payload.get("currency", "USD"))
            declared += Decimal(str(payload.get("declared_total", 0)))
    has_manifest = bool(manifest_currencies)
    try:
        definitions = await effective_definitions(
            db, business_date, store_id, validate_all_combined=True
        )
        calculation = await calculate_store_day(db, store_id, business_date, definitions)
        calculated = calculation.source_totals
        currency = single_currency([*calculation.currencies, *manifest_currencies])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    definition_by_key = add_configured_totals(
        calculated, definitions, calculation.configured_totals
    )

    day_transactions = (
        (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.store_id == store_id,
                    CanonicalTransaction.business_date == business_date,
                    CanonicalTransaction.reconciliation_status != "Exception",
                )
            )
        )
        .scalars()
        .all()
    )
    stop_after_rule_key = await first_failing_stop_rule_key(
        db,
        day_transactions,
        store_id=store_id,
        business_date=business_date,
    )
    try:
        rule_evaluation = await prepare_rule_evaluation(
            db,
            calculated,
            definitions,
            currency,
            business_date,
            store_id,
            stop_after_rule_key=stop_after_rule_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise_first_rule_error(rule_evaluation)
    from apps.cases.freshness import mark_case_evidence_stale

    await mark_case_evidence_stale(
        db,
        store_id,
        business_date,
        actor,
        "Store Day totals were recalculated to a new audit version",
    )
    day.status, day.audit_version = "Re-totaling", day.audit_version + 1
    for (name, level, dimension), amount in calculated.items():
        definition = definition_by_key.get((name, level, dimension))
        if definition is not None and definition.rollups:
            continue
        db.add(
            AuditTotal(
                id=str(uuid.uuid4()),
                store_day_id=day.id,
                audit_version=day.audit_version,
                total_name=name,
                level=level,
                dimension_key=dimension,
                calculated_amount=amount,
                definition_id=definition.id if definition else None,
                definition_revision=definition.revision if definition else None,
                currency=currency,
            )
        )
    definitions_by_id = {definition.id: definition for definition in definitions}
    for definition_id, groups in calculation.configured_rollups.items():
        definition = definitions_by_id.get(definition_id)
        if definition is None or not definition.rollups:
            continue
        for (dimension, rollup_key), amount in groups.items():
            if rollup_key is None:
                continue
            db.add(
                AuditTotal(
                    id=str(uuid.uuid4()),
                    store_day_id=day.id,
                    audit_version=day.audit_version,
                    total_name=f"Configured: {definition.name}",
                    level=effective_level(definition),
                    dimension_key=dimension,
                    rollup_key=rollup_key,
                    calculated_amount=amount,
                    definition_id=definition.id,
                    definition_revision=definition.revision,
                    currency=currency,
                )
            )
    pos_net_key = ("POS Net", "Store", None)
    processor_key = ("Processor Net", "Store", None)
    bank_key = ("Bank Net", "Store", None)
    pos_net = calculated.get(pos_net_key, Decimal("0"))
    pos_present = pos_net_key in calculated
    if has_manifest:
        pos_control_status = comparison_status(pos_present, True, pos_net, declared)
        db.add(
            AuditTotal(
                id=str(uuid.uuid4()),
                store_day_id=day.id,
                audit_version=day.audit_version,
                total_name="POS Control Declared",
                level="Store",
                calculated_amount=pos_net,
                declared_amount=declared,
                variance_amount=pos_net - declared if pos_present else None,
                comparison_status=pos_control_status,
                currency=currency,
            )
        )
    over_short = calculate_over_short(definitions, calculation.configured_totals)
    if over_short is not None:
        db.add(
            AuditTotal(
                id=str(uuid.uuid4()),
                store_day_id=day.id,
                audit_version=day.audit_version,
                total_name=OVER_SHORT_TOTAL,
                level="Store",
                calculated_amount=over_short.accountable,
                declared_amount=over_short.accounted,
                variance_amount=over_short.variance,
                currency=currency,
            )
        )
    processor_net = calculated.get(processor_key, Decimal("0"))
    bank_net = calculated.get(bank_key, Decimal("0"))
    # Bank settlement can arrive after store-day close; it is informative, not a close gate.
    db.add(
        AuditTotal(
            id=str(uuid.uuid4()),
            store_day_id=day.id,
            audit_version=day.audit_version,
            total_name="Processor to Bank Variance",
            level="Store",
            calculated_amount=processor_net,
            declared_amount=bank_net,
            variance_amount=(
                processor_net - bank_net
                if processor_key in calculated and bank_key in calculated
                else None
            ),
            comparison_status=comparison_status(
                processor_key in calculated, bank_key in calculated, processor_net, bank_net
            ),
            currency=currency,
        )
    )
    await evaluate_configured_rules(
        db,
        rule_evaluation,
        store_id,
        business_date,
        currency,
        store_day_id=day.id,
        audit_version=day.audit_version,
    )
    pending_requests = (
        (
            await db.execute(
                select(StoreDayClosureRequest).where(
                    StoreDayClosureRequest.store_day_id == day.id,
                    StoreDayClosureRequest.status == "Pending",
                )
            )
        )
        .scalars()
        .all()
    )
    for request in pending_requests:
        request.status = "Superseded"
        request.review_reason = (
            f"Totals recalculated to version {day.audit_version}; submit new closure evidence"
        )
        audit(
            db,
            "STORE_DAY_CLOSURE_SUPERSEDED",
            None,
            "StoreDay",
            day.id,
            f"Closure request {request.id} superseded by totals version {day.audit_version}",
            actor=actor,
        )
    day.status, day.totals_stale = "Auditing", False
    audit(
        db,
        "STORE_DAY_RETOTALED",
        None,
        "StoreDay",
        day.id,
        f"Store day {store_id}/{business_date} re-totaled (version {day.audit_version}): {reason.strip()}",
        actor=actor,
        after={
            "audit_version": day.audit_version,
            "store_id": store_id,
            "business_date": business_date,
            "reason": reason.strip(),
        },
    )
    await db.flush()
    await db.refresh(day)
    return {
        "store_day": store_day_view(day),
        "transactions": calculation.transaction_count,
        "totals_created": len(calculated) + 2 + int(has_manifest) + int(over_short is not None),
        "warnings": (
            [
                "Over/Short has no Accounted For total configured, so it cannot balance. "
                "Define one (cash counted, tenders or deposits) under Totals & rules."
            ]
            if missing_accounted_for(definitions)
            else []
        ),
    }
