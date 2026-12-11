"""Whole months of transactions are archived, recorded, detached and dropped, unless held."""

import hashlib
import os
from datetime import date

import pytest
from apps.operations.models import RetentionPolicy, RetentionRun
from apps.operations.month_retention import (
    DROP_ORDER,
    dangling_references,
    holds,
    run_month_retention,
)
from apps.transactions.tests.test_postgres_partition_swap import (
    migration,
    run_migration,
    scenario,
)
from sqlalchemy import select, text

pytestmark = pytest.mark.skipif(
    not os.getenv("ZETSA_TEST_POSTGRES_URL"), reason="ZETSA_TEST_POSTGRES_URL not configured"
)

SEPTEMBER_ELIGIBLE = date(2027, 11, 15)  # Sept 2026 ended more than 396 days ago; October not yet
OCTOBER_ELIGIBLE = date(2027, 12, 10)


@pytest.fixture(autouse=True)
def archive_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))


async def swapped_with_policy(engine, sessions):
    async with engine.begin() as connection:
        await connection.run_sync(run_migration(migration(), "upgrade"))
    async with sessions() as db:
        db.add(
            RetentionPolicy(
                id="p",
                dataset="transaction_months",
                retain_days=396,
                archive_before_purge=True,
                updated_by="it",
            )
        )
        await db.commit()


async def relations(db, month):
    rows = await db.execute(
        text(
            "SELECT relname FROM pg_class WHERE relnamespace = current_schema()::regnamespace "
            "AND relname LIKE :p"
        ),
        {"p": f"%\\_{month}"},
    )
    return {name for (name,) in rows.all()}


def test_an_eligible_month_is_archived_with_a_verified_hash_recorded_and_dropped(tmp_path):
    async def check(engine, sessions):
        await swapped_with_policy(engine, sessions)
        async with sessions() as db:
            result = await run_month_retention(db, today=SEPTEMBER_ELIGIBLE, actor="job")
        assert result["dropped"] == ["2026-09"]
        async with sessions() as db:
            run = (await db.execute(select(RetentionRun))).scalar_one()
            assert (run.dataset, run.purged_records, run.performed_by) == (
                "transaction_months",
                1,
                "job",
            )
            # The archive hash is reproducible from the files on disk.
            lines = ""
            for table in DROP_ORDER:
                path = tmp_path / "transaction_months" / "2026-09" / f"{table}.jsonl"
                data = path.read_bytes() if path.exists() else b""  # empty tables write no file
                lines += f"{table}:{hashlib.sha256(data).hexdigest()}\n"
            assert run.archive_hash == hashlib.sha256(lines.encode()).hexdigest()
            assert (
                b'"id": "t1"'
                in (
                    tmp_path / "transaction_months" / "2026-09" / "canonical_transactions.jsonl"
                ).read_bytes()
            )
            assert await relations(db, "2026_09") == set()
            assert await db.scalar(text("SELECT count(*) FROM canonical_transactions")) == 3
            # October still exists (not old enough).
            assert "canonical_transactions_2026_10" in await relations(db, "2026_10")

    scenario(check)


def test_a_month_with_an_open_case_or_pending_adjustment_is_held_then_released(tmp_path):
    async def check(engine, sessions):
        await swapped_with_policy(engine, sessions)
        async with sessions() as db:
            assert await holds(db, "2026-10-01") == {"open_cases": 1, "pending_adjustments": 1}
            held = await run_month_retention(db, today=OCTOBER_ELIGIBLE)
        assert held["dropped"] == ["2026-09"] and held["held"] == {
            "2026-10": {"open_cases": 1, "pending_adjustments": 1}
        }
        async with sessions() as db:
            assert "canonical_transactions_2026_10" in await relations(db, "2026_10")
            await db.execute(text("UPDATE cases SET status = 'Closed'"))
            await db.execute(text("UPDATE transaction_adjustments SET status = 'Approved'"))
            await db.commit()
            released = await run_month_retention(db, today=OCTOBER_ELIGIBLE)
        assert released["dropped"] == ["2026-10"] and released["held"] == {}
        async with sessions() as db:
            assert await relations(db, "2026_10") == set()
            assert await db.scalar(text("SELECT count(*) FROM canonical_transactions")) == 0

    scenario(check)


def test_the_report_lists_references_to_dropped_months_including_a_closed_cases_link(tmp_path):
    async def check(engine, sessions):
        await swapped_with_policy(engine, sessions)
        async with sessions() as db:
            assert all(
                not rows
                for key, rows in (await dangling_references(db)).items()
                if key != "truncated"
            )
            await db.execute(text("UPDATE cases SET status = 'Closed'"))
            await db.execute(text("UPDATE transaction_adjustments SET status = 'Approved'"))
            await db.commit()
            await run_month_retention(db, today=OCTOBER_ELIGIBLE)
        async with sessions() as db:
            report = await dangling_references(db)
        assert [(r["transaction_id"], r["case_status"]) for r in report["exception_links"]] == [
            ("t2", "Closed")
        ]
        assert [a["transaction_id"] for a in report["adjustments"]] == ["t2"]
        assert report["return_links"] == []  # the return itself was dropped with its month

    scenario(check)


def test_a_database_without_the_policy_drops_nothing():
    async def check(engine, sessions):
        async with engine.begin() as connection:
            await connection.run_sync(run_migration(migration(), "upgrade"))
        async with sessions() as db:
            result = await run_month_retention(db, today=OCTOBER_ELIGIBLE)
        assert result == {"status": "no_policy", "dropped": [], "held": {}}

    scenario(check)
