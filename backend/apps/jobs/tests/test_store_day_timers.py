"""Day Close, cutoff timers and the enqueue-only safety-net sweep, with the pipeline at "jobs"."""

from datetime import UTC, datetime, timedelta

import pytest
from apps.ingest import service as ingest
from apps.ingest.models import SourceSetting
from apps.ingest.register_events import ingest_register_events
from apps.ingest.tests.test_register_events import DAY as EVENT_DAY
from apps.ingest.tests.test_register_events import event, log_of
from apps.jobs import store_day_jobs
from apps.jobs.models import CUTOFF, DONE, EVENT, PENDING, SWEEP, AuditJob
from apps.jobs.store_day_jobs import AUDIT, SETTLE, enqueue_due_work, run_settle
from apps.store_days import readiness
from apps.store_days.tests.test_store_day_agent import DATE, day_of, run_with_db, shopify_feed
from apps.system.models import SystemOption
from apps.system.options import AUTO_STORE_DAY_CLOSE_KEY
from models import StoreDay
from sqlalchemy import select

NOW = datetime(2026, 10, 10, 12, tzinfo=UTC)


def option(key: str, value: str, at: datetime | None = None) -> SystemOption:
    return SystemOption(key=key, value=value, updated_at=at or datetime.now(UTC))


def open_day(store_id: str, business_date: str = "2026-10-01", **fields) -> StoreDay:
    values = {"status": "Open", "audit_version": 1, "totals_stale": False} | fields
    return StoreDay(
        id=f"{store_id}-{business_date}",
        store_id=store_id,
        business_date=business_date,
        updated_at=datetime(2026, 10, 1, 8, tzinfo=UTC),
        **values,
    )


def settle_job(store_id: str, enqueued_at: datetime, business_date: str = "2026-10-01"):
    return AuditJob(
        id=f"settle-{store_id}-{enqueued_at.isoformat()}",
        kind=SETTLE,
        store_id=store_id,
        business_date=business_date,
        status=DONE,
        priority=1,
        attempts=0,
        rerun_requested=False,
        available_at=enqueued_at,
        enqueued_at=enqueued_at,
    )


async def jobs(db, kind: str | None = None) -> list[AuditJob]:
    query = select(AuditJob).where(AuditJob.status == PENDING).order_by(AuditJob.store_id)
    if kind:
        query = query.where(AuditJob.kind == kind)
    return list((await db.execute(query.execution_options(populate_existing=True))).scalars())


@pytest.fixture
def no_readiness(monkeypatch):
    """The sweep must never compute readiness: make any call fail the test."""

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("the sweep computed readiness")

    monkeypatch.setattr(readiness, "readiness", forbidden)
    monkeypatch.setattr(readiness, "ingest_states", forbidden)


def test_a_day_close_enqueues_a_settle_job_for_its_store_day():
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        await ingest_register_events(db, log_of(event("no_sale", 1), event("day_close", 9)))
        await db.commit()
        assert [
            (job.kind, job.store_id, job.business_date, job.trigger) for job in await jobs(db)
        ] == [(SETTLE, "4241", EVENT_DAY, EVENT)]

    run_with_db(scenario)


def test_in_current_mode_a_day_close_enqueues_nothing():
    async def scenario(db):
        await ingest_register_events(db, log_of(event("day_close", 9)))
        await db.commit()
        assert await jobs(db) == []

    run_with_db(scenario)


def test_the_sweep_enqueues_days_with_missing_or_stale_totals_and_counts_them(no_readiness):
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                open_day("FRESH", "2027-01-01"),
                open_day("NEW", "2027-01-01", audit_version=0),
                open_day("STALE", "2027-01-01", totals_stale=True),
                open_day("SEEN", "2027-01-01", totals_stale=True),
                settle_job("SEEN", datetime(2026, 10, 1, 9, tzinfo=UTC), "2027-01-01"),
                open_day("PERSON", "2027-01-01", totals_stale=True, reopened_by="finance.user"),
            ]
        )
        await db.commit()

        first = await enqueue_due_work(db, now=NOW)
        second = await enqueue_due_work(db, now=NOW)

        assert first == {"cutoff_settle": 0, "missed_settle": 2, "missed_audit": 0}
        assert second == {"cutoff_settle": 0, "missed_settle": 0, "missed_audit": 0}
        assert [(job.store_id, job.trigger) for job in await jobs(db)] == [
            ("NEW", SWEEP),
            ("STALE", SWEEP),
        ]
        # It only enqueued: nothing was totaled or closed.
        assert {
            day.store_id: (day.status, day.audit_version)
            for day in (await db.execute(select(StoreDay))).scalars()
        } == {
            "FRESH": ("Open", 1),
            "NEW": ("Open", 0),
            "STALE": ("Open", 1),
            "SEEN": ("Open", 1),
            "PERSON": ("Open", 1),
        }

    run_with_db(scenario)


def test_the_sweep_has_no_cap_on_open_days(monkeypatch, no_readiness):
    async def scenario(db):
        db.add(option("audit_pipeline", "jobs"))
        # 20,000 future days with nothing to do, then one with stale totals at the very end.
        await db.run_sync(
            lambda session: session.bulk_insert_mappings(
                StoreDay,
                [
                    {
                        "id": f"day-{number}",
                        "store_id": f"S{number:05d}",
                        "business_date": "2027-01-01",
                        "status": "Open",
                        "audit_version": 1,
                        "totals_stale": False,
                        "updated_at": datetime(2026, 10, 1, tzinfo=UTC),
                    }
                    for number in range(20_000)
                ],
            )
        )
        db.add(open_day("ZLAST", "2027-01-01", totals_stale=True))
        await db.commit()

        result = await enqueue_due_work(db, now=NOW)

        assert result["missed_settle"] == 1
        assert [job.store_id for job in await jobs(db)] == ["ZLAST"]

    run_with_db(scenario)


def test_a_day_close_that_arrived_after_the_last_settle_is_found_by_the_sweep(no_readiness):
    async def scenario(db):
        db.add_all([option("audit_pipeline", "jobs"), open_day("4241", EVENT_DAY)])
        db.add(settle_job("4241", datetime(2014, 7, 17, 9, tzinfo=UTC), EVENT_DAY))
        # Stored as by an import that never enqueued (pipeline still "current" at the time).
        (await db.get(SystemOption, "audit_pipeline")).value = "current"
        await ingest_register_events(db, log_of(event("day_close", 9)))
        (await db.get(SystemOption, "audit_pipeline")).value = "jobs"
        await db.commit()

        result = await enqueue_due_work(db, now=datetime.now(UTC))

        assert result["missed_settle"] == 1
        assert [(job.store_id, job.trigger) for job in await jobs(db)] == [("4241", SWEEP)]

    run_with_db(scenario)


def test_the_cutoff_timer_enqueues_once_per_boundary_passed(no_readiness):
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                SourceSetting(
                    source_system="Shopify",
                    store_day_cutoff_time="02:00",
                    store_day_cutoff_timezone="UTC",
                ),
                open_day("ONLINE"),
                settle_job("ONLINE", datetime(2026, 10, 1, 20, tzinfo=UTC)),
            ]
        )
        await db.commit()
        cutoff = datetime(2026, 10, 1, 2, tzinfo=UTC)
        end_of_day = datetime(2026, 10, 2, tzinfo=UTC)

        # Its 02:00 cutoff passed before its last settle; the end of the business date has not.
        assert (await enqueue_due_work(db, now=end_of_day - timedelta(minutes=1)))[
            "cutoff_settle"
        ] == 0
        assert cutoff < end_of_day
        assert (await enqueue_due_work(db, now=end_of_day + timedelta(minutes=1)))[
            "cutoff_settle"
        ] == 1
        assert (await enqueue_due_work(db, now=end_of_day + timedelta(minutes=6)))[
            "cutoff_settle"
        ] == 0
        assert [(job.store_id, job.trigger) for job in await jobs(db)] == [("ONLINE", CUTOFF)]

    run_with_db(scenario)


def test_an_online_day_settles_and_is_audited_after_its_cutoff_passes():
    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs"),
                option(AUTO_STORE_DAY_CLOSE_KEY, "false"),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="00:00",
                    sync_timezone="UTC",
                ),
            ]
        )
        await ingest.ingest(db, "Shopify", "delivery-1", shopify_feed("S1")["Shopify"])
        await db.commit()
        await store_day_jobs.enqueue_settle_jobs(db, {("S1", DATE)})
        await db.commit()
        [settle] = await jobs(db, SETTLE)
        await run_settle(db, settle)  # totals it; automatic close is off for now
        assert (await day_of(db, "S1")).status == "Auditing"
        (await db.get(AuditJob, settle.id)).status = DONE
        # The settle ran before the day's boundaries passed; now automatic close is on.
        (await db.get(AuditJob, settle.id)).enqueued_at = datetime.fromisoformat(DATE).replace(
            tzinfo=UTC
        )
        (await db.get(SystemOption, AUTO_STORE_DAY_CLOSE_KEY)).value = "true"
        await db.commit()

        assert (await enqueue_due_work(db))["cutoff_settle"] == 1
        [cutoff_settle] = await jobs(db, SETTLE)
        await run_settle(db, cutoff_settle)

        assert (await day_of(db, "S1")).status == "Closed"
        assert [job.store_id for job in await jobs(db, AUDIT)] == ["S1"]

    run_with_db(scenario)


def test_the_sweep_enqueues_an_audit_for_a_day_closed_without_one(no_readiness):
    switched = datetime(2026, 10, 2, tzinfo=UTC)

    async def scenario(db):
        db.add_all(
            [
                option("audit_pipeline", "jobs", at=switched),
                open_day("BEFORE", status="Closed", closed_at=switched - timedelta(hours=1)),
                open_day("AFTER", status="Closed", closed_at=switched + timedelta(hours=1)),
            ]
        )
        await db.commit()

        result = await enqueue_due_work(db, now=NOW)

        # Days closed before the switch were audited by the in-process path.
        assert result["missed_audit"] == 1
        assert [(job.kind, job.store_id, job.trigger) for job in await jobs(db)] == [
            (AUDIT, "AFTER", SWEEP)
        ]

    run_with_db(scenario)


def test_in_current_mode_the_timers_do_nothing(no_readiness):
    async def scenario(db):
        db.add(open_day("STALE", totals_stale=True))
        await db.commit()
        assert await enqueue_due_work(db, now=NOW) == {}
        assert await jobs(db) == []

    run_with_db(scenario)
