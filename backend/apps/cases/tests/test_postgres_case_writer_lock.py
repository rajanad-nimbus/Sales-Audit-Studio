"""Case writers serialize on the Store Day lock; set ZETSA_TEST_POSTGRES_URL to run."""

import asyncio
import os
import uuid
from decimal import Decimal

import pytest
from apps.ingest import reconciliation
from models import Base, Case
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


def connector_failure(store_id: str, business_date: str) -> tuple:
    return (
        "CONNECTOR_TIMEOUT",
        store_id,
        business_date,
        Decimal("0.00"),
        [],
        None,
        "SHOPIFY-SCHEDULED-SYNC",
        "Shopify scheduled sync",
        "Shopify",
    )


async def run_concurrent_writers(first_scope: tuple, second_scope: tuple) -> tuple[int, bool]:
    """Run two case writers, the second starting while the first is still uncommitted.

    Returns the open case count and whether the second finished before the first committed.
    """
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
        async with sessions() as first, sessions() as second:
            await reconciliation.create_reconciliation_cases(
                first, [connector_failure(*first_scope)]
            )

            async def second_writer():
                await reconciliation.create_reconciliation_cases(
                    second, [connector_failure(*second_scope)]
                )
                await second.commit()

            racing = asyncio.create_task(second_writer())
            await asyncio.sleep(0.5)
            second_finished_first = racing.done()
            await first.commit()
            await racing
        async with sessions() as db:
            open_cases = (
                await db.execute(
                    select(func.count()).select_from(Case).where(Case.status == "Open")
                )
            ).scalar_one()
        return open_cases, second_finished_first
    finally:
        if engine is not None:
            await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


def test_two_concurrent_case_writers_for_one_store_day_open_one_case():
    open_cases, second_finished_first = asyncio.run(
        run_concurrent_writers(("S1", "2026-10-01"), ("S1", "2026-10-01"))
    )
    assert (open_cases, second_finished_first) == (1, False)


def test_case_writers_for_different_store_days_do_not_wait_on_each_other():
    open_cases, second_finished_first = asyncio.run(
        run_concurrent_writers(("S1", "2026-10-01"), ("S2", "2026-10-01"))
    )
    assert (open_cases, second_finished_first) == (2, True)
