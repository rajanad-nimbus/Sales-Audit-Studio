"""The audit job pipeline as an operator sees it: figures, latency per date, degraded conditions."""

import asyncio
from datetime import UTC, datetime, timedelta

from apps.jobs import health
from apps.jobs.models import CUTOFF, DONE, FAILED, PENDING, RUNNING, SWEEP, AuditJob
from models import Base, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
CLOSE = datetime(2026, 10, 2, 1, 0, tzinfo=UTC)


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)


def job(job_id, store="S1", kind="audit", status=PENDING, *, day="2026-10-01", **extra):
    enqueued = extra.pop("enqueued_at", NOW - minutes(1))
    return AuditJob(
        id=job_id,
        kind=kind,
        store_id=store,
        business_date=day,
        status=status,
        enqueued_at=enqueued,
        available_at=extra.pop("available_at", enqueued),
        **extra,
    )


def scenario(go):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                return await go(db)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def closed_day(store, day="2026-10-01", closed_at=CLOSE):
    return StoreDay(
        id=f"{store}-{day}", store_id=store, business_date=day, status="Closed", closed_at=closed_at
    )


def test_the_figures_come_from_the_live_queue():
    async def go(db):
        db.add_all(
            [
                job("p1", kind="audit", enqueued_at=NOW - minutes(12)),
                job("p2", store="S2", kind="audit", enqueued_at=NOW - minutes(3)),
                job("p3", store="S3", kind="settle", enqueued_at=NOW - minutes(40)),
                job(
                    "r1", store="S4", status=RUNNING, claimed_by="w1", lease_until=NOW + minutes(9)
                ),
                job(
                    "r2", store="S5", status=RUNNING, claimed_by="w2", lease_until=NOW + minutes(2)
                ),
                job(
                    "r3", store="S6", status=RUNNING, claimed_by="w1", lease_until=NOW + minutes(8)
                ),
                job("f1", store="S7", status=FAILED, finished_at=NOW),
                job("s1", store="S8", status=DONE, trigger=SWEEP, enqueued_at=NOW - minutes(30)),
                job("s2", store="S9", status=DONE, trigger=CUTOFF, enqueued_at=NOW - minutes(30)),
                job(
                    "old-sweep",
                    store="S10",
                    status=DONE,
                    trigger=SWEEP,
                    enqueued_at=NOW - timedelta(days=3),
                ),
            ]
        )
        await db.commit()
        return await health.pipeline_figures(db, now=NOW)

    figures = scenario(go)

    assert figures["queue_by_kind"] == {"audit": 2, "settle": 1}
    assert figures["oldest_pending_seconds"] == 40 * 60
    assert figures["running"] == 3
    # r1 and r3 renewed within 5 minutes (lease more than 5 minutes from expiring); r2 did not.
    assert figures["workers_alive"] == 1
    assert figures["failed"] == 1
    assert figures["found_by_sweep"] == 1


def test_latency_runs_from_close_for_a_first_audit_and_from_enqueue_for_a_re_audit():
    async def go(db):
        db.add_all(
            [
                closed_day("S1"),
                closed_day("S2"),
                closed_day("S3"),
                closed_day("S4"),
                # S1: closed 01:00, audited 01:45 -> 45 min.
                job("a1", "S1", status=DONE, finished_at=CLOSE + minutes(45)),
                # S2: 90 minutes: within 2 hours, not 1.
                job("a2", "S2", status=DONE, finished_at=CLOSE + minutes(90)),
                # S3: 3 hours: late.
                job("a3", "S3", status=DONE, finished_at=CLOSE + minutes(180)),
                # S4: audited in 20 min; a late delivery then re-audited it, 10 minutes after
                # being enqueued (the clock restarts at enqueue, not at the original close).
                job("a4", "S4", status=DONE, finished_at=CLOSE + minutes(20), enqueued_at=CLOSE),
                job(
                    "a4b",
                    "S4",
                    status=DONE,
                    enqueued_at=CLOSE + timedelta(hours=8),
                    finished_at=CLOSE + timedelta(hours=8, minutes=10),
                ),
            ]
        )
        await db.commit()
        return await health.latency_by_date(db, now=NOW)

    [row] = scenario(go)

    assert row["business_date"] == "2026-10-01"
    assert (row["audited"], row["within_1h"], row["within_2h"]) == (5, 3, 4)
    assert row["share_within_1h"] == 0.6
    assert row["share_within_2h"] == 0.8
    assert [(late["store_id"], late["minutes"]) for late in row["late"]] == [("S3", 180)]


def test_a_job_still_waiting_after_two_hours_counts_as_late_but_a_recent_one_is_not_yet():
    async def go(db):
        db.add_all(
            [
                closed_day("S1", closed_at=NOW - minutes(150)),
                closed_day("S2", closed_at=NOW - minutes(30)),
                job("w1", "S1", enqueued_at=NOW - minutes(150)),
                job("w2", "S2", enqueued_at=NOW - minutes(30)),
            ]
        )
        await db.commit()
        return await health.latency_by_date(db, now=NOW)

    [row] = scenario(go)

    assert (row["audited"], row["within_2h"]) == (2, 0)
    assert [(late["store_id"], late["minutes"]) for late in row["late"]] == [("S1", 150)]


def figures(**over):
    base = {
        "queue_by_kind": {},
        "oldest_pending_seconds": None,
        "running": 0,
        "workers_alive": 0,
        "failed": 0,
        "found_by_sweep": 0,
    }
    return {**base, **over}


def test_each_degraded_condition_flips_the_status_and_clearing_it_restores_it():
    assert health.degraded_reasons(figures()) == []
    assert health.degraded_reasons(figures(oldest_pending_seconds=30 * 60)) == []
    assert health.degraded_reasons(figures(oldest_pending_seconds=30 * 60 + 1)) == [
        "audit_queue_stalled"
    ]
    # No worker renewed a lease in 5 minutes matters only while work is meant to be running.
    assert health.degraded_reasons(figures(running=2, workers_alive=0)) == ["audit_workers_silent"]
    assert health.degraded_reasons(figures(running=2, workers_alive=1)) == []
    assert health.degraded_reasons(figures(running=0, workers_alive=0)) == []
    assert health.degraded_reasons(figures(queue_by_kind={"audit": 3})) == ["audit_workers_missing"]
    assert health.degraded_reasons(figures(queue_by_kind={"audit": 3}, workers_alive=1)) == []
    assert health.degraded_reasons(figures(failed=1)) == ["audit_jobs_failed"]
    assert health.degraded_reasons(figures(oldest_pending_seconds=4000, running=1, failed=2)) == [
        "audit_queue_stalled",
        "audit_workers_silent",
        "audit_jobs_failed",
    ]


def test_the_health_endpoint_reports_degraded_for_a_stalled_queue_and_healthy_once_it_clears():
    from apps.system.routes import health_check

    async def go(db):
        stalled = job("p1", enqueued_at=datetime.now(UTC) - minutes(31))
        db.add(stalled)
        await db.commit()
        degraded = await health_check(db)
        stalled.status = DONE
        await db.commit()
        return degraded, await health_check(db)

    degraded, healthy = scenario(go)

    assert degraded == {"status": "degraded", "database": "healthy"}
    assert healthy == {"status": "healthy", "database": "healthy"}


def test_the_system_health_checks_flip_with_the_pipeline_and_clear_with_it():
    from apps.diagnostics.health import audit_job_checks

    async def go(db):
        stalled = job("p1", enqueued_at=NOW - minutes(45))
        failed = job("f1", store="S2", status=FAILED, finished_at=NOW)
        silent = job(
            "r1", store="S3", status=RUNNING, claimed_by="w1", lease_until=NOW + minutes(1)
        )
        db.add_all([stalled, failed, silent])
        await db.commit()
        bad = {c["name"]: c["status"] for c in await audit_job_checks(db, NOW)}
        stalled.status, silent.status = DONE, DONE
        failed.status = DONE
        await db.commit()
        good = {c["name"]: c["status"] for c in await audit_job_checks(db, NOW)}
        return bad, good

    bad, good = scenario(go)

    assert bad == {
        "Audit job queue": "warning",
        "Audit workers": "warning",
        "Database partitions": "ok",
        "Failed audit jobs": "critical",
    }
    assert set(good.values()) == {"ok"}


def test_waiting_jobs_without_any_worker_make_the_worker_check_warn():
    from apps.diagnostics.health import audit_job_checks

    async def go(db):
        db.add(job("p1", enqueued_at=NOW - minutes(5)))
        await db.commit()
        return {c["name"]: c for c in await audit_job_checks(db, NOW)}

    checks = scenario(go)

    assert checks["Audit workers"]["status"] == "warning"
    assert checks["Audit workers"]["detail"] == "1 waiting job(s) have no active audit worker"
