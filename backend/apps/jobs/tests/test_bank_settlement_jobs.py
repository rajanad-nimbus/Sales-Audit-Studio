"""Bank settlement runs as its own job, keyed by store and settlement date, in jobs mode."""

import asyncio
from datetime import UTC, date, datetime

import pytest
from apps.ingest import auto_audit, reconciliation, service
from apps.jobs.models import EVENT, SWEEP, AuditJob
from apps.jobs.store_day_jobs import BANK_SETTLEMENT, run_bank_settlement
from apps.store_days import automation
from apps.system.models import SystemOption
from models import Base, CanonicalTransaction, Case
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

SETTLED = "2026-10-02"

CAPTURES = [
    {
        "source_record_id": "capture-1",
        "event_time": "2026-10-01T23:30:00Z",
        "record_type": "Capture",
        "amount": "100.00",
        "store_id": "S1",
        "business_date": "2026-10-01",
        "settled_on": "2026-10-02T00:00:00Z",
        "settlement_reference": "batch-1",
    },
    {
        "source_record_id": "capture-2",
        "event_time": "2026-10-01T23:45:00Z",
        "record_type": "Capture",
        "amount": "50.00",
        "store_id": "S2",
        "business_date": "2026-10-01",
        "settled_on": "2026-10-02T08:00:00Z",
        "settlement_reference": "batch-2",
    },
]
DEPOSITS = [
    {
        "source_record_id": "deposit-1",
        "event_time": "2026-10-02T09:00:00Z",
        "record_type": "Deposit",
        "amount": "95.00",
        "store_id": "S1",
        "business_date": "2026-10-02",
        "settled_on": "2026-10-02T09:00:00Z",
        "settlement_reference": "batch-1",
    }
]


# A bank job investigates the cases it raises; keep that offline and deterministic.
pytestmark = pytest.mark.usefixtures("offline_investigation")


def scenario(go, *, jobs_mode: bool):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                if jobs_mode:
                    db.add(
                        SystemOption(
                            key="audit_pipeline", value="jobs", updated_at=datetime.now(UTC)
                        )
                    )
                    await db.commit()
                return await go(db)
        finally:
            await engine.dispose()

    return asyncio.run(run())


async def bank_jobs(db) -> list[tuple]:
    rows = await db.execute(
        select(AuditJob)
        .where(AuditJob.kind == BANK_SETTLEMENT)
        .order_by(AuditJob.store_id, AuditJob.business_date)
    )
    return [(job.store_id, job.business_date, job.trigger) for job in rows.scalars()]


async def settled_deliveries(db) -> None:
    await service.ingest(db, "Processor", "processor", CAPTURES)
    await service.ingest(db, "Bank", "bank", DEPOSITS)
    for row in (await db.execute(select(CanonicalTransaction))).scalars():
        if row.source_lineage == service.LINEAGE["Processor"]:
            row.reconciliation_status = "Matched"
    await db.commit()


async def bank_findings(db) -> list[tuple]:
    rows = await db.execute(
        select(
            DBException.exception_type,
            Case.store_id,
            Case.business_date,
            DBException.exception_amount,
            Case.status,
        ).join(Case, Case.id == DBException.case_id)
    )
    return sorted(rows.all())


def test_a_processor_or_bank_delivery_enqueues_one_bank_job_per_store_and_settlement_date():
    async def go(db):
        await service.ingest(db, "Processor", "processor", CAPTURES)
        await service.ingest(db, "Bank", "bank", DEPOSITS)
        await db.commit()
        processor = await auto_audit.reconcile_after_import(db, "Processor", CAPTURES)
        bank = await auto_audit.reconcile_after_import(db, "Bank", DEPOSITS)
        return processor, bank, await bank_jobs(db)

    processor, bank, jobs = scenario(go, jobs_mode=True)

    assert (processor["bank_settlement_runs"], bank["bank_settlement_runs"]) == ([], [])
    assert (processor["bank_settlement_jobs_enqueued"], bank["bank_settlement_jobs_enqueued"]) == (
        2,
        1,
    )
    # The bank delivery's S1 job joins the one the processor delivery is still waiting on.
    assert jobs == [("S1", SETTLED, EVENT), ("S2", SETTLED, EVENT)]


def test_a_bank_job_raises_the_same_findings_as_the_inline_bank_reconciliation():
    async def inline(db):
        await settled_deliveries(db)
        await reconciliation.reconcile_bank_settlements(db, SETTLED, store_ids={"S1", "S2"})
        await db.commit()
        return await bank_findings(db)

    async def as_jobs(db):
        await settled_deliveries(db)
        for store in ("S1", "S2"):
            job = AuditJob(
                id=f"job-{store}", kind=BANK_SETTLEMENT, store_id=store, business_date=SETTLED
            )
            await run_bank_settlement(db, job)
        return await bank_findings(db)

    expected = scenario(inline, jobs_mode=False)
    assert expected  # the S1 deposit is short of its batch
    assert scenario(as_jobs, jobs_mode=True) == expected


def test_the_recent_settlement_sweep_enqueues_bank_jobs_in_jobs_mode():
    async def go(db):
        await settled_deliveries(db)
        result = await automation.reconcile_recent_bank_settlements(db, date(2026, 10, 3))
        await db.commit()
        return result, await bank_jobs(db), await bank_findings(db)

    result, jobs, findings = scenario(go, jobs_mode=True)

    assert (result["runs"], result["bank_settlement_jobs_enqueued"]) == ([], 2)
    assert jobs == [("S1", SETTLED, SWEEP), ("S2", SETTLED, SWEEP)]
    assert findings == []


def test_a_bank_job_investigates_the_cases_it_raises():
    async def go(db):
        await settled_deliveries(db)
        job = AuditJob(id="job-S1", kind=BANK_SETTLEMENT, store_id="S1", business_date=SETTLED)
        await run_bank_settlement(db, job)
        rows = await db.execute(select(Case.store_id, Case.investigation_status))
        return sorted(rows.all())

    cases = scenario(go, jobs_mode=True)

    assert cases and all(status != "Pending" for _store, status in cases), cases
