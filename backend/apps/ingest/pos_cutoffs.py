"""Stores whose POS does not send a Day Close marker end their store day at a configured cutoff instead.

Every other store's POS sends Day Close, and its store day waits for that marker. Store days stay independent:
a cutoff only decides when one store's own business date is finished.
"""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.ingest.models import StorePosCutoff

CUTOFF_DAYS = {"same": "on the business date", "next": "the day after the business date"}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def view(row: StorePosCutoff) -> dict:
    return {
        "store_id": row.store_id,
        "cutoff_time": row.cutoff_time,
        "cutoff_day": row.cutoff_day,
        "cutoff_timezone": row.cutoff_timezone,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def validate(cutoff_time: str, cutoff_day: str, cutoff_timezone: str) -> tuple[str, str, str]:
    """Normalize a cutoff, or raise ValueError with a message for the person setting it."""
    cutoff_time = (cutoff_time or "").strip()
    if not _TIME.match(cutoff_time):
        raise ValueError("Cutoff time must be HH:MM in 24-hour time")
    if cutoff_day not in CUTOFF_DAYS:
        raise ValueError("Cutoff day must be 'same' (the business date) or 'next' (the day after)")
    cutoff_timezone = (cutoff_timezone or "").strip()
    try:
        ZoneInfo(cutoff_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            "Cutoff timezone must be a valid IANA timezone, such as America/New_York"
        ) from None
    return cutoff_time, cutoff_day, cutoff_timezone


def cutoff_at(business_date: str, cutoff: dict) -> datetime:
    """The moment a store day ends under its POS cutoff."""
    day = date.fromisoformat(business_date)
    if cutoff["cutoff_day"] == "next":
        day += timedelta(days=1)
    return datetime.combine(
        day, time.fromisoformat(cutoff["cutoff_time"]), tzinfo=ZoneInfo(cutoff["cutoff_timezone"])
    )


def describe(cutoff: dict) -> str:
    """e.g. "06:00 the day after the business date, America/New_York"."""
    return (
        f"{cutoff['cutoff_time']} {CUTOFF_DAYS[cutoff['cutoff_day']]}, {cutoff['cutoff_timezone']}"
    )


async def load(db: AsyncSession, store_ids: set[str] | None = None) -> dict[str, dict]:
    query = select(StorePosCutoff)
    if store_ids is not None:
        if not store_ids:
            return {}
        query = query.where(StorePosCutoff.store_id.in_(store_ids))
    return {row.store_id: view(row) for row in (await db.execute(query)).scalars()}
