"""Request limits shared by interactive and scheduled ingestion entry points."""

from datetime import UTC, date, datetime, time, timedelta

MAX_DELIVERY_RECORDS = 50_000
MAX_DELIVERY_BYTES = 25 * 1024 * 1024
# A scheduled load (the batch API, a Shopify fetch) is split into store-day deliveries, each
# within the limits above; these bound the load as a whole: 100 stores of 10,000 a day.
MAX_BATCH_RECORDS = 1_000_000
MAX_BATCH_BYTES = 40 * MAX_DELIVERY_BYTES
MAX_RECONCILIATION_TRANSACTIONS = 50_000
# Return-link lookups search business dates this many days either side of the record they start
# from. Longer than the 13 months transactions stay online, so every retained sale is in reach.
RETURN_LINK_WINDOW_DAYS = 400


def return_link_window(business_dates) -> tuple[str, str]:
    """The first and last business date a return-link lookup searches, as ISO text."""
    parsed = [date.fromisoformat(str(value)[:10]) for value in business_dates]
    margin = timedelta(days=RETURN_LINK_WINDOW_DAYS)
    return (min(parsed) - margin).isoformat(), (max(parsed) + margin).isoformat()


def event_time_window(window: tuple[str, str]):
    """A business-date window as event times, two days wider each side for time zones."""
    first, last = (date.fromisoformat(value) for value in window)
    return (
        datetime.combine(first - timedelta(days=2), time.min, tzinfo=UTC),
        datetime.combine(last + timedelta(days=3), time.min, tzinfo=UTC),
    )
