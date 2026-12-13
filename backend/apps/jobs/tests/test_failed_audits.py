"""Failed audit jobs: the queue Finance and IT see, and the retry."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from apps.jobs import failed_audits
from apps.jobs.models import DONE, FAILED, PENDING, PERSON_WAITING, AuditJob
from fastapi import HTTPException
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
FINANCE = {"user": "finance.user"}


def job(job_id, store, kind="audit", status=FAILED, *, enqueued=NOW, day="2026-10-01", **extra):
    return AuditJob(
        id=job_id,
        kind=kind,
        store_id=store,
        business_date=day,
        status=status,
        attempts=extra.pop("attempts", 5 if status == FAILED else 0),
        last_error=extra.pop(
            "last_error", "Audit job failed (RuntimeError)" if status == FAILED else None
        ),
        enqueued_at=enqueued,
        finished_at=enqueued if status in (FAILED, DONE) else None,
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


def test_failed_jobs_are_listed_with_store_date_kind_attempts_and_a_scrubbed_error():
    async def go(db):
        db.add_all(
            [
                job("j1", "S1"),
                job("j2", "S2", kind="settle", attempts=1, last_error="Settle failed"),
            ]
        )
        await db.commit()
        return await failed_audits.failed_jobs(db, FINANCE)

    rows = scenario(go)

    assert [
        (r["store_id"], r["business_date"], r["kind"], r["attempts"], r["error"]) for r in rows
    ] == [
        ("S1", "2026-10-01", "audit", 5, "Audit job failed (RuntimeError)"),
        ("S2", "2026-10-01", "settle", 1, "Settle failed"),
    ]


def test_a_job_that_a_later_job_has_covered_is_no_longer_listed():
    async def go(db):
        later = NOW + timedelta(hours=1)
        db.add_all(
            [
                job("old", "S1"),
                job("newer-done", "S1", status=DONE, enqueued=later),
                job("other", "S2"),
                job("newer-failed", "S3", enqueued=later),
                job("older-failed", "S3"),
            ]
        )
        await db.commit()
        return [r["id"] for r in await failed_audits.failed_jobs(db, FINANCE)]

    assert scenario(go) == ["other", "newer-failed"]


def test_a_store_scoped_user_sees_only_their_stores():
    async def go(db):
        db.add_all([job("j1", "S1"), job("j2", "S2")])
        await db.commit()
        user = {"user": "x", "store_scoped": True, "stores": ["S2"]}
        return [r["id"] for r in await failed_audits.failed_jobs(db, user)]

    assert scenario(go) == ["j2"]


def test_retry_resets_attempts_and_puts_the_job_ahead_of_ordinary_ones(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": True})

    async def go(db):
        db.add(job("j1", "S1", last_error="Audit job failed (RuntimeError)"))
        await db.commit()
        retried = await failed_audits.retry_failed_job(db, "j1", FINANCE, now=NOW)
        await db.commit()
        row = (
            await db.execute(select(AuditJob).execution_options(populate_existing=True))
        ).scalar_one()
        return retried["id"], (
            row.status,
            row.attempts,
            row.priority,
            row.last_error,
            row.available_at,
        )

    job_id, state = scenario(go)

    assert job_id == "j1"
    assert state[:4] == (PENDING, 0, PERSON_WAITING, None)
    assert state[4].replace(tzinfo=UTC) == NOW


def test_retry_route_shows_policy_blocker_and_leaves_audit_job_failed(monkeypatch):
    import httpx
    from apps.jobs.routes import router
    from apps.security import authentication as auth
    from database import get_db
    from fastapi import FastAPI
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": False})

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(job("j1", "S1", last_error="Audit job failed (AuditRulesUnavailable)"))
                await db.commit()

            app = FastAPI()
            app.include_router(router)

            async def identity():
                return {"user": "it@example.test", "role": "it"}

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                listed = await client.get("/api/audit-jobs/failed")
                retried = await client.post("/api/audit-jobs/j1/retry")

            async with sessions() as db:
                status = (await db.get(AuditJob, "j1")).status
            return listed, retried, status
        finally:
            await engine.dispose()

    listed, retried, status = asyncio.run(run())

    assert listed.status_code == 200
    assert listed.json()["items"][0]["retry_blocker"] == (
        "No approved Sales Audit rule release is loaded. Restore approved rules before retrying this audit."
    )
    assert retried.status_code == 409
    assert "Restore approved rules before retrying" in retried.json()["detail"]
    assert status == FAILED


def test_non_audit_jobs_can_retry_without_sales_audit_rules(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": False})

    async def go(db):
        db.add(job("j1", "S1", kind="settle"))
        await db.commit()
        retried = await failed_audits.retry_failed_job(db, "j1", FINANCE, now=NOW)
        return retried["id"]

    assert scenario(go) == "j1"


def test_retry_refuses_a_job_that_is_not_failed_and_one_whose_day_is_already_queued():
    async def go(db):
        db.add_all(
            [
                job("done", "S1", status=DONE),
                job("failed", "S2"),
                job("queued", "S2", status=PENDING, enqueued=NOW + timedelta(minutes=1)),
            ]
        )
        await db.commit()
        errors = []
        for job_id in ("done", "failed", "missing"):
            try:
                await failed_audits.retry_failed_job(db, job_id, FINANCE, now=NOW)
            except HTTPException as exc:
                errors.append((job_id, exc.status_code))
        return errors

    assert scenario(go) == [("done", 409), ("failed", 409), ("missing", 404)]


def test_a_store_scoped_user_cannot_retry_another_stores_job():
    async def go(db):
        db.add(job("j1", "S1"))
        await db.commit()
        user = {"user": "x", "store_scoped": True, "stores": ["S2"]}
        with pytest.raises(HTTPException) as error:
            await failed_audits.retry_failed_job(db, "j1", user, now=NOW)
        return error.value.status_code

    assert scenario(go) == 404


def test_a_store_day_shows_its_audit_failed_until_a_job_succeeds():
    async def go(db):
        db.add_all([job("f1", "S1"), job("f2", "S2")])
        await db.commit()
        before = await failed_audits.failed_store_days(
            db, [("S1", "2026-10-01"), ("S2", "2026-10-01")]
        )
        db.add(job("ok", "S1", status=DONE, enqueued=NOW + timedelta(minutes=5)))
        await db.commit()
        after = await failed_audits.failed_store_days(
            db, [("S1", "2026-10-01"), ("S2", "2026-10-01")]
        )
        return before, after

    before, after = scenario(go)

    assert set(before) == {("S1", "2026-10-01"), ("S2", "2026-10-01")}
    assert set(after) == {("S2", "2026-10-01")}


def test_a_failed_audit_shows_on_the_store_days_readiness_until_a_job_succeeds(monkeypatch):
    from apps.store_days.readiness import readiness
    from integrations.ontology.ontology_integration import integration
    from models import StoreDay

    monkeypatch.setattr(integration, "status", lambda: {"ready": True})

    async def go(db):
        day = StoreDay(id="d1", store_id="S1", business_date="2026-10-01", status="Closed")
        db.add_all([day, job("f1", "S1")])
        await db.commit()
        failed = (await readiness(db, [day]))["d1"]["audit"]
        db.add(job("ok", "S1", status=DONE, enqueued=NOW + timedelta(minutes=5)))
        await db.commit()
        recovered = (await readiness(db, [day]))["d1"]["audit"]
        return failed, recovered

    failed, recovered = scenario(go)

    assert (failed["audit_status"], failed["audit_failed"]) == ("Audit Failed", True)
    assert failed["detail"] == "Audit job failed (RuntimeError)"
    assert (recovered["audit_failed"], recovered["audit_status"]) == (False, "Unaudited")


def test_store_day_readiness_exposes_when_retotal_is_blocked_by_missing_rules(monkeypatch):
    from apps.store_days.readiness import readiness
    from integrations.ontology.ontology_integration import integration
    from models import StoreDay

    monkeypatch.setattr(integration, "status", lambda: {"ready": False})

    async def go(db):
        day = StoreDay(id="d1", store_id="S1", business_date="2026-10-01", status="Open")
        db.add_all(
            [day, job("f1", "S1", last_error="Audit job failed (AuditRulesUnavailable)")]
        )
        await db.commit()
        return (await readiness(db, [day]))["d1"]["audit"]

    audit = scenario(go)

    expected = (
        "No approved Sales Audit rule release is loaded. Restore approved rules before retrying this audit."
    )
    assert audit["retotal_blocker"] == expected
    assert audit["audit_status"] == "Audit Failed"
    assert audit["detail"] == expected


def test_only_finance_and_it_reach_the_queue_and_it_has_no_skip(monkeypatch):
    import httpx
    from apps.jobs.routes import router
    from apps.security import authentication as auth
    from database import get_db
    from fastapi import FastAPI
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": True})

    async def go(db_factory):
        app = FastAPI()
        app.include_router(router)
        role = {"value": "analyst"}

        async def identity():
            return {"user": f"{role['value']}@example.test", "role": role["value"]}

        async def database():
            async with db_factory() as db:
                yield db

        app.dependency_overrides[auth.current_user] = identity
        app.dependency_overrides[get_db] = database
        seen = {}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for who in ("analyst", "finance", "it"):
                role["value"] = who
                listed = await client.get("/api/audit-jobs/failed")
                retried = await client.post("/api/audit-jobs/j1/retry")
                seen[who] = (listed.status_code, retried.status_code)
            skipped = await client.post("/api/audit-jobs/j1/skip")
            seen["skip"] = skipped.status_code
        return seen

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(job("j1", "S1"))
                await db.commit()
            return await go(sessions)
        finally:
            await engine.dispose()

    seen = asyncio.run(run())

    assert seen["analyst"] == (403, 403)
    assert seen["finance"] == (200, 200)
    assert seen["it"] == (200, 409)  # finance already retried it: no longer failed
    assert seen["skip"] == 404
