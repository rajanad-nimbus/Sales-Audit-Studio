"""Which sources are on, and how each one may bring data in.

Per-source controls, kept in the database so IT can change them without a restart:
  enabled         master switch; off means nothing from this source is accepted, by any route
  in_daily_batch  the scheduled batch pulls this source
  manual_sync     a person may sync or upload it by hand
  require_day_close  POS store days need an explicit Day Close marker before completion
A source with no row behaves as it always did.
"""

import os

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.ingest.common import VALID_TYPES
from apps.ingest.models import SourceSetting

SOURCES = ("POS", "OMS", "POSControl", "OMSControl", "Processor", "Bank", "ERP", "Shopify")
END_OF_DAY, TRICKLE = "end-of-day", "trickle"
DEFAULT_POLL_MINUTES, MIN_POLL_MINUTES = 15, 5
PULLED = {"Shopify"}  # sources Nimbus fetches itself; the rest are delivered to it


async def lock_source_settings(
    db: AsyncSession, source: str, *, shared: bool = False
) -> SourceSetting | None:
    """Serialize setting changes and ingestion admission, including when no row exists yet."""
    if db.get_bind().dialect.name == "postgresql":
        lock_function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
        await db.execute(
            text(f"SELECT {lock_function}(hashtextextended(:key, 0))"),
            {"key": f"source-setting:{source}"},
        )
    query = (
        select(SourceSetting)
        .where(SourceSetting.source_system == source)
        .with_for_update(read=shared)
    )
    return (await db.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()


def shopify_configured() -> bool:
    """Match the adapter's minimum credentials before advertising Shopify as ready to pull."""
    has_store = bool(os.getenv("SHOPIFY_STORE_URL", "").strip())
    has_token = bool(os.getenv("SHOPIFY_ACCESS_TOKEN", "").strip())
    has_legacy_credentials = bool(os.getenv("SHOPIFY_API_KEY", "").strip()) and bool(
        os.getenv("SHOPIFY_API_PASSWORD", "").strip()
    )
    return has_store and (has_token or has_legacy_credentials)


def effective(source: str, row: SourceSetting | None) -> dict:
    if row is not None:
        return {
            "enabled": row.enabled,
            "in_daily_batch": (
                row.in_daily_batch if source not in {"OMS", "OMSControl"} else False
            ),
            "manual_sync": row.manual_sync,
            "require_day_close": row.require_day_close,
            "expected_delivery_count": row.expected_delivery_count,
            "delivery_mode": row.delivery_mode,
            "poll_interval_minutes": row.poll_interval_minutes,
            "sync_frequency": row.sync_frequency,
            "sync_time": row.sync_time,
            "sync_weekday": row.sync_weekday,
            "sync_timezone": row.sync_timezone,
            "store_day_cutoff_time": row.store_day_cutoff_time,
            "store_day_cutoff_timezone": row.store_day_cutoff_timezone,
            "last_scheduled_run_at": row.last_scheduled_run_at,
            "last_scheduled_status": row.last_scheduled_status,
            "last_scheduled_message": row.last_scheduled_message,
        }
    return {
        "enabled": True,
        # OMS transaction/control feeds can be uploaded, but no generic pull connector
        # exists. Keep them out of scheduled runs until a retailer adapter is configured.
        "in_daily_batch": (
            source not in {"Shopify", "OMS", "OMSControl"}
            or (source == "Shopify" and shopify_configured())
        ),
        "manual_sync": True,
        "require_day_close": False,
        "expected_delivery_count": None,
        "delivery_mode": END_OF_DAY,
        "poll_interval_minutes": DEFAULT_POLL_MINUTES,
        "sync_frequency": None,
        "sync_time": None,
        "sync_weekday": None,
        "sync_timezone": None,
        "store_day_cutoff_time": None,
        "store_day_cutoff_timezone": None,
        "last_scheduled_run_at": None,
        "last_scheduled_status": None,
        "last_scheduled_message": None,
    }


async def load(db: AsyncSession) -> dict[str, dict]:
    rows = {r.source_system: r for r in (await db.execute(select(SourceSetting))).scalars().all()}
    return {s: effective(s, rows.get(s)) for s in SOURCES}


def is_trickle(state: dict) -> bool:
    return state.get("delivery_mode") == TRICKLE


def expected_deliveries(state: dict) -> int | None:
    """The POS expected delivery count, which a trickle source (many small deliveries) never meets."""
    return None if is_trickle(state) else state["expected_delivery_count"]


async def batch_sources(db: AsyncSession) -> set[str]:
    return {s for s, v in (await load(db)).items() if v["enabled"] and v["in_daily_batch"]}


async def require_allowed(db: AsyncSession, source: str, *, manual: bool = False) -> None:
    """Refuse a route that would bring in a source that is switched off (or, for a manual route, not open to manual sync)."""
    if source not in VALID_TYPES:
        return  # the route reports its own unknown-source error
    state = (await load(db)).get(source) or effective(source, None)
    if not state["enabled"]:
        raise HTTPException(
            status_code=409,
            detail=f"{source} is switched off. Turn it on in Imports, Sources.",
        )
    if manual and not state["manual_sync"]:
        raise HTTPException(
            status_code=409,
            detail=f"Manual sync is switched off for {source}. Turn it on in Imports, Sources.",
        )
