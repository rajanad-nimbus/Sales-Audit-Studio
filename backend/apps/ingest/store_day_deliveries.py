"""One delivery per source, store and business date, each within the delivery limits.

The scheduled batch and the Shopify connector split what they fetch this way, so each Store
Day's records arrive, commit and checkpoint on their own. A Store Day too large for one
delivery is sent in pages. Records whose store or date cannot be read go in one delivery of
their own, where ingestion quarantines them as before.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from apps.ingest import service as ingest
from apps.ingest.limits import MAX_DELIVERY_BYTES, MAX_DELIVERY_RECORDS


@dataclass(frozen=True, slots=True)
class DeliveryPage:
    store_id: str | None
    business_date: str | None
    page: int
    records: list[dict]

    def delivery_id(self, prefix: str) -> str:
        if self.store_id is None and self.business_date is None:
            scope = "" if not self.records else "-unassigned"
        else:
            scope = f"-{self.store_id}-{self.business_date}"
        return f"{prefix}{scope}" + (f"-p{self.page}" if self.page > 1 else "")


def store_day_of(source: str, record: dict) -> tuple[str | None, str | None]:
    """The store and business date ingestion will file this record under, if it can read them."""
    store_id = record.get("store_id")
    parsed = ingest.prepare_record(source, record).parsed
    if not parsed or not isinstance(store_id, str) or not store_id:
        return None, None
    return store_id, parsed.get("business_date") or parsed["ts"].date().isoformat()


def delivery_pages(source: str, records: list[dict]) -> list[DeliveryPage]:
    """Group records by store-day in order of first appearance, then page each group."""
    groups: dict[tuple[str | None, str | None], list[dict]] = {}
    for record in records:
        groups.setdefault(store_day_of(source, record), []).append(record)
    if not groups:
        return [DeliveryPage(None, None, 1, [])]
    unreadable = groups.pop((None, None), None)
    if unreadable is not None:
        groups[(None, None)] = unreadable
    return [
        DeliveryPage(store_id, business_date, number, page)
        for (store_id, business_date), group in groups.items()
        for number, page in enumerate(_pages(group), 1)
    ]


def _pages(records: list[dict]):
    page: list[dict] = []
    size = 2  # the enclosing JSON brackets
    for record in records:
        encoded = len(json.dumps(record, separators=(",", ":"), ensure_ascii=False).encode())
        if page and (len(page) >= MAX_DELIVERY_RECORDS or size + encoded + 1 > MAX_DELIVERY_BYTES):
            yield page
            page, size = [], 2
        page.append(record)
        size += encoded + bool(len(page) > 1)
    yield page


async def ingest_store_day_deliveries(
    db,
    source: str,
    prefix: str,
    records: list[dict],
    *,
    before_each: Callable[[], Awaitable[None]] | None = None,
    after_each: Callable[[dict], Awaitable[None]] | None = None,
    store_days: set[tuple[str, str]] | None = None,
) -> dict:
    """Ingest each store-day delivery in turn and return the summed statistics.

    ``before_each`` runs before a delivery is ingested (a caller re-checks its source is still
    on); ``after_each`` gets the running totals once it is, to commit and checkpoint.
    ``store_days``, if given, collects the (store, date) of every delivery.
    """
    totals: dict[str, int] = {"deliveries": 0}
    for page in delivery_pages(source, records):
        if before_each is not None:
            await before_each()
        stats = await ingest.ingest(db, source, page.delivery_id(prefix), page.records)
        for key, value in stats.items():
            totals[key] = totals.get(key, 0) + value
        totals["deliveries"] += 1
        if store_days is not None and page.store_id is not None:
            store_days.add((page.store_id, page.business_date))
        if after_each is not None:
            await after_each(dict(totals))
    return totals
