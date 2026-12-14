"""A bank job and an audit job for one store-day never open duplicate cases; set ZETSA_TEST_POSTGRES_URL to run."""

import asyncio
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.ingest import auto_audit, reconciliation
from apps.jobs.store_day_jobs import run_audit, run_bank_settlement
from models import Base, Case, StoreDay
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = [
    pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured"),
    pytest.mark.usefixtures("offline_investigation"),
]

DAY = "2026-10-01"
VARIANCE = ("BANK_VARIANCE", "S1", DAY, Decimal("5.00"), [], "USD")


def test_a_bank_job_and_an_audit_job_for_one_store_day_open_one_case(monkeypatch):
    """Both find the same variance on S1's day at the same moment; only one case opens."""

    async def audit_finds_variance(db, _date, *, store_ids, store_day_lock, policy):
        await asyncio.sleep(0.3)
        await reconciliation.create_reconciliation_cases(db, [VARIANCE])

    async def bank_finds_variance(_db, _settlement_date, _store_ids, add, *_args):
        await asyncio.sleep(0.3)
        add(*VARIANCE[:4], VARIANCE[5])
        return {"bank_records_examined": 1, "processor_settlements_examined": 1}

    async def global_lock(_db):
        raise AssertionError("the global reconciliation lock was taken")

    async def no_follow_ups(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(reconciliation, "reconcile", audit_finds_variance)
    monkeypatch.setattr(reconciliation, "run_bank_settlement_controls", bank_finds_variance)
    monkeypatch.setattr(reconciliation, "lock_reconciliation", global_lock)
    monkeypatch.setattr(auto_audit, "after_reconciliation", no_follow_ups)

    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(
                POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}}
            )
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add(StoreDay(id="S1", store_id="S1", business_date=DAY, status="Closed"))
                await db.commit()

            def job():
                return SimpleNamespace(id=str(uuid.uuid4()), store_id="S1", business_date=DAY)

            async def audit():
                async with sessions() as db:
                    await run_audit(db, job())

            async def bank():
                async with sessions() as db:
                    await run_bank_settlement(db, job())

            await asyncio.gather(audit(), bank(), bank())
            async with sessions() as db:
                return await db.scalar(
                    select(func.count()).select_from(Case).where(Case.status == "Open")
                )
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    assert asyncio.run(run()) == 1
