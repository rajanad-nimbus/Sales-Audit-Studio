"""A changed sale re-audits a linked return in another store through that store-day's own job."""

import asyncio
from decimal import Decimal

from apps.cases.models import Case, ExceptionTransaction
from apps.ingest import reconciliation, service
from apps.ingest.models import ReconciliationPolicy
from apps.ingest.tests.test_line_audit_rules import pos
from apps.jobs.models import AuditJob
from apps.jobs.store_day_jobs import RETURN_REAUDIT, enqueue_return_reaudit, run_return_reaudit
from models import Base, CanonicalTransaction
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DATE = "2026-10-01"


def at(record: dict, store: str, time: str) -> dict:
    return {**record, "store_id": store, "event_time": f"{DATE}T{time}Z"}


async def findings(db, store: str) -> list[tuple]:
    rows = await db.execute(
        select(
            DBException.exception_type,
            DBException.exception_amount,
            CanonicalTransaction.payment_reference,
        )
        .join(Case, Case.id == DBException.case_id)
        .join(ExceptionTransaction, ExceptionTransaction.exception_id == DBException.id)
        .join(CanonicalTransaction, CanonicalTransaction.id == ExceptionTransaction.transaction_id)
        .where(Case.store_id == store, DBException.exception_type == "RETURN_OVER_SOLD")
    )
    return sorted(rows.all())


async def status_of(db, record_id: str) -> str:
    return await db.scalar(
        select(CanonicalTransaction.reconciliation_status)
        .where(CanonicalTransaction.payment_reference == record_id)
        .execution_options(populate_existing=True)
    )


def run(jobs_mode: bool) -> dict:
    """S1 sells one shirt; S2 returns it later in the day and is audited alone.

    Then an earlier S1 return arrives and S1 is audited: together the two returns exceed the
    sale, and it is S2's (later) return that goes over.
    """

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ReconciliationPolicy(
                        id="policy", name="Default", allow_cross_store_returns=True
                    )
                )
                sale = at(pos("T1", "Sale"), "S1", "09:00:00")
                late_return = at(pos("R1", "Return", original="PAY-T1"), "S2", "15:00:00")
                await service.ingest(db, "POS", "d1", [sale, late_return])
                await reconciliation.reconcile(db, DATE, store_ids={"S2"})
                await db.commit()
                before = (await findings(db, "S2"), await status_of(db, "PAY-R1"))

                early_return = at(pos("R2", "Return", original="PAY-T1"), "S1", "11:00:00")
                await service.ingest(db, "POS", "d2", [early_return])
                await reconciliation.reconcile(db, DATE, store_ids={"S1"}, store_day_lock=jobs_mode)
                await db.commit()
                after_origin = (await findings(db, "S2"), await status_of(db, "PAY-R1"))
                queued = list((await db.execute(select(AuditJob))).scalars())
                for job in queued:
                    assert job.kind == RETURN_REAUDIT
                    await run_return_reaudit(db, job)
                return {
                    "before": before,
                    "after_origin": after_origin,
                    "queued": [
                        (j.store_id, j.business_date, len(j.transaction_ids)) for j in queued
                    ],
                    "S2": await findings(db, "S2"),
                    "S1": await findings(db, "S1"),
                    "R1": await status_of(db, "PAY-R1"),
                }
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_a_linked_return_in_another_store_is_re_audited_by_that_store_days_job():
    direct = run(jobs_mode=False)
    jobs = run(jobs_mode=True)

    over_sold = [("RETURN_OVER_SOLD", Decimal("110.00"), "PAY-R1")]
    assert direct["S2"] == over_sold
    # The originating S1 audit writes nothing to S2; it asks S2's own job to look at R1.
    assert jobs["after_origin"] == jobs["before"]
    assert jobs["queued"] == [("S2", DATE, 1)]
    # Once S2's job has run, S2 holds the same finding the direct audit raised.
    assert (jobs["S2"], jobs["S1"], jobs["R1"]) == (direct["S2"], direct["S1"], direct["R1"])


def test_a_second_request_for_a_waiting_re_audit_adds_its_returns_to_the_same_job():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await enqueue_return_reaudit(db, "S2", DATE, ["b", "a"])
                await enqueue_return_reaudit(db, "S2", DATE, ["c", "a"])
                await db.commit()
                return [
                    (j.kind, j.transaction_ids)
                    for j in (await db.execute(select(AuditJob))).scalars()
                ]
        finally:
            await engine.dispose()

    assert asyncio.run(go()) == [(RETURN_REAUDIT, ["a", "b", "c"])]
