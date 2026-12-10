"""An intra-day audit of an open trickle store-day: rules only, ahead of ordinary jobs, day stays open."""

import pytest
from apps.ingest import reconciliation
from apps.ingest import service as ingest
from apps.ingest.models import SourceSetting
from apps.jobs import queue
from apps.jobs.models import AuditJob
from apps.jobs.store_day_jobs import (
    INTRADAY_AUDIT,
    enqueue_intraday_audit,
    is_open_trickle_day,
    run_intraday_audit,
)
from apps.jobs.tests.test_store_day_timers import open_day, option
from apps.store_days.models import StoreDay
from apps.store_days.tests.test_store_day_agent import run_with_db
from sqlalchemy import select

DAY = "2026-10-01"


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


async def setup(db, mode="trickle", status="Open"):
    day = open_day("S1")
    day.status = status
    db.add_all(
        [
            option("audit_pipeline", "jobs"),
            SourceSetting(source_system="Shopify", delivery_mode=mode),
            day,
        ]
    )
    await db.commit()
    await ingest.ingest(db, "Shopify", "d1", [shopify_order("S1")])
    await db.commit()


def job_for(store="S1") -> AuditJob:
    return AuditJob(kind=INTRADAY_AUDIT, store_id=store, business_date=DAY)


def test_only_an_open_day_with_trickle_records_is_eligible():
    async def scenario(db):
        await setup(db)
        assert await is_open_trickle_day(db, "S1", DAY)
        assert not await is_open_trickle_day(db, "NOPE", DAY)

    run_with_db(scenario)


def test_a_closed_day_or_an_end_of_day_source_is_not_eligible():
    async def closed(db):
        await setup(db, status="Closed")
        assert not await is_open_trickle_day(db, "S1", DAY)

    async def end_of_day(db):
        await setup(db, mode="end-of-day")
        assert not await is_open_trickle_day(db, "S1", DAY)

    run_with_db(closed)
    run_with_db(end_of_day)


def test_the_job_runs_the_rules_never_the_investigation_and_leaves_the_day_open(monkeypatch):
    calls = []
    real = reconciliation.reconcile

    async def spy(*args, **kwargs):
        calls.append(kwargs.get("store_ids"))
        return await real(*args, **kwargs)

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("the AI investigation ran")

    monkeypatch.setattr(reconciliation, "reconcile", spy)
    monkeypatch.setattr("apps.ingest.auto_audit.after_reconciliation", forbidden)
    monkeypatch.setattr("apps.agents.investigation_service.auto_investigate", forbidden)
    monkeypatch.setattr("apps.agents.investigation_service.resume_waiting_cases", forbidden)

    async def scenario(db):
        await setup(db)
        await run_intraday_audit(db, job_for())
        assert calls == [{"S1"}]
        status = await db.scalar(select(StoreDay.status).where(StoreDay.store_id == "S1"))
        assert status == "Open"

    run_with_db(scenario)


def test_the_job_skips_a_day_that_closed_meanwhile(monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("reconciled a closed day")

    monkeypatch.setattr(reconciliation, "reconcile", forbidden)

    async def scenario(db):
        await setup(db, status="Closed")
        await run_intraday_audit(db, job_for())

    run_with_db(scenario)


def test_it_is_claimed_ahead_of_an_older_ordinary_job():
    async def scenario(db):
        await setup(db)
        await queue.enqueue(db, "audit", "OTHER", DAY)
        await db.commit()
        await enqueue_intraday_audit(db, "S1", DAY)
        await db.commit()
        claimed = await queue.claim(db, "w1")
        assert [(j.kind, j.store_id) for j in claimed] == [(INTRADAY_AUDIT, "S1")]

    run_with_db(scenario)


def test_the_endpoint_queues_a_person_waiting_job_and_refuses_other_days():
    from apps.jobs.models import PERSON_WAITING
    from apps.store_days.routes import request_intraday_audit
    from fastapi import HTTPException

    user = {"user": "fin", "role": "finance", "stores": None}

    async def scenario(db):
        await setup(db)
        assert (await request_intraday_audit("S1", DAY, db, user)) == {"outcome": "enqueued"}
        job = (
            await db.execute(select(AuditJob).where(AuditJob.kind == INTRADAY_AUDIT))
        ).scalar_one()
        assert job.priority == PERSON_WAITING
        with pytest.raises(HTTPException) as refused:
            await request_intraday_audit("NOPE", DAY, db, user)
        assert refused.value.status_code == 409

    run_with_db(scenario)
