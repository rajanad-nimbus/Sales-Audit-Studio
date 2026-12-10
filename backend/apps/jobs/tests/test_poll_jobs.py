"""Trickle sources are polled by a job per source on their interval; imports enqueue no work."""

from datetime import UTC, datetime, timedelta

import pytest
from apps.ingest.models import SourceSetting
from apps.ingest.shopify import adapter as shopify_adapter
from apps.jobs.models import DONE, PENDING, AuditJob
from apps.jobs.store_day_jobs import POLL, enqueue_due_polls, run_poll
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.system.models import SystemOption
from models import CanonicalTransaction, SourceRecord
from sqlalchemy import func, select

NOW = datetime(2026, 10, 10, 12, tzinfo=UTC)


def option(value: str) -> SystemOption:
    return SystemOption(key="audit_pipeline", value=value, updated_at=NOW)


def trickle(minutes: int = 10, mode: str = "trickle", enabled: bool = True) -> SourceSetting:
    return SourceSetting(
        source_system="Shopify", delivery_mode=mode, poll_interval_minutes=minutes, enabled=enabled
    )


def order(n: int, store: str = "SHOP", day: str = "2026-10-10") -> dict:
    return {
        "source_record_id": f"SHOP-{n}",
        "record_type": "Order",
        "store_id": store,
        "event_time": f"{day}T10:00:00Z",
        "amount": "10.00",
        "currency": "USD",
        "payment_reference": f"order-{n}",
    }


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr("apps.ingest.source_settings.shopify_configured", lambda: True)


async def polls(db) -> list[AuditJob]:
    rows = await db.execute(
        select(AuditJob).where(AuditJob.kind == POLL).order_by(AuditJob.enqueued_at)
    )
    return list(rows.scalars())


def test_a_trickle_source_gets_one_poll_job_per_interval():
    async def scenario(db):
        db.add_all([option("jobs"), trickle(10)])
        await db.commit()
        first = await enqueue_due_polls(db, now=NOW)
        await db.commit()
        again = await enqueue_due_polls(db, now=NOW + timedelta(minutes=9))
        (await polls(db))[0].status = DONE
        await db.commit()
        next_interval = await enqueue_due_polls(db, now=NOW + timedelta(minutes=10))
        await db.commit()
        return first, again, next_interval, [(j.store_id, j.status) for j in await polls(db)]

    first, again, next_interval, queued = run_with_db_result(scenario)

    assert (first, again, next_interval) == (1, 0, 1)
    assert queued == [("Shopify", DONE), ("Shopify", PENDING)]


def test_an_end_of_day_or_switched_off_source_is_never_polled():
    async def scenario(db):
        db.add_all([option("jobs"), trickle(mode="end-of-day")])
        await db.commit()
        end_of_day = await enqueue_due_polls(db, now=NOW)
        (await db.get(SourceSetting, "Shopify")).delivery_mode = "trickle"
        (await db.get(SourceSetting, "Shopify")).enabled = False
        await db.commit()
        off = await enqueue_due_polls(db, now=NOW)
        return end_of_day, off, await polls(db)

    end_of_day, off, queued = run_with_db_result(scenario)
    assert (end_of_day, off, queued) == (0, 0, [])


def test_in_the_current_pipeline_nothing_is_polled():
    async def scenario(db):
        db.add(trickle())
        await db.commit()
        return await enqueue_due_polls(db, now=NOW)

    assert run_with_db_result(scenario) == 0


def test_a_poll_ingests_small_store_day_deliveries_and_enqueues_no_work(monkeypatch):
    seen = {}

    async def fetch(store_id, **kwargs):
        seen.update(kwargs)
        return {"Shopify": [order(1), order(2, day="2026-10-09"), order(3, store="OTHER")]}

    monkeypatch.setattr(shopify_adapter, "fetch_shopify_feed", fetch)

    async def scenario(db):
        db.add_all([option("jobs"), trickle(10)])
        await db.commit()
        poll = AuditJob(id="poll-1", kind=POLL, store_id="Shopify", business_date="2026-10-10")
        await run_poll(db, poll, now=NOW)
        deliveries = (
            await db.execute(select(func.count(SourceRecord.delivery_id.distinct())))
        ).scalar()
        transactions = await db.scalar(select(func.count()).select_from(CanonicalTransaction))
        other = await db.scalar(
            select(func.count()).select_from(AuditJob).where(AuditJob.kind != POLL)
        )
        return deliveries, transactions, other

    deliveries, transactions, other = run_with_db_result(scenario)

    assert (deliveries, transactions, other) == (3, 3, 0)
    # The window reaches back two intervals, so a poll that ran late still sees what it missed.
    assert seen["created_at_max"] == NOW
    assert seen["created_at_min"] == NOW - timedelta(minutes=20)
    assert seen.get("day_totals") in (None, False)


def test_a_rate_limited_poll_waits_for_the_next_interval_without_failing(monkeypatch):
    async def limited(*_args, **_kwargs):
        raise shopify_adapter.ShopifyAPIError("Status 429 after 5 attempts")

    monkeypatch.setattr(shopify_adapter, "fetch_shopify_feed", limited)

    async def scenario(db):
        db.add_all([option("jobs"), trickle(10)])
        await db.commit()
        await run_poll(
            db, AuditJob(id="p", kind=POLL, store_id="Shopify", business_date="2026-10-10"), now=NOW
        )
        return await db.scalar(select(func.count()).select_from(SourceRecord))

    assert run_with_db_result(scenario) == 0


def test_any_other_poll_failure_is_a_failure(monkeypatch):
    async def broken(*_args, **_kwargs):
        raise shopify_adapter.ShopifyAPIError("Shopify API returned HTTP 500")

    monkeypatch.setattr(shopify_adapter, "fetch_shopify_feed", broken)

    async def scenario(db):
        db.add_all([option("jobs"), trickle(10)])
        await db.commit()
        with pytest.raises(shopify_adapter.ShopifyAPIError):
            await run_poll(
                db,
                AuditJob(id="p", kind=POLL, store_id="Shopify", business_date="2026-10-10"),
                now=NOW,
            )

    run_with_db_result(scenario)


def run_with_db_result(scenario):
    """run_with_db returns nothing; keep what the scenario returns."""
    result = {}

    async def wrapped(db):
        result["value"] = await scenario(db)

    run_with_db(wrapped)
    return result["value"]
