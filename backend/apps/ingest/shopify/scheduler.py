"""Scheduled Shopify sync.

The nightly batch still relies on an external cron. This is the in-app schedule for Shopify: IT picks daily or weekly
and a time of day in Imports, Sources, and a loop started with the application pulls recent orders and refunds
when a run is due. Ingest de-duplicates by record identity, so overlapping windows are safe. A database lock keeps two
copies of the application from running the same sync.
"""

import asyncio
import logging
import os
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from database import async_session
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import text, update

from apps.ingest import auto_audit, reconciliation, source_settings, store_day_deliveries
from apps.ingest.models import SourceSetting
from apps.ingest.shopify import adapter as shopify_adapter

log = logging.getLogger(__name__)

SOURCE = "Shopify"
FREQUENCIES = ("daily", "weekly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TICK_SECONDS = 60
LOCK_KEY = "shopify-scheduled-sync"
ACTOR = "shopify-scheduler"


class SourceDisabledDuringSync(Exception):
    """The source was switched off while the connector was fetching its feed."""


def safe_failure_message(error: Exception) -> str:
    """Return a persisted sync status message without exception payload details."""
    if isinstance(error, SourceDisabledDuringSync):
        return "Shopify source disabled during sync"
    return shopify_adapter.safe_failure_message(error)


def parse_time(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def zone(row) -> ZoneInfo:
    return ZoneInfo(row.sync_timezone or "UTC")


def scheduled(row) -> bool:
    return bool(
        row is not None and row.enabled and row.sync_frequency in FREQUENCIES and row.sync_time
    )


def _occurrence(row, day) -> datetime:
    return datetime.combine(day, parse_time(row.sync_time), tzinfo=zone(row))


def _matches_day(row, day) -> bool:
    return row.sync_frequency == "daily" or day.weekday() == (row.sync_weekday or 0)


def previous_run(row, now: datetime) -> datetime | None:
    """The latest scheduled moment at or before now."""
    if not scheduled(row):
        return None
    today = now.astimezone(zone(row)).date()
    for back in range(0, 8):
        day = today - timedelta(days=back)
        if _matches_day(row, day) and _occurrence(row, day) <= now:
            return _occurrence(row, day)
    return None


def next_run(row, now: datetime) -> datetime | None:
    """The first scheduled moment after now."""
    if not scheduled(row):
        return None
    today = now.astimezone(zone(row)).date()
    for ahead in range(0, 9):
        day = today + timedelta(days=ahead)
        if _matches_day(row, day) and _occurrence(row, day) > now:
            return _occurrence(row, day)
    return None


def is_due(row, now: datetime) -> bool:
    """Due when a scheduled moment has passed since the last run. A schedule only counts from when it was saved."""
    if not scheduled(row) or row.last_scheduled_run_at is None:
        return False
    due_at = previous_run(row, now)
    return due_at is not None and row.last_scheduled_run_at < due_at


def lookback(row) -> timedelta:
    """How far back to pull: two periods, so a missed run or a late refund is still caught, within one day to one week."""
    period = timedelta(days=7 if row.sync_frequency == "weekly" else 1)
    return min(max(period * 2, timedelta(days=1)), timedelta(days=7))


def describe(row) -> str:
    if not scheduled(row):
        return "Off"
    when = f"{row.sync_time} {row.sync_timezone or 'UTC'}"
    return (
        f"Every day at {when}"
        if row.sync_frequency == "daily"
        else f"Every {WEEKDAYS[row.sync_weekday or 0]} at {when}"
    )


def connector_business_date(now: datetime, setting: SourceSetting | None) -> str:
    """Map a failed online sync to the latest business day whose cutoff has passed."""
    timezone = (
        setting.store_day_cutoff_timezone
        if setting and setting.store_day_cutoff_timezone
        else setting.sync_timezone
        if setting and setting.sync_timezone
        else "UTC"
    )
    local_now = now.astimezone(ZoneInfo(timezone))
    business_day = local_now.date()
    cutoff = setting.store_day_cutoff_time if setting else None
    if cutoff and local_now.time().replace(tzinfo=None) < parse_time(cutoff):
        business_day -= timedelta(days=1)
    return business_day.isoformat()


async def _claim(session_factory, now: datetime) -> tuple[datetime, datetime] | None:
    """Under a lock, decide whether a run is due and mark it started, so no other copy picks it up. Returns the window."""
    async with session_factory() as db:
        got = (
            await db.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": LOCK_KEY}
            )
        ).scalar()
        if not got or not source_settings.shopify_configured():
            return None
        row = await source_settings.lock_source_settings(db, SOURCE)
        if not scheduled(row):
            return None
        if (
            row.last_scheduled_run_at is None
        ):  # a schedule counts from when it was set, never backfills
            row.last_scheduled_run_at = now
            await db.commit()
            return None
        if not is_due(row, now):
            return None
        row.last_scheduled_run_at, row.last_scheduled_status, row.last_scheduled_message = (
            now,
            "Running",
            None,
        )
        window = (now - lookback(row), now)
        await db.commit()
        return window


async def _record_outcome(db, claimed_at: datetime, status: str, message: str) -> bool:
    """Update status only while the schedule still belongs to this claimed run."""
    updated = (
        await db.execute(
            update(SourceSetting)
            .where(
                SourceSetting.source_system == SOURCE,
                SourceSetting.last_scheduled_run_at == claimed_at,
                SourceSetting.last_scheduled_status == "Running",
            )
            .values(last_scheduled_status=status, last_scheduled_message=message[:255])
            .returning(SourceSetting.source_system)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    return updated is not None


async def _lock_enabled_source(db) -> None:
    """Serialize the final enabled check with source-setting updates through ingest commit."""
    row = await source_settings.lock_source_settings(db, SOURCE, shared=True)
    if row is not None and not row.enabled:
        raise SourceDisabledDuringSync(
            "Shopify was switched off while the scheduled sync was fetching data"
        )


async def run_if_due(session_factory=async_session, now: datetime | None = None) -> str | None:
    """Run the scheduled Shopify sync if it is due. Returns the outcome, or None when nothing was due."""
    now = now or utcnow()
    window = await _claim(session_factory, now)
    if window is None:
        return None
    store_id = os.getenv("SHOPIFY_STORE_ID", "SHOPIFY-MAIN")
    status, message = "Succeeded", ""
    needs_outcome_record = False
    sync_completed = False
    async with session_factory() as db:
        try:
            feed = await shopify_adapter.fetch_shopify_feed(
                store_id, created_at_min=window[0], created_at_max=window[1], day_totals=True
            )
            delivery = f"SHOPIFY-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"  # same shape as a manual sync; fits the audit column

            async def still_enabled() -> None:
                await _lock_enabled_source(db)

            async def commit_delivery(_totals: dict) -> None:
                await db.commit()

            # One delivery per store-day, each committed on its own; a large fetch arrives in
            # pages. The outcome is recorded once every delivery is in.
            stats = await store_day_deliveries.ingest_store_day_deliveries(
                db,
                SOURCE,
                delivery,
                feed.get(SOURCE, []),
                before_each=still_enabled,
                after_each=commit_delivery,
            )
            message = f"{stats['received']} received, {stats['canonical_created']} new, {stats['quarantined']} quarantined"
            audit(
                db,
                "SHOPIFY_SCHEDULED_SYNC",
                None,
                "ShopifySync",
                delivery,
                f"Scheduled Shopify sync: {message}",
                actor=ACTOR,
                after={
                    "source_system": SOURCE,
                    "store_id": store_id,
                    "window_start": window[0].isoformat(),
                    "window_end": window[1].isoformat(),
                    "status": status,
                },
            )
            await _record_outcome(db, now, status, message)
            await db.commit()
            sync_completed = True
        except Exception as exc:  # a failed run is recorded and retried at the next scheduled time; it must never stop the loop
            await db.rollback()
            status = "Skipped" if isinstance(exc, SourceDisabledDuringSync) else "Failed"
            message = safe_failure_message(exc)
            needs_outcome_record = True
            log.warning("Scheduled Shopify sync failed: %s", message)
        if sync_completed:
            try:
                automatic_audit = await auto_audit.reconcile_after_import(
                    db, SOURCE, feed.get(SOURCE, []), force=True
                )
                if automatic_audit and any(run.get("error") for run in automatic_audit["runs"]):
                    log.warning(
                        "Automatic audit had errors after scheduled Shopify sync: %s",
                        automatic_audit,
                    )
            except Exception:
                await db.rollback()
                log.exception("Post-import audit failed after successful Shopify sync")
    if needs_outcome_record:
        investigate_date = None
        async with session_factory() as db:
            claimed = await _record_outcome(db, now, status, message)
            if claimed:
                event = (
                    "SHOPIFY_SCHEDULED_SYNC_FAILED"
                    if status == "Failed"
                    else "SHOPIFY_SCHEDULED_SYNC_SKIPPED"
                )
                audit(
                    db,
                    event,
                    None,
                    "ShopifySync",
                    SOURCE,
                    f"Scheduled Shopify sync {status.lower()}: {message}"[:500],
                    actor=ACTOR,
                    after={
                        "source_system": SOURCE,
                        "store_id": store_id,
                        "window_start": window[0].isoformat(),
                        "window_end": window[1].isoformat(),
                        "status": status,
                    },
                )
                if status == "Failed":
                    setting = await db.get(SourceSetting, SOURCE)
                    investigate_date = connector_business_date(now, setting)
                    finding = (
                        "CONNECTOR_TIMEOUT",
                        store_id,
                        investigate_date,
                        Decimal("0.00"),
                        [],
                        None,
                        "SHOPIFY-SCHEDULED-SYNC",
                        "Shopify scheduled sync",
                        SOURCE,
                    )
                    try:
                        async with db.begin_nested():
                            await reconciliation.create_reconciliation_cases(db, [finding])
                    except Exception:
                        log.exception(
                            "Could not create connector failure case for %s/%s",
                            store_id,
                            investigate_date,
                        )
            await db.commit()
        if claimed and status == "Failed" and investigate_date:
            from apps.agents import agent_settings, investigation_service

            async with session_factory() as db:
                if (await agent_settings.load(db))["auto_investigate"]:
                    await investigation_service.auto_investigate(
                        db, investigate_date, store_ids={store_id}
                    )
                    await db.commit()
    return status


async def loop(session_factory=async_session, tick: float = TICK_SECONDS) -> None:
    """Check every minute whether a scheduled sync is due. Waits first, so start-up stays quick."""
    while True:
        await asyncio.sleep(tick)
        try:
            await run_if_due(session_factory)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Shopify scheduler tick failed")


def enabled() -> bool:
    return os.getenv("NIMBUS_SCHEDULER", "1") != "0"
