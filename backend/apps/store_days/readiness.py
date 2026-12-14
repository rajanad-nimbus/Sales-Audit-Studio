"""Store-day readiness, worked out from facts already on file.

``StoreDay.status`` records the lifecycle (Open, Auditing, Closed, Reopened). It cannot
also say whether the data is all here, whether the audit is clean and whether the day
was exported, so those three are derived here every time they are read. Nothing is
stored, so they cannot drift from the records they describe.
"""

import json
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, exists, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.models import Case
from apps.cases.models import Exception as ExceptionRow
from apps.controls.foundation.models import FoundationReference
from apps.exports.models import ExportBatch, ExportItem
from apps.ingest import pos_cutoffs, source_settings
from apps.ingest.common import LINEAGE
from apps.ingest.models import PosDeliveryReceipt, RegisterEvent, SourceRecord
from apps.ingest.pos_formats.standard import DAY_CLOSE
from apps.ingest.sequence import find_gaps, undismissed_gaps
from apps.operations.models import BatchRun
from apps.security import scope
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.variances import evaluate_days, unresolved
from apps.totals.models import SalesAuditErrorDefinition
from apps.transactions.models import CanonicalTransaction
from apps.transactions.scope import counts_in_audit

Key = tuple[str, str]  # (store_id, business_date)
CHUNK = 250
GAP_ERRORS = ("INCOMPLETE_FEED", "MISSING_TRAN_BIG_GAP", "SHOPIFY_INCOMPLETE_FEED")
SALES_LINEAGE = (LINEAGE["POS"], LINEAGE["OMS"], LINEAGE["Shopify"])

# Ingest
COMPLETE = "Complete"
INCOMPLETE = "Incomplete"
NOT_RECONCILED = "Not reconciled"
NO_CONTROL = "No control total"
NO_DATA = "No data"
CONTROL_VARIANCE = "Control variance"
# Audit
NOT_TOTALED = "Not totaled"
OUT_OF_DATE = "Out of date"
NEEDS_ATTENTION = "Needs attention"
CLEAN = "Clean"
# Export
NOT_EXPORTED = "Not exported"
EXPORTING = "In progress"
EXPORTED = "Exported"
FINAL = "Final"
READY_FOR_IMPORT = "Ready for Import"
LOADING = "Loading"
PARTIALLY_LOADED = "Partially Loaded"
FULLY_LOADED = "Fully Loaded"


def chunks(keys: list[Key]):
    for offset in range(0, len(keys), CHUNK):
        yield keys[offset : offset + CHUNK]


async def manifests_by_key(db: AsyncSession, keys: list[Key]) -> dict[Key, dict[str, set[str]]]:
    """Statuses of POS/OMS control manifests and Shopify day totals for each store day."""
    if not keys:
        return {}
    wanted = set(keys)
    dates = sorted({business_date for _store, business_date in keys})
    start = datetime.combine(date.fromisoformat(dates[0]), time.min, tzinfo=UTC)
    end = datetime.combine(date.fromisoformat(dates[-1]), time.min, tzinfo=UTC) + timedelta(days=1)
    found: dict[Key, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    rows = await db.execute(
        select(SourceRecord.payload, SourceRecord.status).where(
            SourceRecord.source_system == "POSControl",
            SourceRecord.status.in_(("Archived", "Processed")),
            SourceRecord.source_event_time >= start,
            SourceRecord.source_event_time < end,
        )
    )
    oms_controls = await db.execute(
        select(SourceRecord.payload, SourceRecord.status).where(
            SourceRecord.source_system == "OMSControl",
            SourceRecord.status.in_(("Archived", "Processed")),
            SourceRecord.source_event_time >= start,
            SourceRecord.source_event_time < end,
        )
    )
    # Shopify reports a day total instead of a manifest; it is stamped at the day's first instant.
    midnights = [datetime.combine(date.fromisoformat(day), time.min, tzinfo=UTC) for day in dates]
    day_totals = []
    for offset in range(0, len(midnights), CHUNK):
        day_totals.extend(
            await db.execute(
                select(SourceRecord.payload, SourceRecord.status).where(
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.status.in_(("Archived", "Processed")),
                    SourceRecord.source_event_time.in_(midnights[offset : offset + CHUNK]),
                )
            )
        )
    source_rows = [
        *((payload, status, "POS") for payload, status in rows),
        *((payload, status, "OMS") for payload, status in oms_controls),
        *((payload, status, "Shopify") for payload, status in day_totals),
    ]
    for payload, status, source in source_rows:
        try:
            content = json.loads(payload)
            key = (content["store_id"], str(content["business_date"])[:10])
        except (ValueError, KeyError, TypeError):
            continue
        if content.get("record_type", "DayTotal") != "DayTotal":
            continue
        if key in wanted:
            found[key][source].add(status)
    return found


async def transaction_counts(db: AsyncSession, keys: list[Key]) -> dict[Key, dict[str, int]]:
    counts: dict[Key, dict[str, int]] = defaultdict(dict)
    source_by_lineage = {lineage: source for source, lineage in LINEAGE.items()}
    for batch in chunks(keys):
        rows = await db.execute(
            select(
                CanonicalTransaction.store_id,
                CanonicalTransaction.business_date,
                CanonicalTransaction.source_lineage,
                func.count(),
            )
            .where(
                CanonicalTransaction.source_lineage.in_(SALES_LINEAGE),
                counts_in_audit(),
                tuple_(CanonicalTransaction.store_id, CanonicalTransaction.business_date).in_(
                    batch
                ),
            )
            .group_by(
                CanonicalTransaction.store_id,
                CanonicalTransaction.business_date,
                CanonicalTransaction.source_lineage,
            )
        )
        # Keep the source dimension so a POS control cannot certify OMS or Shopify data.
        # Group by it in SQL and accumulate each source independently.
        for store, day, source_lineage, count in rows:
            source = source_by_lineage.get(source_lineage)
            if source in {"POS", "OMS", "Shopify"}:
                counts[(store, day)][source] = count
    return counts


def case_blocks_close():
    """A case holds the day open unless every exception on it is a warning (close_impact "No").

    Mirrors Oracle, where only fatal errors block the audit and warnings do not. A case with
    no exceptions at all still blocks, since nothing says it is harmless.
    """
    has = select(ExceptionRow.id).where(ExceptionRow.case_id == Case.id)
    return or_(
        ~exists(has),
        exists(has.where(ExceptionRow.close_impact != "No")),
    )


async def open_case_counts(db: AsyncSession, keys: list[Key]) -> dict[Key, int]:
    counts: dict[Key, int] = {}
    for batch in chunks(keys):
        rows = await db.execute(
            select(Case.store_id, Case.business_date, func.count())
            .where(
                tuple_(Case.store_id, Case.business_date).in_(batch),
                Case.status != "Closed",
                case_blocks_close(),
            )
            .group_by(Case.store_id, Case.business_date)
        )
        counts.update({(store, day): count for store, day, count in rows})
    return counts


async def pending_error_authorities(db: AsyncSession, keys: list[Key]) -> dict[Key, set[str]]:
    """Authorities of unresolved, close-impacting errors by store day.

    An override request remains unresolved until its independent Finance approval, so its
    original requester authority still owns the pending work.
    """
    authorities: dict[Key, set[str]] = defaultdict(set)
    for batch in chunks(keys):
        rows = await db.execute(
            select(
                Case.store_id,
                Case.business_date,
                ExceptionRow.exception_type,
                ExceptionRow.override_requested_by,
                SalesAuditErrorDefinition.override_authority,
            )
            .join(ExceptionRow, ExceptionRow.case_id == Case.id)
            .outerjoin(
                SalesAuditErrorDefinition,
                SalesAuditErrorDefinition.code == ExceptionRow.exception_type,
            )
            .where(
                tuple_(Case.store_id, Case.business_date).in_(batch),
                Case.status != "Closed",
                ExceptionRow.close_impact != "No",
                ExceptionRow.status.not_in(("Overridden", "Closed", "Resolved")),
            )
        )
        for store_id, business_date, _code, override_requested_by, configured_authority in rows:
            key = (store_id, business_date)
            authority = configured_authority or "HQ"
            authority_pending = (
                "HQ" if authority == "Both" or override_requested_by is not None else authority
            )
            authorities[key].add(authority_pending)
    return authorities


async def missing_data_errors(db: AsyncSession, keys: list[Key]) -> set[Key]:
    """Store days with an open error saying transactions are missing."""
    gaps: set[Key] = set()
    for batch in chunks(keys):
        rows = await db.execute(
            select(Case.store_id, Case.business_date)
            .join(ExceptionRow, ExceptionRow.case_id == Case.id)
            .where(
                tuple_(Case.store_id, Case.business_date).in_(batch),
                Case.status != "Closed",
                ExceptionRow.exception_type.in_(GAP_ERRORS),
            )
            .distinct()
        )
        gaps.update((store, day) for store, day in rows)
    return gaps


async def export_states(db: AsyncSession, keys: list[Key]) -> dict[Key, dict]:
    """How far each store day's records have gone through export."""
    result: dict[Key, dict] = {}
    for batch in chunks(keys):
        rows = await db.execute(
            select(
                ExportItem.store_id,
                ExportItem.business_date,
                ExportItem.state,
                ExportBatch.status,
                func.count(),
            )
            .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
            .where(tuple_(ExportItem.store_id, ExportItem.business_date).in_(batch))
            .group_by(
                ExportItem.store_id, ExportItem.business_date, ExportItem.state, ExportBatch.status
            )
        )
        tally: dict[Key, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for store, day, item_state, batch_status, count in rows:
            counts = tally[(store, day)]
            counts["records"] += count
            if item_state != "Delivered":
                counts["pending"] += count
            elif batch_status == "Acknowledged":
                counts["acknowledged"] += count
        for key, counts in tally.items():
            records = counts["records"]
            if counts["pending"]:
                state = EXPORTING
            elif counts["acknowledged"] == records:
                state = FINAL
            else:
                state = EXPORTED
            result[key] = {
                "state": state,
                "records": records,
                "pending": counts["pending"],
                "acknowledged": counts["acknowledged"],
            }
    return result


async def unresolved_sequence_gap_counts(db: AsyncSession, days: list[StoreDay]) -> dict[Key, int]:
    """Count current register-number gaps, excluding the latest audited dismissals."""
    if not days:
        return {}
    day_by_key = {(day.store_id, day.business_date): day for day in days}
    gaps: dict[Key, dict[str, list[int]]] = {}
    for batch in chunks(list(day_by_key)):
        raw = await find_gaps(db, day_keys=set(batch))
        gaps.update(await undismissed_gaps(db, raw))
    counts = {key: 0 for key in day_by_key}
    for key, registers in gaps.items():
        if key not in day_by_key:
            continue
        counts[key] = sum(len(numbers) for numbers in registers.values())
    return counts


def ingest_view(
    source_transactions: dict[str, int],
    source_manifest_statuses: dict[str, set[str]],
    gap_open: bool,
    has_register_activity: bool = False,
    control_variance_open: bool = False,
) -> dict:
    transactions = sum(source_transactions.values())
    if gap_open:
        state, detail = INCOMPLETE, "Fewer transactions arrived than the store's control total"
    elif any("Archived" in statuses for statuses in source_manifest_statuses.values()):
        state, detail = NOT_RECONCILED, "A source control total is awaiting reconciliation"
    elif control_variance_open:
        state, detail = CONTROL_VARIANCE, "Reconciliation found a source control total variance"
    elif any(
        count > 0 and not source_manifest_statuses.get(source)
        for source, count in source_transactions.items()
    ):
        state, detail = NO_CONTROL, "Transactions arrived without a matching source control total"
    elif any("Processed" in statuses for statuses in source_manifest_statuses.values()):
        state, detail = COMPLETE, "Transactions match the store's control total"
    elif source_manifest_statuses:
        state, detail = NOT_RECONCILED, "Control total received; reconciliation has not run"
    elif transactions:
        state, detail = NO_CONTROL, "Transactions arrived but no control total to check them"
    elif has_register_activity:
        state, detail = NO_CONTROL, "Register activity arrived without a sales control total"
    else:
        state, detail = NO_DATA, "No transactions or control total yet"
    return {"state": state, "transactions": transactions, "detail": detail}


async def source_control_variance_days(db: AsyncSession, keys: list[Key]) -> set[Key]:
    """Find open source-to-sales amount variances independently of the Store Day close gate."""
    if not keys:
        return set()
    rows = await db.execute(
        select(Case.store_id, Case.business_date)
        .join(ExceptionRow, ExceptionRow.case_id == Case.id)
        .where(
            tuple_(Case.store_id, Case.business_date).in_(keys),
            Case.status != "Closed",
            ExceptionRow.status == "Open",
            ExceptionRow.exception_type.in_(
                ("BALANCING_VARIANCE", "SHOPIFY_EOD_TOTAL_MISMATCH")
            ),
            ExceptionRow.source_system.in_(("Reconciliation", "POSControl", "OMSControl")),
        )
        .distinct()
    )
    return set(rows.all())


async def day_close_markers(db: AsyncSession, keys: list[Key]) -> dict[Key, dict]:
    """Count POS activity and check every configured or observed register's Day Close marker."""
    result: dict[Key, dict] = {}
    closed_by_register: dict[Key, dict[str, bool]] = defaultdict(dict)
    store_ids = {store for store, _business_date in keys}
    expected_by_store: dict[str, list[str]] = {}
    if store_ids:
        store_rows = await db.execute(
            select(FoundationReference.code, FoundationReference.attributes).where(
                FoundationReference.category == "Store",
                FoundationReference.active.is_(True),
                FoundationReference.code.in_(store_ids),
            )
        )
        for store, attributes in store_rows:
            configured = (
                attributes.get("expected_pos_registers")
                if isinstance(attributes, dict)
                else None
            )
            if isinstance(configured, list):
                expected = sorted(
                    {
                        value.strip()
                        for value in configured
                        if isinstance(value, str) and value.strip()
                    }
                )
                if expected:
                    expected_by_store[store] = expected
    for batch in chunks(keys):
        rows = await db.execute(
            select(
                RegisterEvent.store_id,
                RegisterEvent.business_date,
                RegisterEvent.register_id,
                func.count(),
                func.sum(case((RegisterEvent.event_type == DAY_CLOSE, 1), else_=0)),
            )
            .where(tuple_(RegisterEvent.store_id, RegisterEvent.business_date).in_(batch))
            .group_by(
                RegisterEvent.store_id, RegisterEvent.business_date, RegisterEvent.register_id
            )
        )
        for store, business_date, register_id, event_count, marker_count in rows:
            key = (store, business_date)
            totals = result.setdefault(
                key, {"events": 0, "markers": 0, "registers": 0, "closed_registers": 0}
            )
            totals["events"] += event_count
            markers = marker_count or 0
            totals["markers"] += markers
            if register_id is not None:
                closed_by_register[key][register_id] = markers > 0
    for store, business_date in keys:
        key = (store, business_date)
        expected = expected_by_store.get(store, [])
        if expected:
            totals = result.setdefault(
                key, {"events": 0, "markers": 0, "registers": 0, "closed_registers": 0}
            )
            closed = closed_by_register.get(key, {})
            missing = [register for register in expected if not closed.get(register, False)]
            totals["registers"] = len(expected)
            totals["closed_registers"] = len(expected) - len(missing)
            totals["expected_register_ids"] = expected
            totals["missing_register_ids"] = missing
            totals["markers_complete"] = int(not missing)
        elif key in result:
            totals = result[key]
            closed = closed_by_register.get(key, {})
            totals["registers"] = len(closed)
            totals["closed_registers"] = sum(closed.values())
            totals["markers_complete"] = int(
                totals["markers"] > 0
                and (
                    totals["registers"] == 0
                    or totals["closed_registers"] == totals["registers"]
                )
            )
    return result


async def pos_delivery_counts(db: AsyncSession, keys: list[Key]) -> dict[Key, int]:
    counts: dict[Key, int] = {}
    for batch in chunks(keys):
        rows = await db.execute(
            select(
                PosDeliveryReceipt.store_id,
                PosDeliveryReceipt.business_date,
                func.count(PosDeliveryReceipt.delivery_id),
            )
            .where(tuple_(PosDeliveryReceipt.store_id, PosDeliveryReceipt.business_date).in_(batch))
            .group_by(PosDeliveryReceipt.store_id, PosDeliveryReceipt.business_date)
        )
        counts.update({(store, day): count for store, day, count in rows})
    return counts


def with_day_close(
    ingest: dict,
    counts: dict[str, int] | None,
    *,
    required: bool = False,
    pos_transactions: int = 0,
    expected_delivery_count: int | None = None,
    received_delivery_count: int = 0,
    pos_control: bool = False,
    pos_cutoff: dict | None = None,
) -> dict:
    """Expose the POS close marker separately from transaction/control-total completeness.

    A store with a POS cutoff never sends Day Close, so the marker is not required for it. Nor is it
    required when POS sent nothing for the day (an online-only day), unless an expected register
    roster says registers must close anyway; this matches `source_day_boundary_ready`.
    """
    events = counts["events"] if counts else 0
    pos_expected = bool(
        events
        or pos_transactions
        or pos_control
        or (counts and counts.get("expected_register_ids"))
    )
    required = required and pos_cutoff is None and pos_expected
    markers = counts["markers"] if counts else 0
    registers = counts.get("registers", 0) if counts else 0
    closed_registers = counts.get("closed_registers", 0) if counts else 0
    markers_complete = bool(
        markers and (counts.get("markers_complete", int(markers > 0)) if counts else 1)
    )
    delivery_complete = (
        expected_delivery_count is None or received_delivery_count >= expected_delivery_count
    )
    boundary_complete = markers_complete and delivery_complete
    state = "Not provided" if events == 0 else "Received" if boundary_complete else "Not received"
    day_close = {
        "state": state,
        "events": events,
        "markers": markers,
        "registers": registers,
        "closed_registers": closed_registers,
        "markers_complete": markers_complete,
        "pos_transactions": pos_transactions,
        "required": required,
        "expected_deliveries": expected_delivery_count,
        "received_deliveries": received_delivery_count,
        "deliveries_complete": delivery_complete,
        "pos_control": pos_control,
        "pos_cutoff": pos_cutoff,
    }
    if counts and "expected_register_ids" in counts:
        day_close["expected_register_ids"] = counts["expected_register_ids"]
        day_close["missing_register_ids"] = counts["missing_register_ids"]
    result = {
        **ingest,
        "day_close": day_close,
    }
    if required and not boundary_complete:
        result["state"] = INCOMPLETE
        missing = (
            f"Waiting for POS deliveries ({received_delivery_count}/{expected_delivery_count})"
            if markers_complete and expected_delivery_count is not None and not delivery_complete
            else pos_day_close_missing_detail(counts)
        )
        result["detail"] = f"{ingest['detail']}; {missing}" if ingest["detail"] else missing
    return result


def pos_day_close_missing_detail(counts: dict | None) -> str:
    missing = counts.get("missing_register_ids", []) if counts else []
    if missing:
        return f"Waiting for POS Day Close from registers: {', '.join(missing)}"
    return "Required POS Day Close marker has not been received"


ONLINE_SOURCES = ("Shopify", "OMS")


def online_cutoff(source: str, config: dict) -> tuple[str | None, str | None]:
    """An online source's Store Day cutoff time and timezone, as configured."""
    cutoff_time = config.get("store_day_cutoff_time")
    cutoff_timezone = config.get("store_day_cutoff_timezone")
    # Existing daily Shopify schedules remain a compatibility fallback for records
    # created before the independent cutoff fields were introduced.
    if source == "Shopify" and not cutoff_time and config.get("sync_frequency") == "daily":
        cutoff_time = config.get("sync_time")
        cutoff_timezone = config.get("sync_timezone")
    return cutoff_time, cutoff_timezone


def time_boundaries(
    business_date: str, *, source_settings_by_name: dict[str, dict], pos_cutoff: dict | None
) -> list[datetime]:
    """Every moment at which this day's source boundary can be met by time passing alone.

    The configured online cutoffs, the store's POS cutoff, and the end of the business date
    (after which received data counts as a completed day). Data arriving is an event of its own.
    """
    day = date.fromisoformat(business_date)
    moments = [datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)]
    if pos_cutoff:
        moments.append(pos_cutoffs.cutoff_at(business_date, pos_cutoff))
    for source in ONLINE_SOURCES:
        config = source_settings_by_name.get(source, {})
        cutoff_time, cutoff_timezone = online_cutoff(source, config)
        if cutoff_time and cutoff_timezone:
            moments.append(
                datetime.combine(
                    day, time.fromisoformat(cutoff_time), tzinfo=ZoneInfo(cutoff_timezone)
                )
            )
    return moments


async def online_store_ids(db: AsyncSession, store_ids: set[str]) -> set[str]:
    """Stores flagged `online_store` in Foundation Data. Every other store is a physical store."""
    if not store_ids:
        return set()
    online: set[str] = set()
    for batch in chunks(sorted(store_ids)):
        rows = await db.execute(
            select(FoundationReference.code, FoundationReference.attributes).where(
                FoundationReference.category == "Store",
                FoundationReference.active.is_(True),
                FoundationReference.code.in_(batch),
            )
        )
        online.update(
            code
            for code, attributes in rows
            if isinstance(attributes, dict) and attributes.get("online_store") is True
        )
    return online


def source_day_boundary_ready(
    ingest: dict,
    *,
    source_settings_by_name: dict[str, dict],
    business_date: str,
    now: datetime | None = None,
    online_store: bool = True,
) -> tuple[bool, str]:
    """Whether the source has declared the operational end of this business day.

    `online_store` is False for a physical store (sells through POS only): an online source's
    cutoff is then no boundary for it, so it is not held for a channel it does not have. Online
    data that has nevertheless arrived for the store stays in scope. The default keeps the
    behaviour of callers that do not know the store.

    POS uses its explicit Day Close event when configured. Online sources use their configured
    daily cutoff time and timezone, independent of source delivery schedules. Reconciliation
    state is deliberately not consulted here; it is downstream and may raise cases after close.
    """
    now = now or datetime.now(UTC)
    day_close = ingest.get("day_close", {})
    pos = source_settings_by_name.get("POS", {})
    require_register_close = pos.get("require_day_close") or bool(
        day_close.get("expected_register_ids")
    )
    marker_count = day_close.get("markers", 0)
    marker_complete = day_close.get(
        "markers_complete",
        bool(marker_count)
        and (
            day_close.get("registers", 0) == 0
            or day_close.get("closed_registers", 0) == day_close.get("registers", 0)
        ),
    )
    boundaries: list[str] = []
    cutoff = day_close.get("pos_cutoff")
    # POS is expected once it has sent anything for the day, including only its control total. A store
    # whose POS sends nothing at all must not be closed by another source's boundary alone.
    pos_expected = bool(
        day_close.get("events") or day_close.get("pos_transactions") or day_close.get("pos_control")
    )
    if cutoff:
        # This store's POS never sends Day Close: its configured cutoff ends the day.
        if now < pos_cutoffs.cutoff_at(business_date, cutoff):
            return False, f"POS cutoff is {pos_cutoffs.describe(cutoff)}"
        boundaries.append(f"POS cutoff reached ({pos_cutoffs.describe(cutoff)})")
    elif day_close.get("missing_register_ids"):
        return False, pos_day_close_missing_detail(day_close)
    elif pos_expected:
        if require_register_close and not marker_complete:
            return False, pos_day_close_missing_detail(day_close)
        expected_deliveries = source_settings.expected_deliveries(
            {"delivery_mode": pos.get("delivery_mode"), "expected_delivery_count": pos.get("expected_delivery_count")}
        )
        received_deliveries = day_close.get("received_deliveries", 0)
        if (
            require_register_close
            and expected_deliveries is not None
            and received_deliveries < expected_deliveries
        ):
            return False, f"Waiting for POS deliveries ({received_deliveries}/{expected_deliveries})"
        if marker_complete:
            boundaries.append("POS Day Close received for all active registers")
        elif day_close.get("pos_transactions") and business_date < now.date().isoformat():
            boundaries.append("POS source data received for a completed business date")
        elif require_register_close:
            return False, "Waiting for POS Day Close"
        else:
            return False, "Waiting for POS sales data"

    online_sources = (
        ("Shopify", bool(ingest.get("shopify_transactions", 0) or ingest.get("shopify_day_total"))),
        ("OMS", bool(ingest.get("oms_transactions", 0) or ingest.get("oms_control"))),
    )
    for source, present in online_sources:
        config = source_settings_by_name.get(source, {})
        cutoff_time, cutoff_timezone = online_cutoff(source, config)
        cutoff_configured = bool(cutoff_time and cutoff_timezone)
        # An explicit cutoff is itself the boundary for an online source, including
        # days with zero sales and no imported day-total record. A disabled empty
        # source contributes no boundary; already received data remains in scope.
        if not present and (
            not online_store or not (config.get("enabled", True) and cutoff_configured)
        ):
            continue
        if not cutoff_time or not cutoff_timezone:
            return False, f"Configure an online Store Day cutoff for {source}"
        zone = ZoneInfo(cutoff_timezone)
        cutoff = datetime.combine(
            date.fromisoformat(business_date),
            time.fromisoformat(cutoff_time),
            tzinfo=zone,
        )
        if now.astimezone(zone) < cutoff:
            return False, f"{source} Store Day cutoff is {cutoff_time} {zone.key}"
        boundaries.append(f"{source} Store Day cutoff reached at {cutoff_time} {zone.key}")

    if boundaries:
        return True, "; ".join(boundaries)

    if require_register_close:
        return False, pos_day_close_missing_detail(day_close)
    # Non-POS sources without an explicit cutoff retain the legacy rule: data must at
    # least be present and the business date must have elapsed.
    if ingest.get("transactions", 0) and business_date < now.date().isoformat():
        return True, "Source data received for a completed business date"
    return False, "Waiting for the source day boundary"


async def ingest_states(db: AsyncSession, keys: list[Key]) -> dict[Key, dict]:
    manifests = await manifests_by_key(db, keys)
    counts = await transaction_counts(db, keys)
    gaps = await missing_data_errors(db, keys)
    control_variances = await source_control_variance_days(db, keys)
    markers = await day_close_markers(db, keys)
    deliveries = await pos_delivery_counts(db, keys)
    source_config = await source_settings.load(db)
    cutoffs = await pos_cutoffs.load(db, {store for store, _business_date in keys})
    require_day_close = source_config["POS"]["require_day_close"]
    expected_delivery_count = source_settings.expected_deliveries(source_config["POS"])
    return {
        key: with_day_close(
            {
                **ingest_view(
                    counts.get(key, {}),
                    manifests.get(key, {}),
                    key in gaps,
                    bool(markers.get(key, {}).get("events")),
                    key in control_variances,
                ),
                "shopify_transactions": counts.get(key, {}).get("Shopify", 0),
                "shopify_day_total": bool(manifests.get(key, {}).get("Shopify")),
                "oms_transactions": counts.get(key, {}).get("OMS", 0),
                "oms_control": bool(manifests.get(key, {}).get("OMS")),
            },
            markers.get(key),
            required=(
                require_day_close
                or bool(markers.get(key, {}).get("expected_register_ids"))
            ),
            pos_transactions=counts.get(key, {}).get("POS", 0),
            expected_delivery_count=expected_delivery_count,
            received_delivery_count=deliveries.get(key, 0),
            pos_control=bool(manifests.get(key, {}).get("POS")),
            pos_cutoff=cutoffs.get(key[0]),
        )
        for key in keys
    }


async def current_totals(db: AsyncSession, days: list[StoreDay]) -> dict[str, list[AuditTotal]]:
    totals: dict[str, list[AuditTotal]] = defaultdict(list)
    versions = [(day.id, day.audit_version) for day in days if day.audit_version > 0]
    for offset in range(0, len(versions), CHUNK):
        rows = await db.execute(
            select(AuditTotal).where(
                tuple_(AuditTotal.store_day_id, AuditTotal.audit_version).in_(
                    versions[offset : offset + CHUNK]
                ),
                AuditTotal.variance_amount.is_not(None),
            )
        )
        for total in rows.scalars():
            totals[total.store_day_id].append(total)
    return totals


async def readiness(
    db: AsyncSession, days: list[StoreDay], case_counts: dict[Key, int] | None = None
) -> dict[str, dict]:
    """Data, audit and export readiness for each store day, keyed by store-day id.

    Pass ``case_counts`` when the caller has already counted the open cases.
    """
    keys = [(day.store_id, day.business_date) for day in days]
    manifests = await manifests_by_key(db, keys)
    counts = await transaction_counts(db, keys)
    cases = case_counts if case_counts is not None else await open_case_counts(db, keys)
    pending_authorities = await pending_error_authorities(db, keys)
    from apps.jobs.failed_audits import audit_retry_blocker, failed_store_days

    failed_audit_jobs = await failed_store_days(db, keys)
    retotal_blocker = audit_retry_blocker("audit") if days else None
    gaps = await missing_data_errors(db, keys)
    control_variances = await source_control_variance_days(db, keys)
    markers = await day_close_markers(db, keys)
    deliveries = await pos_delivery_counts(db, keys)
    exports = await export_states(db, keys)
    sequence_gaps = await unresolved_sequence_gap_counts(db, days)
    running_dates = set(
        (
            await db.execute(
                select(BatchRun.business_date).where(
                    BatchRun.status == "Running",
                    BatchRun.business_date.in_({day.business_date for day in days}),
                )
            )
        ).scalars()
    ) if days else set()
    evaluations = await evaluate_days(db, days, await current_totals(db, days))
    online_stores = await online_store_ids(db, {day.store_id for day in days})
    source_config = await source_settings.load(db)
    cutoffs = await pos_cutoffs.load(db, {store for store, _business_date in keys})
    require_day_close = source_config["POS"]["require_day_close"]
    expected_delivery_count = source_settings.expected_deliveries(source_config["POS"])
    result = {}
    for day, key in zip(days, keys, strict=True):
        ingest = with_day_close(
            {
                **ingest_view(
                    counts.get(key, {}),
                    manifests.get(key, {}),
                    key in gaps,
                    bool(markers.get(key, {}).get("events")),
                    key in control_variances,
                ),
                "shopify_transactions": counts.get(key, {}).get("Shopify", 0),
                "shopify_day_total": bool(manifests.get(key, {}).get("Shopify")),
                "oms_transactions": counts.get(key, {}).get("OMS", 0),
                "oms_control": bool(manifests.get(key, {}).get("OMS")),
            },
            markers.get(key),
            required=(
                require_day_close
                or bool(markers.get(key, {}).get("expected_register_ids"))
            ),
            pos_transactions=counts.get(key, {}).get("POS", 0),
            expected_delivery_count=expected_delivery_count,
            received_delivery_count=deliveries.get(key, 0),
            pos_control=bool(manifests.get(key, {}).get("POS")),
            pos_cutoff=cutoffs.get(key[0]),
        )
        boundary_ready, boundary_detail = source_day_boundary_ready(
            ingest,
            source_settings_by_name=source_config,
            business_date=day.business_date,
            online_store=day.store_id in online_stores,
        )
        if day.business_date in running_dates and not boundary_ready:
            data_status = LOADING
            data_status_detail = "Source batch is processing this business date"
        elif boundary_ready:
            data_status = FULLY_LOADED
            data_status_detail = boundary_detail
        elif ingest["state"] == NO_DATA:
            data_status = READY_FOR_IMPORT
            data_status_detail = "No source data has been received for this Store Day"
        else:
            data_status = PARTIALLY_LOADED
            data_status_detail = "Source data has arrived; the source-day boundary is not complete"
        variances = len(unresolved(evaluations.get(day.id, {})))
        open_case_count = cases.get(key, 0)
        missing_transactions = sequence_gaps.get(key, 0)
        if day.audit_version < 1:
            audit_state, audit_detail = NOT_TOTALED, "Re-total the store day to calculate it"
        elif day.totals_stale:
            audit_state, audit_detail = OUT_OF_DATE, "New data or configuration since the totals"
        elif open_case_count or variances or missing_transactions:
            audit_state = NEEDS_ATTENTION
            audit_detail = ", ".join(
                part
                for part in (
                    f"{open_case_count} open case(s)" if open_case_count else "",
                    f"{variances} unexplained variance(s)" if variances else "",
                    f"{missing_transactions} unresolved transaction number gap(s)"
                    if missing_transactions
                    else "",
                )
                if part
            )
        else:
            audit_state, audit_detail = CLEAN, "No open errors or unexplained variances"
        audited = ingest["state"] == COMPLETE and audit_state == CLEAN
        if audit_state == CLEAN and not audited:
            audit_detail = "Totals are clean; source data is not confirmed complete"
        export = exports.get(
            key, {"state": NOT_EXPORTED, "records": 0, "pending": 0, "acknowledged": 0}
        )
        audit_status = {
            NOT_TOTALED: "Unaudited",
            OUT_OF_DATE: "Re-Totalling/Auditing Required",
            CLEAN: "Audited" if audited else "Totaled",
        }.get(audit_state)
        if audit_state == NEEDS_ATTENTION:
            authorities = pending_authorities.get(key, set())
            audit_status = (
                "Store Errors Pending"
                if "Store" in authorities and "HQ" not in authorities
                else "HQ Errors Pending"
                if authorities
                else "Store Errors Pending"
            )
        audit_failure = failed_audit_jobs.get(key)
        if audit_failure is not None:
            # A job for this store-day failed and none has succeeded since: say so over any
            # status the earlier audit left behind.
            audit_status = "Audit Failed"
            # Prior audit details may be stale or contradict the failed job. Current open
            # cases and other status details have their own readiness rows.
            audit_detail = retotal_blocker or audit_failure.strip() or "An audit job failed"
        overall_status = (
            "Sales Audit Complete"
            if audited
            else "Sales Audit In Progress"
        )
        operational_close_ready = (
            day.status != "Closed"
            and boundary_ready
            and day.audit_version > 0
            and not day.totals_stale
        )
        operational_close_blockers = []
        if not boundary_ready:
            operational_close_blockers.append(f"Source boundary: {boundary_detail}")
        if day.audit_version < 1:
            operational_close_blockers.append("Current Store Day totals have not been generated")
        elif day.totals_stale:
            operational_close_blockers.append("Current Store Day totals are stale")
        result[day.id] = {
            "data_status": data_status,
            "data_status_detail": data_status_detail,
            "ingest": ingest,
            "source_boundary": {"ready": boundary_ready, "detail": boundary_detail},
            "audit": {
                "state": audit_state,
                "audit_status": audit_status,
                "overall_status": overall_status,
                "open_cases": open_case_count,
                "unexplained_variances": variances,
                "missing_transactions": missing_transactions,
                "detail": audit_detail,
                "audit_failed": audit_failure is not None,
                "retotal_blocker": retotal_blocker,
                "audited": audited,
            },
            "export": export,
            # Store Day closure is the operational source-day transition. Audit
            # findings remain follow-up work and do not hold the close agent.
            "ready_to_close": operational_close_ready,
            "operational_close_ready": operational_close_ready,
            "operational_close_blockers": operational_close_blockers,
        }
    return result


async def audited_day_ids(db: AsyncSession, days: list[StoreDay]) -> set[str]:
    """Which of these Store Days are Audited right now."""
    audited: set[str] = set()
    for offset in range(0, len(days), 400):
        views = await readiness(db, days[offset : offset + 400])
        audited.update(day_id for day_id, view in views.items() if view["audit"]["audited"])
    return audited


def holding_back(view: dict) -> list[str]:
    """Audit/data reasons a downstream workflow may still need review."""
    reasons = []
    if view["ingest"]["state"] != COMPLETE:
        reasons.append(f"Source reconciliation: {view['ingest']['state']}")
    if view["audit"]["state"] != CLEAN:
        reasons.append(f"Audit: {view['audit']['detail'] or view['audit']['state']}")
    if view["export"]["state"] in (EXPORTING,):
        reasons.append(f"Export: {view['export']['pending']} record(s) awaiting delivery")
    return reasons


def operational_close_holding_back(view: dict) -> list[str]:
    """Only the source boundary and current totals can hold operational Store Day close."""
    return list(view.get("operational_close_blockers", []))


def data_quality(day: StoreDay, ingest_state: str, version: int) -> dict:
    """Whether the totals of one version can be treated as final."""
    if version != day.audit_version:
        return {"state": "Superseded", "detail": f"Version {day.audit_version} replaces it"}
    if day.totals_stale:
        return {"state": "Stale", "detail": "Data or configuration changed after calculation"}
    if ingest_state == COMPLETE:
        return {"state": "Final", "detail": "Built from data that matches the control total"}
    if ingest_state == INCOMPLETE:
        return {"state": "Partial", "detail": "Built from fewer transactions than expected"}
    return {"state": "Provisional", "detail": f"Data completeness unconfirmed ({ingest_state})"}


async def late_stores(db: AsyncSession, user: dict, business_date: str) -> tuple[int, list[dict]]:
    """Active stores whose data for a business date is not complete.

    Returns how many stores were expected, and one entry for each that is late.
    """
    stores = (
        (
            await db.execute(
                scope.restrict(
                    select(FoundationReference.code).where(
                        FoundationReference.category == "Store",
                        FoundationReference.active.is_(True),
                    ),
                    user,
                    FoundationReference.code,
                ).order_by(FoundationReference.code)
            )
        )
        .scalars()
        .all()
    )
    keys = [(store, business_date) for store in stores]
    ingest = await ingest_states(db, keys)
    opened = set(
        (
            await db.execute(
                select(StoreDay.store_id).where(
                    StoreDay.business_date == business_date, StoreDay.store_id.in_(stores)
                )
            )
        )
        .scalars()
        .all()
    )
    late = [
        {
            "store_id": store,
            "business_date": business_date,
            "store_day_open": store in opened,
            **ingest[(store, business_date)],
        }
        for store in stores
        if ingest[(store, business_date)]["state"] != COMPLETE
    ]
    return len(stores), late
