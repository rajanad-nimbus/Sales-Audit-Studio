"""A re-audit asked for while the day's audit runs is timed from the request, not the finish."""

import asyncio
from datetime import UTC, datetime, timedelta

from apps.jobs import queue
from apps.jobs.models import DONE, PENDING, AuditJob
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

START = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)


def test_a_rerun_requested_while_the_audit_runs_is_enqueued_at_the_request():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await queue.enqueue(db, "audit", "S1", "2026-10-01", now=START)
                await db.commit()
                [running] = await queue.claim(db, "w1", now=START)
                late_data = START + timedelta(minutes=5)
                assert (
                    await queue.enqueue(db, "audit", "S1", "2026-10-01", now=late_data)
                    == queue.RERUN_REQUESTED
                )
                await queue.enqueue(
                    db, "audit", "S1", "2026-10-01", now=late_data + timedelta(minutes=1)
                )
                await db.commit()
                await queue.finish(db, running, "w1", now=START + timedelta(minutes=20))
                await db.commit()
                rows = await db.execute(select(AuditJob).order_by(AuditJob.enqueued_at))
                return [
                    (job.status, job.enqueued_at.replace(tzinfo=UTC)) for job in rows.scalars()
                ], late_data
        finally:
            await engine.dispose()

    jobs, late_data = asyncio.run(go())
    assert jobs == [(DONE, START), (PENDING, late_data)]
