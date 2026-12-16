"""Scheduled store-day lifecycle automation."""

import asyncio
import json
import logging
import os
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import and_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.models import Case
from apps.cases.models import Exception as CaseException
from apps.controls.foundation.models import FoundationReference
from apps.ingest import reconciliation
from apps.ingest.common import LINEAGE
from apps.ingest.manifests import validate_business_date
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.ingest.shopify.day_totals import RECORD_PREFIX as SHOPIFY_DAY_TOTAL_PREFIX
from apps.jobs.store_day_jobs import store_day_closed
from apps.operations.models import BatchRun
from apps.store_days.freshness import (
    lock_configuration,
    lock_store_day_identity,
    lock_store_days,
)
from apps.store_days.models import PeriodClose, StoreDay, StoreDayClosureRequest
from apps.store_days.readiness import NO_DATA, ingest_states, readiness
from apps.system.options import (
    automatic_store_day_close_enabled,
    create_store_day_prior,
    sastdycr_commit_interval,
    store_days_worked_in_order,
)
from apps.transactions.models import CanonicalTransaction

AGENT = "store-day-agent"
SWEEP_INTERVAL_SECONDS = int(os.getenv("STORE_DAY_AGENT_INTERVAL_SECONDS", "300"))
BANK_SETTLEMENT_RECHECK_DAYS = int(os.getenv("BANK_SETTLEMENT_RECHECK_DAYS", "7"))
# Bank settlement reconciliation runs once a day inside this window (local time of the zone),
# not on every sweep. Start is HH:MM; the window lasts BANK_SETTLEMENT_WINDOW_MINUTES.
BANK_SETTLEMENT_WINDOW_START = os.getenv("BANK_SETTLEMENT_WINDOW_START", "23:00")
BANK_SETTLEMENT_WINDOW_MINUTES = int(os.getenv("BANK_SETTLEMENT_WINDOW_MINUTES", "120"))
BANK_SETTLEMENT_WINDOW_TZ = os.getenv("BANK_SETTLEMENT_WINDOW_TZ", "UTC")
SWEEP_CHUNK = 250
MAX_SWEEP_DAYS = 20_000
logger = logging.getLogger(__name__)


async def stores_with_earlier_unclosed_day(
    db: AsyncSession, store_ids: set[str], business_date: str
) -> set[str]:
    """Stores that still have a store day before ``business_date`` that is not closed.

    A store's next day opens only once its previous day is closed, so these are held back.
    """
    if not store_ids:
        return set()
    return set(
        (
            await db.execute(
                select(StoreDay.store_id)
                .where(
                    StoreDay.store_id.in_(store_ids),
                    StoreDay.business_date < business_date,
                    StoreDay.status != "Closed",
                )
                .distinct()
            )
        ).scalars()
    )


async def store_has_earlier_unclosed_day(
    db: AsyncSession, store_id: str, business_date: str
) -> tuple[str, str] | None:
    """Return the oldest unfinished prior day when the ordered-day option is enabled."""
    if not await store_days_worked_in_order(db):
        return None
    return (
        await db.execute(
            select(StoreDay.business_date, StoreDay.status)
            .where(
                StoreDay.store_id == store_id,
                StoreDay.business_date < business_date,
                StoreDay.status != "Closed",
            )
            .order_by(StoreDay.business_date)
            .limit(1)
        )
    ).first()


async def open_next_business_day(
    db: AsyncSession,
    processed_date: str,
    *,
    actor: str = "batch-scheduler",
    batch_run_id: str | None = None,
) -> dict:
    """Open expected days in idempotent store units with Oracle-style commit checkpoints."""
    next_date = (date.fromisoformat(processed_date) + timedelta(days=1)).isoformat()
    if date.fromisoformat(next_date) != datetime_today_utc():
        return {
            "status": "Skipped",
            "opened": 0,
            "already_open": 0,
            "detail": "Next business date is not today",
        }

    await lock_configuration(db)
    closed_through = await db.scalar(
        select(PeriodClose.period_end)
        .where(PeriodClose.status == "Closed")
        .order_by(PeriodClose.period_end.desc())
        .limit(1)
    )
    if closed_through is not None and next_date <= closed_through:
        return {
            "status": "Skipped",
            "opened": 0,
            "already_open": 0,
            "detail": f"Accounting period is closed through {closed_through}",
        }
    store_rows = list(
        (
            await db.execute(
                select(FoundationReference)
                .where(
                    FoundationReference.category == "Store",
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        )
        .scalars()
        .all()
    )
    if not store_rows:
        return {
            "status": "Skipped",
            "opened": 0,
            "already_open": 0,
            "detail": "No active stores in Foundation Data",
        }
    expected_imports = {
        row.code: set(
            value
            for value in (row.attributes or {}).get("sales_audit_imports", [])
            if value in {"POS", "OMS"}
        )
        for row in store_rows
        if isinstance(row.attributes, dict)
        and isinstance(row.attributes.get("sales_audit_imports"), list)
    }
    expected_stores = {store_id for store_id, imports in expected_imports.items() if imports}
    if not expected_stores:
        return {
            "status": "Succeeded",
            "opened": 0,
            "already_open": 0,
            "detail": "No active stores are configured to expect sales imports",
        }
    online_stores = {
        row.code
        for row in store_rows
        if row.code in expected_stores
        and "OMS" in expected_imports.get(row.code, set())
        and isinstance(row.attributes, dict)
        and row.attributes.get("online_store") is True
    }
    target_trigger: dict[tuple[str, str], str] = {}
    closed_stores = await closed_stores_on(db, next_date, expected_stores)
    daily_stores = expected_stores - closed_stores
    held = (
        await stores_with_earlier_unclosed_day(db, daily_stores, next_date)
        if daily_stores and await store_days_worked_in_order(db)
        else set()
    )
    for store_id in daily_stores - held:
        target_trigger[(store_id, next_date)] = "schedule"

    lead_days = await create_store_day_prior(db)
    if lead_days == 2 and online_stores:
        future_date = (date.fromisoformat(next_date) + timedelta(days=1)).isoformat()
        if closed_through is None or future_date > closed_through:
            future_closed = await closed_stores_on(db, future_date, online_stores)
            for store_id in online_stores - future_closed:
                target_trigger[(store_id, future_date)] = "online_advance"

    identities = set(target_trigger)
    if not identities:
        return {
            "status": "Succeeded",
            "opened": 0,
            "already_open": 0,
            "detail": f"No stores are scheduled to trade on or before {next_date}",
        }
    opened = 0
    already_open = 0
    identities_by_store: dict[str, list[tuple[str, str]]] = {}
    for identity in sorted(identities):
        identities_by_store.setdefault(identity[0], []).append(identity)
    commit_interval = await sastdycr_commit_interval(db)
    stores = sorted(identities_by_store)
    for offset in range(0, len(stores), commit_interval):
        await lock_configuration(db)
        store_chunk = stores[offset : offset + commit_interval]
        identity_chunk = {
            identity for store_id in store_chunk for identity in identities_by_store[store_id]
        }
        existing = await lock_store_days(db, identity_chunk)
        for store_id in store_chunk:
            for identity in identities_by_store[store_id]:
                _identity_store, business_date = identity
                if identity in existing:
                    already_open += 1
                    continue
                day = StoreDay(
                    id=str(uuid.uuid4()),
                    store_id=store_id,
                    business_date=business_date,
                    status="Open",
                )
                db.add(day)
                audit(
                    db,
                    "STORE_DAY_OPENED",
                    None,
                    "StoreDay",
                    day.id,
                    f"Store day {store_id}/{business_date} automatically opened after scheduled processing",
                    actor=actor,
                    after={
                        "store_id": store_id,
                        "business_date": business_date,
                        "trigger": target_trigger[identity],
                    },
                )
                opened += 1
        if batch_run_id:
            batch_run = await db.get(BatchRun, batch_run_id)
            if batch_run is not None:
                batch_run.store_day_open_status = "Running"
                batch_run.store_days_opened = opened
                batch_run.store_days_already_open = already_open
                batch_run.store_day_open_error = None
        # A store's expected days and audit events commit together. A failed later
        # checkpoint can then resume through the unique store/date key.
        await db.flush()
        await db.commit()
    if batch_run_id:
        batch_run = await db.get(BatchRun, batch_run_id)
        if batch_run is not None:
            batch_run.store_day_open_status = "Succeeded"
            batch_run.store_days_opened = opened
            batch_run.store_days_already_open = already_open
            batch_run.store_day_open_error = None
            await db.commit()
    return {
        "status": "Succeeded",
        "opened": opened,
        "already_open": already_open,
        "detail": None,
    }


def datetime_today_utc() -> date:
    """The batch service uses UTC business dates unless a store-specific calendar is configured."""
    return datetime.now(UTC).date()


async def closed_stores_on(db: AsyncSession, business_date: str, stores: set[str]) -> set[str]:
    """Resolve company closures with store-specific open/closed exceptions."""
    if not stores:
        return set()
    rows = (
        await db.execute(
            select(FoundationReference)
            .where(
                FoundationReference.category == "BusinessCalendar",
                FoundationReference.active.is_(True),
                FoundationReference.attributes["business_date"].as_string() == business_date,
            )
            .order_by(FoundationReference.code)
        )
    ).scalars()
    company_is_open: bool | None = None
    store_is_open: dict[str, bool] = {}
    for row in rows:
        attributes = row.attributes if isinstance(row.attributes, dict) else {}
        if attributes.get("business_date") != business_date:
            continue
        is_open = attributes.get("is_open")
        if not isinstance(is_open, bool):
            continue
        store_id = attributes.get("store_id")
        if store_id is None:
            company_is_open = is_open
        elif isinstance(store_id, str) and store_id in stores:
            store_is_open[store_id] = is_open
    return {
        store_id for store_id in stores if store_is_open.get(store_id, company_is_open) is False
    }


async def run_store_day_agent(
    db: AsyncSession,
    business_date: str | None = None,
    *,
    store_ids: set[str] | None = None,
    single_day: bool = False,
) -> dict:
    """Open, total and operationally close source-complete store days without a person.

    Opens a store day for every store with source activity on ``business_date``. Then, for every
    store day not yet closed, totals it when its totals are missing or out of date and closes it
    once the source boundary has arrived and current totals exist. Control mismatches, audit
    findings and reconciliation cases remain follow-up work; they do not block operational close.

    Each store day is its own transaction, so one failure never holds back the others.

    A settle job passes ``single_day=True``: only ``business_date`` is settled for its stores, and
    a failure propagates so the job can retry it.
    """
    result = {"opened": 0, "totaled": 0, "closed": 0, "needs_review": 0, "failed": 0}
    if business_date is not None:
        validate_business_date(business_date)
        result["opened"] = await open_days_with_data(db, business_date, store_ids)
        await db.commit()
    result["automatic_close"] = close = await automatic_store_day_close_enabled(db)

    query = select(StoreDay.store_id, StoreDay.business_date).where(StoreDay.status != "Closed")
    if store_ids is not None:
        query = query.where(StoreDay.store_id.in_(store_ids))
    if single_day:
        query = query.where(StoreDay.business_date == business_date)
    keys = [
        tuple(row)
        for row in await db.execute(
            query.order_by(StoreDay.business_date, StoreDay.store_id).limit(MAX_SWEEP_DAYS)
        )
    ]
    for offset in range(0, len(keys), SWEEP_CHUNK):
        chunk = list(
            (
                await db.execute(
                    select(StoreDay)
                    .where(
                        tuple_(StoreDay.store_id, StoreDay.business_date).in_(
                            keys[offset : offset + SWEEP_CHUNK]
                        ),
                        StoreDay.status != "Closed",
                    )
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        )
        ingest = await ingest_states(db, [(day.store_id, day.business_date) for day in chunk])
        marker_cases = await sync_day_close_dependency_cases(db, chunk, ingest)
        if marker_cases:
            await db.commit()
        views = await readiness(db, chunk) if close else {}
        with_duplicates = await days_with_duplicate_cases(db, chunk)
        online_store_ids: set[str] = set()
        if close:
            online_store_ids = await stores_configured_for_online_sales(
                db, {day.store_id for day in chunk}
            )
        # Identify the work before any commit, so no loaded row is read after it expires.
        work = []
        for day in chunk:
            has_data = ingest[(day.store_id, day.business_date)]["state"] != NO_DATA
            # A scheduled zero-sale day still needs a zero-value totals pass once its
            # explicit source boundary arrives (online cutoff or required POS close).
            # Without this, readiness can never become closeable because version 0
            # has no current totals, and the agent would leave the empty day open.
            boundary_ready = bool(close and views[day.id].get("source_boundary", {}).get("ready"))
            boundary_detail = views.get(day.id, {}).get("source_boundary", {}).get("detail", "")
            empty_day_boundary_ready = boundary_ready and (
                "POS Day Close received" in boundary_detail
                or (
                    day.store_id in online_store_ids
                    and "Store Day cutoff reached" in boundary_detail
                )
            )
            needs_totals = (has_data or boundary_ready) and (
                day.audit_version < 1 or day.totals_stale
            )
            needs_totals = needs_totals and (has_data or empty_day_boundary_ready)
            closable = close and not day.reopened_by and ready(views[day.id])
            if needs_totals or closable or (day.store_id, day.business_date) in with_duplicates:
                work.append((day.store_id, day.business_date))
            elif has_data:
                result["needs_review"] += 1
                boundary = views.get(day.id, {}).get("source_boundary", {})
                if not close:
                    reason_code = "automatic_close_disabled"
                    reason = (
                        "Automatic close is disabled; totals remain available for Finance review."
                    )
                elif day.reopened_by:
                    reason_code = "person_reopened_day"
                    reason = f"{day.reopened_by} reopened this Store Day; the agent left it under human control."
                elif not boundary.get("ready"):
                    reason_code = "source_boundary_pending"
                    reason = (
                        boundary.get("detail") or "The source-day boundary has not been confirmed."
                    )
                else:
                    reason_code = "readiness_incomplete"
                    reason = "Current totals or another operational readiness check is incomplete."
                await record_agent_review_needed(
                    db,
                    day,
                    reason_code=reason_code,
                    reason=reason,
                    source_boundary=boundary.get("detail"),
                )
                await db.commit()
        for store_id, day_date in work:
            try:
                outcome = await settle_day(db, store_id, day_date, close=close)
                await db.commit()
            except HTTPException as exc:
                await db.rollback()
                logger.info("Store day %s/%s left for review: %s", store_id, day_date, exc.detail)
                outcome = {"closed": False}
            except Exception:
                await db.rollback()
                if single_day:
                    raise
                logger.exception("Store-day agent failed on %s/%s", store_id, day_date)
                result["failed"] += 1
                continue
            result["totaled"] += int(outcome.get("totaled", False))
            result["closed" if outcome["closed"] else "needs_review"] += 1
    return result


async def stores_configured_for_online_sales(db: AsyncSession, store_ids: set[str]) -> set[str]:
    """Return configured online stores, so a global cutoff won't total unrelated empty days."""
    if not store_ids:
        return set()
    rows = await db.execute(
        select(FoundationReference.code, FoundationReference.attributes).where(
            FoundationReference.category == "Store",
            FoundationReference.active.is_(True),
            FoundationReference.code.in_(store_ids),
        )
    )
    return {
        store_id
        for store_id, attributes in rows
        if isinstance(attributes, dict) and attributes.get("online_store") is True
    }


async def closed_store_ids_for_date(
    db: AsyncSession,
    business_date: str,
    store_ids: set[str] | None = None,
) -> set[str]:
    """Return stores whose operational day is closed for a post-close reconciliation pass."""
    query = select(StoreDay.store_id).where(
        StoreDay.business_date == business_date,
        StoreDay.status == "Closed",
    )
    if store_ids is not None:
        if not store_ids:
            return set()
        query = query.where(StoreDay.store_id.in_(store_ids))
    return set((await db.execute(query)).scalars().all())


# The last time zone on Earth to finish a calendar date. Used when a Store has no usable
# ERP-synced timezone: it can only delay a Day Close finding, never raise one early.
LATEST_BUSINESS_DAY_ZONE = ZoneInfo("Etc/GMT+12")


async def store_zones_for_day_end(db: AsyncSession, store_ids: set[str]) -> dict[str, ZoneInfo]:
    """Each Store's ERP-synced timezone, falling back to the latest zone when missing or invalid."""
    zones = {store_id: LATEST_BUSINESS_DAY_ZONE for store_id in store_ids}
    if not store_ids:
        return zones
    rows = await db.execute(
        select(FoundationReference.code, FoundationReference.attributes).where(
            FoundationReference.category == "Store",
            FoundationReference.active.is_(True),
            FoundationReference.code.in_(store_ids),
        )
    )
    for store_id, attributes in rows:
        timezone = attributes.get("iana_timezone") if isinstance(attributes, dict) else None
        if isinstance(timezone, str) and timezone.strip():
            try:
                zones[store_id] = ZoneInfo(timezone.strip())
            except (ZoneInfoNotFoundError, ValueError):
                pass
    return zones


def business_day_ended(business_date: str, zone: ZoneInfo, now: datetime) -> bool:
    """Has the Store's local calendar moved past the business date?"""
    next_day = date.fromisoformat(business_date) + timedelta(days=1)
    return now >= datetime.combine(next_day, time(), tzinfo=zone)


async def sync_day_close_dependency_cases(
    db: AsyncSession,
    days: list[StoreDay],
    ingest: dict[tuple[str, str], dict],
    now: datetime | None = None,
) -> int:
    """Raise/update a blocking dependency case until a required POS close marker arrives.

    Day Close is sent after trading ends, so the marker counts as missing only once the business
    date has ended in the Store's local time. A case raised earlier is withdrawn as premature.
    """
    from apps.audit.models import AuditEvent
    from apps.cases.identifiers import generate_case_number

    if not days:
        return 0

    async def open_dependency_case(day: StoreDay):
        return (
            (
                await db.execute(
                    select(Case)
                    .join(CaseException, CaseException.case_id == Case.id)
                    .where(
                        Case.case_type == "Store Day Not Ready",
                        Case.store_id == day.store_id,
                        Case.business_date == day.business_date,
                        CaseException.exception_type == "STORE_DAY_NOT_READY",
                        Case.status != "Closed",
                    )
                    .order_by(Case.created_at, Case.id)
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )

    now = now or utcnow()
    zones = await store_zones_for_day_end(db, {day.store_id for day in days})
    changed = 0
    for day in days:
        state = ingest[(day.store_id, day.business_date)]
        marker_absent = (
            state.get("day_close", {}).get("required")
            and not state.get("day_close", {}).get("markers_complete")
            and state.get("day_close", {}).get("pos_transactions", 0) > 0
        )
        trading = not business_day_ended(day.business_date, zones[day.store_id], now)
        marker_missing = marker_absent and not trading
        existing = await open_dependency_case(day)
        opens = marker_missing and existing is None
        closes = not marker_missing and existing is not None
        if opens or closes:
            # Finding or creating the case is check-then-insert, so take the Store Day's lock
            # and look again. Days with nothing to change stay unlocked.
            await lock_store_day_identity(db, day.store_id, day.business_date)
            existing = await open_dependency_case(day)
        if marker_missing and existing is None:
            case_id = str(uuid.uuid4())
            case = Case(
                id=case_id,
                case_number=generate_case_number(day.business_date),
                status="Open",
                case_type="Store Day Not Ready",
                business_date=day.business_date,
                store_id=day.store_id,
                currency=None,
                total_exception_amount=0,
                total_exposure=0,
                investigation_status="Awaiting Dependency",
                evidence_completeness=0,
                assigned_to="it",
                priority="High",
                sla_due_at=utcnow() + timedelta(hours=1),
            )
            db.add(case)
            await db.flush()
            db.add(
                CaseException(
                    id=str(uuid.uuid4()),
                    case_id=case_id,
                    exception_type="STORE_DAY_NOT_READY",
                    exception_family="Store Day Readiness",
                    source_system="POS",
                    detection_origin="Store Day Readiness",
                    detection_rule_id="POS_DAY_CLOSE_REQUIRED",
                    detection_rule_name="Required POS Day Close marker missing",
                    exception_amount=0,
                    estimated_exposure=0,
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                    close_blocker_reason="Required POS Day Close marker has not been received",
                    status="Awaiting Dependency",
                )
            )
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="STORE_DAY_DEPENDENCY_RAISED",
                    actor=AGENT,
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description="Store day is waiting for its required POS Day Close marker",
                    before_state=None,
                    after_state={
                        "store_id": day.store_id,
                        "business_date": day.business_date,
                        "dependency": "POS_DAY_CLOSE",
                        "status": "Awaiting Dependency",
                    },
                )
            )
            changed += 1
        elif not marker_missing and existing is not None:
            exception = (
                (
                    await db.execute(
                        select(CaseException).where(
                            CaseException.case_id == existing.id,
                            CaseException.exception_type == "STORE_DAY_NOT_READY",
                        )
                    )
                )
                .scalars()
                .first()
            )
            before = {
                "case_status": existing.status,
                "exception_status": exception.status if exception else None,
            }
            marker_received = state.get("day_close", {}).get("markers_complete", False)
            resolution = (
                "marker_received"
                if marker_received
                else "business_day_in_progress"
                if marker_absent and trading
                else "requirement_disabled"
            )
            existing.status = "Closed"
            existing.investigation_status = "Dependency Satisfied"
            if exception is not None:
                exception.status = "Resolved"
                exception.close_blocker_reason = None
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="STORE_DAY_DEPENDENCY_SATISFIED",
                    actor=AGENT,
                    object_type="Case",
                    object_id=existing.id,
                    case_id=existing.id,
                    action_description={
                        "marker_received": (
                            "Required POS Day Close marker received; dependency satisfied"
                        ),
                        "business_day_in_progress": (
                            "Business day has not ended in the store's time zone; the missing "
                            "POS Day Close is not yet a finding"
                        ),
                        "requirement_disabled": (
                            "POS Day Close marker requirement disabled; dependency satisfied"
                        ),
                    }[resolution],
                    before_state=before,
                    after_state={
                        "case_status": "Closed",
                        "exception_status": "Resolved",
                        "resolution": resolution,
                        "marker_count": state.get("day_close", {}).get("markers", 0),
                    },
                )
            )
            changed += 1
    return changed


async def days_with_duplicate_cases(db: AsyncSession, days: list[StoreDay]) -> set[tuple[str, str]]:
    """Store days that have an open duplicate-sale case for the agent to look at."""
    from apps.cases.models import Case
    from apps.cases.models import Exception as DBException

    if not days:
        return set()
    rows = await db.execute(
        select(Case.store_id, Case.business_date)
        .join(DBException, DBException.case_id == Case.id)
        .where(
            DBException.exception_type == "DUPLICATE_SALES",
            Case.status != "Closed",
            tuple_(Case.store_id, Case.business_date).in_(
                [(d.store_id, d.business_date) for d in days]
            ),
        )
        .distinct()
    )
    return {tuple(r) for r in rows}


def ready(view: dict) -> bool:
    """The source boundary has arrived and current Store Day totals are available."""
    return bool(view.get("operational_close_ready"))


async def open_days_with_data(
    db: AsyncSession, business_date: str, store_ids: set[str] | None = None
) -> int:
    """Open days represented by sales, register activity, or source control records."""
    transaction_query = select(
        CanonicalTransaction.store_id, CanonicalTransaction.business_date
    ).where(
        CanonicalTransaction.business_date == business_date,
        CanonicalTransaction.store_id.is_not(None),
        CanonicalTransaction.source_lineage.in_(
            (LINEAGE["POS"], LINEAGE["OMS"], LINEAGE["Shopify"])
        ),
    )
    if store_ids is not None:
        transaction_query = transaction_query.where(CanonicalTransaction.store_id.in_(store_ids))
    day_keys = {tuple(row) for row in await db.execute(transaction_query.distinct())}
    event_query = (
        select(RegisterEvent.store_id)
        .where(
            RegisterEvent.business_date == business_date,
            RegisterEvent.store_id.is_not(None),
        )
        .distinct()
    )
    if store_ids is not None:
        day_keys = {key for key in day_keys if key[0] in store_ids}
        event_query = event_query.where(RegisterEvent.store_id.in_(store_ids))
    day_keys.update(
        (store, business_date) for store in (await db.execute(event_query)).scalars() if store
    )

    day_start = datetime.combine(date.fromisoformat(business_date), time.min, tzinfo=UTC)
    source_rows = await db.execute(
        select(SourceRecord.source_system, SourceRecord.payload).where(
            or_(
                SourceRecord.source_system.in_(("POSControl", "OMSControl")),
                and_(
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.source_record_id.like(f"{SHOPIFY_DAY_TOTAL_PREFIX}-%"),
                ),
            ),
            SourceRecord.status.in_(("Archived", "Processed")),
            SourceRecord.source_event_time >= day_start,
            SourceRecord.source_event_time < day_start + timedelta(days=1),
        )
    )
    for source, payload in source_rows:
        try:
            record = json.loads(payload)
            store = record["store_id"]
            record_date = str(record["business_date"])[:10]
        except (ValueError, KeyError, TypeError):
            continue
        if not isinstance(store, str) or not store or record_date != business_date:
            continue
        if store_ids is not None and store not in store_ids:
            continue
        if source in {"POSControl", "OMSControl"} or record.get("record_type") == "DayTotal":
            day_keys.add((store, business_date))

    if day_keys and await store_days_worked_in_order(db):
        held = await stores_with_earlier_unclosed_day(
            db, {store for store, _ in day_keys}, business_date
        )
        day_keys = {key for key in day_keys if key[0] not in held}
    if not day_keys:
        return 0
    await lock_configuration(db)
    existing = await lock_store_days(db, day_keys)
    opened = 0
    for store_id, day_date in sorted(day_keys - set(existing)):
        day = StoreDay(
            id=str(uuid.uuid4()), store_id=store_id, business_date=day_date, status="Open"
        )
        db.add(day)
        audit(
            db,
            "STORE_DAY_OPENED",
            None,
            "StoreDay",
            day.id,
            f"Store day {store_id}/{day_date} automatically opened when its data arrived",
            actor=AGENT,
            after={"store_id": store_id, "business_date": day_date, "trigger": "data"},
        )
        opened += 1
    return opened


async def settle_day(db: AsyncSession, store_id: str, business_date: str, *, close: bool) -> dict:
    """Total one store day if needed, then close when its source boundary is complete."""
    from apps.store_days.closures import close_blocker, earlier_open_day
    from apps.store_days.routes import retotal_day
    from apps.store_days.service import get_day

    # The operational close runs before reconciliation and only locks the Store Day itself.
    day = await get_day(db, store_id, business_date, lock=True)
    if day.status == "Closed":
        return {"closed": True}
    from apps.store_days.duplicates import resolve_duplicate_cases

    # Exact, previously classified copies may be safely excluded before total generation.
    # Any unresolved audit/reconciliation issue still remains non-blocking for close.
    await resolve_duplicate_cases(db, store_id, business_date, AGENT)
    totaled = day.audit_version < 1 or day.totals_stale
    if totaled:
        await retotal_day(
            db,
            store_id,
            business_date,
            AGENT,
            reason="Automated Store Day processing found totals missing or stale.",
        )
    outcome = {"totaled": totaled, "closed": False}
    # A person who reopened a day has taken it over; the agent does not close it again.
    if day.reopened_by:
        await record_agent_review_needed(
            db,
            day,
            reason_code="person_reopened_day",
            reason=f"{day.reopened_by} reopened this Store Day; the agent left it under human control.",
            audit_version=day.audit_version,
        )
        return outcome
    if not close:
        await record_agent_review_needed(
            db,
            day,
            reason_code="automatic_close_disabled",
            reason="Automatic close is disabled; totals remain available for Finance review.",
            audit_version=day.audit_version,
        )
        return outcome
    view = (await readiness(db, [day]))[day.id]
    boundary = view.get("source_boundary", {})
    if not boundary.get("ready"):
        reason_code = "source_boundary_pending"
        reason = boundary.get("detail") or "The source-day boundary has not been confirmed."
    elif not ready(view):
        reason_code = "readiness_incomplete"
        reason = "Current totals or another operational readiness check is incomplete."
    elif blocker := await close_blocker(db, day):
        reason_code = "totals_not_ready"
        reason = blocker
    elif earlier := await earlier_open_day(db, day):
        reason_code = "earlier_store_day_open"
        reason = f"Store Day {earlier[0]} is still open and must be closed first."
    else:
        reason_code = ""
        reason = ""
    if reason_code:
        await record_agent_review_needed(
            db,
            day,
            reason_code=reason_code,
            reason=reason,
            source_boundary=boundary.get("detail"),
            audit_version=day.audit_version,
        )
        return outcome

    now = utcnow()
    request = (
        (
            await db.execute(
                select(StoreDayClosureRequest)
                .where(
                    StoreDayClosureRequest.store_day_id == day.id,
                    StoreDayClosureRequest.status == "Pending",
                )
                .order_by(StoreDayClosureRequest.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    if request is None:
        request = StoreDayClosureRequest(
            id=str(uuid.uuid4()),
            store_day_id=day.id,
            requested_by=AGENT,
            evidence_basis=(
                f"Automatic operational close: {view['source_boundary']['detail']}; "
                f"{view['ingest']['transactions']} transaction(s); totals version "
                f"{day.audit_version} current"
            ),
        )
        db.add(request)
    request.status, request.reviewed_by, request.reviewed_at = "Approved", AGENT, now
    day.status, day.closed_at, day.closed_by = "Closed", now, AGENT
    audit(
        db,
        "STORE_DAY_CLOSED",
        None,
        "StoreDay",
        day.id,
        f"Store day {store_id}/{business_date} automatically closed",
        actor=AGENT,
        after={
            "trigger": "automation",
            "audit_version": day.audit_version,
            "source_boundary": view["source_boundary"]["detail"],
        },
    )
    outcome["closed"] = True
    await open_following_day(db, store_id, business_date)
    await store_day_closed(db, store_id, business_date)
    return outcome


async def record_agent_review_needed(
    db: AsyncSession,
    day: StoreDay,
    *,
    reason_code: str,
    reason: str,
    source_boundary: str | None = None,
    audit_version: int | None = None,
) -> None:
    """Persist a changed close hold so reviewers can see why automation left the day open."""
    from apps.audit.models import AuditEvent

    after_state = {
        "reason_code": reason_code,
        "reason": reason,
        "source_boundary": source_boundary,
        "audit_version": audit_version if audit_version is not None else day.audit_version,
        "totals_stale": bool(day.totals_stale),
        "reopened_by": day.reopened_by,
    }
    latest = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.object_type == "StoreDay",
                AuditEvent.object_id == day.id,
                AuditEvent.actor == AGENT,
                AuditEvent.event_type.in_(["STORE_DAY_AGENT_REVIEW_REQUIRED", "STORE_DAY_CLOSED"]),
            )
            .order_by(AuditEvent.seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest and latest.event_type == "STORE_DAY_AGENT_REVIEW_REQUIRED":
        previous_state = {
            key: value
            for key, value in (latest.after_state or {}).items()
            if key != "ontology_context"
        }
        if previous_state == after_state:
            return
    audit(
        db,
        "STORE_DAY_AGENT_REVIEW_REQUIRED",
        None,
        "StoreDay",
        day.id,
        f"Store Day Agent left the day open: {reason}",
        actor=AGENT,
        after=after_state,
    )


async def open_following_day(
    db: AsyncSession, store_id: str, closed_date: str, *, actor: str = AGENT
) -> bool:
    """Open the day after a day that was just closed, so the store always has a current day.

    Never opens a day in the future. A past day with no data is left unopened, so a backfill does
    not leave a run of empty open days; today's day always opens, as its data has yet to arrive.
    """
    next_day = date.fromisoformat(closed_date) + timedelta(days=1)
    today = datetime_today_utc()
    if next_day > today:
        return False
    next_date = next_day.isoformat()
    if await store_has_earlier_unclosed_day(db, store_id, next_date):
        return False
    if next_day < today:
        state = (await ingest_states(db, [(store_id, next_date)]))[(store_id, next_date)]
        # With a POS Day Close required, a day nothing arrived for reads Incomplete, not No data:
        # it is still an empty day, so judge it by what arrived.
        nothing_arrived = (
            state["transactions"] == 0 and state.get("day_close", {}).get("events", 0) == 0
        )
        if state["state"] == NO_DATA or nothing_arrived:
            return False
    existing = await lock_store_days(db, {(store_id, next_date)})
    if (store_id, next_date) in existing:
        return False
    day = StoreDay(id=str(uuid.uuid4()), store_id=store_id, business_date=next_date, status="Open")
    db.add(day)
    audit(
        db,
        "STORE_DAY_OPENED",
        None,
        "StoreDay",
        day.id,
        f"Store day {store_id}/{next_date} automatically opened after {closed_date} was closed",
        actor=actor,
        after={"store_id": store_id, "business_date": next_date, "trigger": "previous_day_closed"},
    )
    return True


def bank_settlement_window_date(now: datetime | None = None) -> str | None:
    """The window's start date when ``now`` is inside the end-of-day window, else None."""
    from zoneinfo import ZoneInfo

    local = (now or datetime.now(UTC)).astimezone(ZoneInfo(BANK_SETTLEMENT_WINDOW_TZ))
    hour, minute = (int(x) for x in BANK_SETTLEMENT_WINDOW_START.split(":"))
    start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for candidate in (start, start - timedelta(days=1)):  # window may run past midnight
        if candidate <= local < candidate + timedelta(minutes=BANK_SETTLEMENT_WINDOW_MINUTES):
            return candidate.date().isoformat()
    return None


async def sweep_once(session_factory=None, bank_settlement: bool = True) -> dict:
    """Close source-complete days, then reconcile yesterday and today's data.

    ``bank_settlement`` is False for sweeps outside the end-of-day window.
    """
    if session_factory is None:
        from database import async_session as session_factory
    today = datetime_today_utc()
    result = {}
    async with session_factory() as db:
        from apps.jobs.store_day_jobs import jobs_pipeline

        # Workers own settling and auditing in the jobs pipeline: no per-day work here, only the
        # bank-settlement enqueue and case escalations below, which are not store-day audits.
        days = () if await jobs_pipeline(db) else (today - timedelta(days=1), today)
        for day in days:
            try:
                result = await run_store_day_agent(db, day.isoformat())
                await db.commit()
            except Exception:
                await db.rollback()
                logger.exception("Scheduled Store Day processing failed for %s", day)
                result = {"business_date": day.isoformat(), "failed": 1}
                continue
            closed_ids = await closed_store_ids_for_date(db, day.isoformat())
            if not closed_ids:
                result["reconciliation"] = {
                    "deferred": True,
                    "reason": "Source day is not operationally closed",
                    "closed_stores": 0,
                }
                continue
            try:
                result["reconciliation"] = await reconciliation.reconcile(
                    db, day.isoformat(), store_ids=closed_ids
                )
                await db.commit()
            except Exception:
                await db.rollback()
                logger.exception("Scheduled post-close reconciliation failed for %s", day)
                result["reconciliation_error"] = "Reconciliation failed after Store Day processing"
            from apps.agents import agent_settings, investigation_service

            if (await agent_settings.load(db))["auto_investigate"]:
                await investigation_service.resume_waiting_cases(db, day.isoformat())
        from apps.agents.investigation_service import escalate_overdue_refund_evidence

        if bank_settlement:
            try:
                result["bank_settlement_reconciliation"] = await reconcile_recent_bank_settlements(
                    db, today
                )
            except Exception:
                await db.rollback()
                logger.exception("Scheduled bank settlement reconciliation failed")
                result["bank_settlement_reconciliation"] = {"failed": 1}

        try:
            result["case_escalations"] = await escalate_overdue_refund_evidence(db)
        except Exception:
            await db.rollback()
            logger.exception("Scheduled case evidence escalation failed")
            result["case_escalations"] = 0
    return result


async def reconcile_recent_bank_settlements(db: AsyncSession, today: date) -> dict:
    """Retry recent settlement dates independently of Store Day close and source imports."""
    if BANK_SETTLEMENT_RECHECK_DAYS < 1:
        return {"settlement_dates_checked": 0, "runs": []}
    first_date = (today - timedelta(days=BANK_SETTLEMENT_RECHECK_DAYS - 1)).isoformat()
    last_date = today.isoformat()
    scopes = (
        await db.execute(
            select(CanonicalTransaction.settlement_date, CanonicalTransaction.store_id)
            .where(
                CanonicalTransaction.source_lineage.in_((LINEAGE["Processor"], LINEAGE["Bank"])),
                CanonicalTransaction.settlement_date >= first_date,
                CanonicalTransaction.settlement_date <= last_date,
            )
            .distinct()
            .order_by(CanonicalTransaction.settlement_date, CanonicalTransaction.store_id)
        )
    ).all()
    from apps.ingest.auto_audit import investigate_bank_cases
    from apps.jobs.models import SWEEP
    from apps.jobs.store_day_jobs import enqueue_bank_settlement_jobs, jobs_pipeline

    if await jobs_pipeline(db):
        enqueued = await enqueue_bank_settlement_jobs(
            db, {(store_id, settlement_date) for settlement_date, store_id in scopes}, trigger=SWEEP
        )
        await db.commit()
        return {
            "settlement_dates_checked": len({settlement_date for settlement_date, _ in scopes}),
            "runs": [],
            "bank_settlement_jobs_enqueued": enqueued,
        }
    stores_by_date: dict[str, set[str]] = {}
    for settlement_date, store_id in scopes:
        stores_by_date.setdefault(settlement_date, set()).add(store_id)

    runs = []
    for settlement_date, store_ids in sorted(stores_by_date.items()):
        try:
            result = await reconciliation.reconcile_bank_settlements(
                db, settlement_date, store_ids=store_ids
            )
            await db.commit()
            result["case_investigation"] = await investigate_bank_cases(
                db, settlement_date, store_ids
            )
            runs.append({**result, "store_ids": sorted(store_ids)})
        except Exception as exc:
            await db.rollback()
            await reconciliation.record_failed_run(
                db,
                operation="bank-settlement",
                date_kind="settlement_date",
                run_date=settlement_date,
                store_ids=store_ids,
                error=exc,
            )
            logger.exception(
                "Scheduled bank settlement reconciliation failed for %s", settlement_date
            )
            runs.append({"settlement_date": settlement_date, "failed": 1})
    return {"settlement_dates_checked": len(runs), "runs": runs}


async def loop(session_factory=None, interval: float | None = None) -> None:
    """Run the store-day agent on a timer so it needs no import or batch to trigger it."""
    interval = SWEEP_INTERVAL_SECONDS if interval is None else interval
    last_bank_run: str | None = None
    while True:
        await asyncio.sleep(interval)
        try:
            window = bank_settlement_window_date()
            due = window is not None and window != last_bank_run
            result = await sweep_once(session_factory, bank_settlement=due)
            if due:
                last_bank_run = window
            if any(result.get(k) for k in ("opened", "totaled", "closed", "failed")):
                logger.info("Store-day agent sweep: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Store-day agent sweep failed")


def loop_enabled() -> bool:
    return os.getenv("NIMBUS_SCHEDULER", "1") != "0"
