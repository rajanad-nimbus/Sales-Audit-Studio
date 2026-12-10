"""After 90 days a source payload is archived, then cleared; the row, hash and lineage stay."""

import hashlib
import json
import os
from datetime import timedelta

import pytest
from apps.ingest import service as ingest
from apps.operations.routes import RetentionRunBody, execute_retention
from apps.store_days.tests.test_store_day_agent import run_with_db, shopify_feed
from models import CanonicalTransaction, RetentionPolicy, RetentionRun, SourceRecord, utcnow
from sqlalchemy import select, update


@pytest.fixture(autouse=True)
def archive_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))


def policy(days=90, archive=True):
    return RetentionPolicy(
        id="p1",
        dataset="source_payloads",
        retain_days=days,
        archive_before_purge=archive,
        updated_by="it",
    )


async def load(db, store="S1", age_days=100):
    feed = shopify_feed(store)["Shopify"]
    await ingest.ingest(db, "Shopify", f"d-{store}", feed)
    await db.execute(
        update(SourceRecord)
        .where(SourceRecord.source_record_id.like(f"%{store}%"))
        .values(received_at=utcnow() - timedelta(days=age_days))
    )
    await db.commit()
    return feed


async def purge(db, confirm=True):
    return await execute_retention(
        "source_payloads", RetentionRunBody(confirm_purge=confirm), db, {"user": "it.user"}
    )


def test_old_payloads_are_archived_then_cleared_and_the_rows_stay():
    async def scenario(db):
        db.add(policy())
        await load(db, "OLD", 100)
        await load(db, "NEW", 10)
        before = {
            r.source_record_id: (r.payload_hash, r.payload)
            for r in (await db.execute(select(SourceRecord))).scalars()
        }

        result = await purge(db)

        rows = {r.source_record_id: r for r in (await db.execute(select(SourceRecord))).scalars()}
        assert len(rows) == len(before)
        for record_id, row in rows.items():
            assert row.payload_hash == before[record_id][0]
            expect_cleared = "OLD" in record_id
            assert (row.payload == b"") is expect_cleared
            if not expect_cleared:
                assert row.payload == before[record_id][1]
        assert result["purged_records"] == sum("OLD" in r for r in before)
        assert await db.scalar(select(CanonicalTransaction.id).limit(1)) is not None

    run_with_db(scenario)


def test_the_archive_holds_the_payload_and_its_hash_matches_the_recorded_run():
    async def scenario(db):
        db.add(policy())
        await load(db, "OLD", 100)
        payload = (await db.execute(select(SourceRecord.payload))).scalars().first()

        await purge(db)

        run = (await db.execute(select(RetentionRun))).scalar_one()
        assert run.archive_location and os.path.exists(run.archive_location)
        data = open(run.archive_location, "rb").read()
        assert hashlib.sha256(data).hexdigest() == run.archive_hash
        archived = [json.loads(line) for line in data.splitlines()]
        assert run.archived_records == len(archived) == run.purged_records
        assert any(a["payload"] for a in archived) and payload

    run_with_db(scenario)


def test_without_confirmation_nothing_is_cleared():
    async def scenario(db):
        db.add(policy())
        await load(db, "OLD", 100)

        result = await purge(db, confirm=False)

        assert result["purged_records"] == 0
        payloads = (await db.execute(select(SourceRecord.payload))).scalars().all()
        assert all(payloads)

    run_with_db(scenario)


def test_a_second_run_finds_nothing_left_to_clear():
    async def scenario(db):
        db.add(policy())
        await load(db, "OLD", 100)
        await purge(db)

        again = await purge(db)

        assert again["eligible_records"] == 0

    run_with_db(scenario)


def test_resending_a_purged_record_is_still_a_duplicate():
    async def scenario(db):
        db.add(policy())
        feed = await load(db, "OLD", 100)
        await purge(db)

        result = await ingest.ingest(db, "Shopify", "resend", feed)

        assert result["duplicates_skipped"] == len(feed)
        assert result["archived"] == 0

    run_with_db(scenario)


def test_archive_before_purge_is_on_by_default_in_the_seeded_policy():
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).parents[3] / "alembic/versions/0186_source_payload_retention.py"
    source = path.read_text()
    assert "'source_payloads', 90, true" in source
    assert importlib.util.spec_from_file_location("m0186", path) is not None
