"""A trickle store-day is settled by its Day Close or cutoff, never by data arriving."""

from datetime import UTC, datetime, timedelta

import pytest
from apps.ingest import service as ingest
from apps.ingest.models import SourceSetting
from apps.ingest.register_events import ingest_register_events
from apps.ingest.tests.test_register_events import event, log_of
from apps.jobs.models import CUTOFF, EVENT, SWEEP
from apps.jobs.store_day_jobs import SETTLE, enqueue_due_work
from apps.jobs.tests.test_store_day_timers import NOW, jobs, open_day, option
from apps.store_days import readiness
from apps.store_days.tests.test_store_day_agent import run_with_db

DAY = "2026-10-01"


@pytest.fixture(autouse=True)
def no_readiness(monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("the sweep computed readiness")

    monkeypatch.setattr(readiness, "readiness", forbidden)
    monkeypatch.setattr(readiness, "ingest_states", forbidden)


def shopify_order(store: str) -> dict:
    return {
        "source_record_id": f"SHOP-{store}",
        "record_type": "Order",
        "store_id": store,
        "event_time": f"{DAY}T10:00:00Z",
        "amount": "10.00",
        "currency": "USD",
        "payment_reference": f"order-{store}",
    }


def test_the_sweep_does_not_enqueue_a_trickle_day_for_missing_or_stale_totals():
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                SourceSetting(source_system="Shopify", delivery_mode="trickle"),
                open_day("TRICKLE", audit_version=0),
                open_day("TRICKLE-STALE", totals_stale=True),
                open_day("PLAIN", audit_version=0),
            ]
        )
        await db.commit()
        for store in ("TRICKLE", "TRICKLE-STALE"):
            await ingest.ingest(db, "Shopify", f"d-{store}", [shopify_order(store)])
        await db.commit()

        # Mid-day: no cutoff has passed, so only the totals flags could enqueue anything.
        result = await enqueue_due_work(db, now=datetime(2026, 10, 1, 12, tzinfo=UTC))

        assert result["missed_settle"] == 1
        assert [(job.store_id, job.trigger) for job in await jobs(db)] == [("PLAIN", SWEEP)]

    run_with_db(scenario)


def test_the_sweep_still_enqueues_that_day_once_its_source_goes_back_to_end_of_day():
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                SourceSetting(source_system="Shopify", delivery_mode="end-of-day"),
                open_day("S1", audit_version=0),
            ]
        )
        await db.commit()
        await ingest.ingest(db, "Shopify", "d1", [shopify_order("S1")])
        await db.commit()

        assert (await enqueue_due_work(db, now=NOW))["missed_settle"] == 1

    run_with_db(scenario)


def test_a_day_close_settles_a_trickle_day():
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                SourceSetting(source_system="POS", delivery_mode="trickle"),
            ]
        )
        await ingest_register_events(db, log_of(event("day_close", 9)))
        await db.commit()

        assert [(job.kind, job.store_id, job.trigger) for job in await jobs(db)] == [
            (SETTLE, "4241", EVENT)
        ]

    run_with_db(scenario)


def test_the_cutoff_settles_a_trickle_day_that_has_no_day_close():
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                SourceSetting(
                    source_system="Shopify",
                    delivery_mode="trickle",
                    store_day_cutoff_time="02:00",
                    store_day_cutoff_timezone="UTC",
                ),
                open_day("ONLINE"),
            ]
        )
        await db.commit()
        await ingest.ingest(db, "Shopify", "d1", [shopify_order("ONLINE")])
        await db.commit()
        after_cutoff = datetime(2026, 10, 2, 0, 1, tzinfo=UTC) + timedelta(hours=3)

        result = await enqueue_due_work(db, now=after_cutoff)

        assert result["cutoff_settle"] == 1
        assert [(job.store_id, job.trigger) for job in await jobs(db)] == [("ONLINE", CUTOFF)]

    run_with_db(scenario)
