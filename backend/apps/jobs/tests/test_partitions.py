"""Partitions are kept three months ahead; stray rows or missing months make health degraded."""

from datetime import date

from apps.jobs import health
from apps.jobs.partitions import ensure_partitions, months_needed, partition_figures
from apps.jobs.tests.test_pipeline_health import scenario as sqlite_scenario
from apps.transactions.tests.test_postgres_partition_swap import (
    migration,
    run_migration,
    scenario,
    transaction,
)
from sqlalchemy import text

POSTGRES_ONLY = __import__("pytest").mark.skipif(
    not __import__("os").getenv("ZETSA_TEST_POSTGRES_URL"), reason="no Postgres"
)


def test_months_needed_runs_from_this_month_across_a_year_end():
    assert months_needed(date(2026, 11, 20)) == [
        "2026-11-01",
        "2026-12-01",
        "2027-01-01",
        "2027-02-01",
    ]
    assert months_needed(date(2026, 12, 31), 0) == ["2026-12-01"]


def test_a_database_without_partitions_reports_nothing_and_creates_nothing():
    async def go(db):
        assert await ensure_partitions(db) == {"created": [], "failed": {}}
        figures = await partition_figures(db)
        assert figures == {"default_partition_rows": {}, "missing_partitions": []}
        assert health.degraded_reasons({**await health.pipeline_figures(db)}) == []

    sqlite_scenario(go)


async def swapped(engine):
    module = migration()
    async with engine.begin() as connection:
        await connection.run_sync(run_migration(module, "upgrade"))


@POSTGRES_ONLY
def test_the_job_creates_missing_months_up_to_three_ahead_and_repeats_harmlessly():
    async def check(engine, sessions):
        await swapped(engine)
        today = date(2027, 6, 15)  # past what the migration created
        async with sessions() as db:
            first = await ensure_partitions(db, today)
            await db.commit()
        async with sessions() as db:
            again = await ensure_partitions(db, today)
        assert first["failed"] == {} and again == {"created": [], "failed": {}}
        # 4 months x 6 tables, minus those the migration already made (none reach 2027-06).
        assert len(first["created"]) == 24
        assert "canonical_transactions_2027_09" in first["created"]
        async with sessions() as db:
            figures = await partition_figures(db, today)
        assert figures["missing_partitions"] == []

    scenario(check)


@POSTGRES_ONLY
def test_a_row_in_a_default_partition_makes_the_pipeline_degraded():
    async def check(engine, sessions):
        await swapped(engine)
        async with sessions() as db:
            db.add(transaction("stray", "2019-01-05"))  # before any partition
            await db.commit()
            figures = await health.pipeline_figures(db)
        assert figures["default_partition_rows"] == {"canonical_transactions": 1}
        assert "partition_default_rows" in health.degraded_reasons(figures)

    scenario(check)


@POSTGRES_ONLY
def test_missing_future_partitions_make_the_pipeline_degraded_until_the_job_runs():
    async def check(engine, sessions):
        await swapped(engine)
        today = date(2027, 6, 15)
        async with sessions() as db:
            figures = await partition_figures(db, today)
        assert "canonical_transactions_2027_09" in figures["missing_partitions"]
        figures = {**figures, "oldest_pending_seconds": None, "running": 0, "failed": 0}
        assert health.degraded_reasons(figures) == ["partitions_missing"]
        async with sessions() as db:
            await ensure_partitions(db, today)
            await db.commit()
            assert (await partition_figures(db, today))["missing_partitions"] == []

    scenario(check)


@POSTGRES_ONLY
def test_a_month_that_already_has_rows_in_default_is_reported_not_raised():
    async def check(engine, sessions):
        await swapped(engine)
        async with sessions() as db:
            db.add(transaction("future", "2030-02-10"))
            await db.commit()
            outcome = await ensure_partitions(db, date(2029, 12, 1))
            await db.commit()
        assert "canonical_transactions_2030_02" in outcome["failed"]
        async with sessions() as db:
            rows = await db.scalar(text("SELECT count(*) FROM canonical_transactions"))
        assert rows == 5

    scenario(check)
