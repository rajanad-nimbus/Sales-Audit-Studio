"""Settle and audit jobs carry store-day work when the audit pipeline is "jobs"."""

from datetime import UTC, datetime

import pytest
from apps.ingest import auto_audit, reconciliation
from apps.ingest import service as ingest
from apps.ingest.models import ReconciliationPolicy, SourceSetting
from apps.jobs.models import PENDING, AuditJob
from apps.jobs.store_day_jobs import AUDIT, SETTLE, run_audit, run_settle
from apps.store_days.closures import (
    ClosureRequestBody,
    close_store_day,
    request_store_day_closure,
)
from apps.store_days.tests.test_store_day_agent import DATE, day_of, run_with_db, shopify_feed
from apps.system.models import SystemOption
from apps.system.options import AUTO_AUDIT_AFTER_IMPORT_KEY, AUTO_STORE_DAY_CLOSE_KEY
from models import AuditEvent, StoreDay
from sqlalchemy import select


def option(key: str, value: str) -> SystemOption:
    return SystemOption(key=key, value=value, updated_at=datetime.now(UTC))


async def import_shopify(db, *stores: str) -> dict:
    db.add(
        SourceSetting(
            source_system="Shopify", sync_frequency="daily", sync_time="00:00", sync_timezone="UTC"
        )
    )
    records = [record for store in stores for record in shopify_feed(store)["Shopify"]]
    await ingest.ingest(db, "Shopify", "delivery-1", records)
    await db.commit()
    return await auto_audit.reconcile_after_import(db, "Shopify", records)


async def jobs(db, kind: str | None = None) -> list[AuditJob]:
    query = select(AuditJob).order_by(AuditJob.kind, AuditJob.store_id, AuditJob.enqueued_at)
    if kind is not None:
        query = query.where(AuditJob.kind == kind)
    return list((await db.execute(query.execution_options(populate_existing=True))).scalars())


async def reconciliation_runs(db) -> list[AuditEvent]:
    return list(
        (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "RECONCILIATION_RUN_COMPLETED")
            )
        ).scalars()
    )


@pytest.fixture
def no_follow_ups(monkeypatch):
    """Case investigation and exports after an audit are not what these tests are about."""
    calls = []

    async def record(_db, business_date, store_ids, **_):
        calls.append((business_date, sorted(store_ids)))
        return {}

    monkeypatch.setattr(auto_audit, "after_reconciliation", record)
    return calls


def test_in_jobs_mode_an_import_enqueues_one_settle_job_per_store_day_and_audits_nothing():
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        result = await import_shopify(db, "S1", "S2")

        assert (result["pipeline"], result["settle_jobs_enqueued"], result["runs"]) == (
            "jobs",
            2,
            [],
        )
        assert [
            (job.kind, job.store_id, job.business_date, job.status) for job in await jobs(db)
        ] == [
            (SETTLE, "S1", DATE, PENDING),
            (SETTLE, "S2", DATE, PENDING),
        ]
        assert (await db.execute(select(StoreDay))).first() is None
        assert await reconciliation_runs(db) == []

    run_with_db(scenario)


def test_in_jobs_mode_an_import_enqueues_settle_jobs_even_with_automatic_audit_off():
    async def scenario(db):
        db.add_all([option("audit_pipeline", "jobs"), option(AUTO_AUDIT_AFTER_IMPORT_KEY, "false")])
        result = await import_shopify(db, "S1")

        assert result["settle_jobs_enqueued"] == 1

    run_with_db(scenario)


def test_a_settle_job_that_closes_an_older_day_enqueues_exactly_one_audit_job():
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        await import_shopify(db, "S1")
        [settle] = await jobs(db, SETTLE)

        await run_settle(db, settle)
        await run_settle(db, settle)

        day = await day_of(db, "S1")
        # DATE is three days ago: today's sweep would never have reconciled it.
        assert day.status == "Closed"
        assert [(job.store_id, job.business_date, job.status) for job in await jobs(db, AUDIT)] == [
            ("S1", DATE, PENDING)
        ]
        assert await reconciliation_runs(db) == []

    run_with_db(scenario)


def test_a_person_closing_a_day_in_jobs_mode_enqueues_its_audit_job():
    async def scenario(db):
        db.add_all([option("audit_pipeline", "jobs"), option(AUTO_STORE_DAY_CLOSE_KEY, "false")])
        await import_shopify(db, "S1")
        [settle] = await jobs(db, SETTLE)
        await run_settle(db, settle)
        assert (await day_of(db, "S1")).status == "Auditing"
        assert await jobs(db, AUDIT) == []

        await request_store_day_closure(
            "S1",
            DATE,
            ClosureRequestBody(evidence_basis="Matched control totals and reviewed audit"),
            db,
            {"user": "finance.requester", "role": "finance"},
        )
        await close_store_day("S1", DATE, db, {"user": "finance.approver", "role": "finance"})

        assert [job.store_id for job in await jobs(db, AUDIT)] == ["S1"]

    run_with_db(scenario)


def test_an_audit_job_reconciles_its_day_without_the_global_lock_and_records_the_policy(
    monkeypatch, no_follow_ups
):
    async def global_lock(_db):
        raise AssertionError("the global reconciliation lock was taken")

    monkeypatch.setattr(reconciliation, "lock_reconciliation", global_lock)

    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                ReconciliationPolicy(id="policy-7", name="Policy 7", active=True),
            ]
        )
        await import_shopify(db, "S1", "S2")
        for settle in await jobs(db, SETTLE):
            await run_settle(db, settle)
        audit_s1 = next(job for job in await jobs(db, AUDIT) if job.store_id == "S1")

        await run_audit(db, audit_s1)

        [run] = await reconciliation_runs(db)
        assert (run.after_state["business_date"], run.after_state["store_ids"]) == (DATE, ["S1"])
        assert (await db.get(AuditJob, audit_s1.id)).policy_id == "policy-7"
        assert no_follow_ups == [(DATE, ["S1"])]

    run_with_db(scenario)


def test_an_audit_job_for_a_day_reopened_since_does_nothing(no_follow_ups):
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        await import_shopify(db, "S1")
        [settle] = await jobs(db, SETTLE)
        await run_settle(db, settle)
        [audit_job] = await jobs(db, AUDIT)
        (await day_of(db, "S1")).status = "Reopened"
        await db.commit()

        await run_audit(db, audit_job)

        assert await reconciliation_runs(db) == []
        assert no_follow_ups == []

    run_with_db(scenario)


@pytest.mark.parametrize("pipeline", [None, "current"])
def test_in_current_mode_an_import_still_audits_inline_and_enqueues_nothing(pipeline):
    async def scenario(db):
        db.add(option(AUTO_AUDIT_AFTER_IMPORT_KEY, "true"))
        if pipeline:
            db.add(option("audit_pipeline", pipeline))
        result = await import_shopify(db, "S1")

        assert "pipeline" not in result
        assert result["runs"][0]["store_days"]["closed"] == 1
        assert len(await reconciliation_runs(db)) == 1
        assert await jobs(db) == []

    run_with_db(scenario)


def test_a_late_delivery_to_a_closed_day_enqueues_its_audit_and_leaves_the_totals_alone():
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        await import_shopify(db, "S1")
        [settle] = await jobs(db, SETTLE)
        await run_settle(db, settle)
        [first_audit] = await jobs(db, AUDIT)
        first_audit.status = "Done"
        settle.status = "Done"
        await db.commit()
        closed = await day_of(db, "S1")
        audit_version = closed.audit_version

        late = {
            **shopify_feed("S1")["Shopify"][0],
            "source_record_id": "order-S1-late",
            "order_id": "1002-S1",
            "payment_reference": "pay-S1-late",
        }
        await ingest.ingest(db, "Shopify", "delivery-late", [late])
        await db.commit()
        result = await auto_audit.reconcile_after_import(db, "Shopify", [late])

        day = await day_of(db, "S1")
        assert (day.status, day.totals_stale, day.audit_version) == ("Closed", True, audit_version)
        assert (result["settle_jobs_enqueued"], result["audit_jobs_enqueued"]) == (0, 1)
        pending = [
            (job.kind, job.store_id, job.trigger) for job in await jobs(db) if job.status == PENDING
        ]
        assert pending == [(AUDIT, "S1", "event")]

    run_with_db(scenario)
