"""Archive-first retention guardrail."""

import asyncio
import hashlib
import json
import os
import stat
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from apps.operations import retention
from apps.operations.retention import serialise_row
from apps.operations.routes import (
    RetentionBody,
    RetentionRunBody,
    execute_retention,
    preview_retention,
    set_retention,
)
from fastapi import HTTPException
from models import (
    AuditEvent,
    Base,
    BatchRun,
    CanonicalTransaction,
    RetentionPolicy,
    RetentionRun,
    SourceRecord,
    TransactionLine,
    utcnow,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_archive_serialization_preserves_scalar_types():
    instant = datetime(2026, 10, 1, 12, tzinfo=UTC)
    assert serialise_row(
        {
            "count": 4,
            "enabled": False,
            "amount": Decimal("12.30"),
            "created_at": instant,
            "payload": b"data",
            "missing": None,
        }
    ) == {
        "count": 4,
        "enabled": False,
        "amount": "12.30",
        "created_at": instant.isoformat(),
        "payload": "ZGF0YQ==",
        "missing": None,
    }


def test_archive_writer_syncs_new_directories_and_published_file(tmp_path, monkeypatch):
    archive_path = tmp_path / "archives" / "source_records" / "batch.jsonl"
    calls = []
    original_fsync = os.fsync
    original_replace = os.replace
    original_sync_directory = retention.sync_directory

    def record_fsync(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            calls.append(("file", None))
        original_fsync(fd)

    def record_replace(source, destination):
        calls.append(("replace", destination))
        original_replace(source, destination)

    def record_directory(directory):
        calls.append(("directory", directory))
        original_sync_directory(directory)

    monkeypatch.setattr(retention.os, "fsync", record_fsync)
    monkeypatch.setattr(retention.os, "replace", record_replace)
    monkeypatch.setattr(retention, "sync_directory", record_directory)

    with retention.RetentionArchiveWriter(archive_path) as writer:
        assert writer.write({"id": "src-1"})

    assert calls == [
        ("directory", tmp_path),
        ("directory", tmp_path / "archives"),
        ("file", None),
        ("replace", archive_path),
        ("directory", archive_path.parent),
    ]
    assert json.loads(archive_path.read_text())["id"] == "src-1"


def test_retention_archives_without_purging_until_confirmed():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        with tempfile.TemporaryDirectory() as archive:
            old = utcnow() - timedelta(days=45)
            old_env = os.environ.get("NIMBUS_ARCHIVE_DIR")
            os.environ["NIMBUS_ARCHIVE_DIR"] = archive
            try:
                async with Session() as db:
                    db.add(
                        RetentionPolicy(
                            id="p1",
                            dataset="canonical_transactions",
                            retain_days=30,
                            archive_before_purge=True,
                            updated_by="it",
                        )
                    )
                    db.add(
                        CanonicalTransaction(
                            id="tx1",
                            business_date="2026-08-01",
                            transaction_date=old,
                            event_timestamp=old,
                            processing_timestamp=old,
                            settlement_date="2026-08-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            currency="USD",
                            signed_amount=Decimal("10"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Open",
                            disposition="Open",
                            created_at=old,
                        )
                    )
                    await db.commit()
                    result = await execute_retention(
                        "canonical_transactions",
                        RetentionRunBody(confirm_purge=False),
                        db,
                        {"user": "it.user"},
                    )
                    assert result["archived_records"] == 1 and result["purged_records"] == 0
                    assert (
                        await db.scalar(select(func.count()).select_from(CanonicalTransaction)) == 1
                    )
                    record = (await db.execute(select(RetentionRun))).scalar_one()
                    assert record.archive_location and os.path.exists(record.archive_location)
                    archived = open(record.archive_location, "rb").read()
                    assert hashlib.sha256(archived).hexdigest() == record.archive_hash
                    assert json.loads(archived.splitlines()[0])["id"] == "tx1"
            finally:
                if old_env is None:
                    os.environ.pop("NIMBUS_ARCHIVE_DIR", None)
                else:
                    os.environ["NIMBUS_ARCHIVE_DIR"] = old_env
        await engine.dispose()

    asyncio.run(run())


def test_sales_audit_retention_preview_boundary_and_preview_bound_archive_purge(
    tmp_path, monkeypatch
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        fixed_now = datetime(2026, 11, 29, 12, tzinfo=UTC)
        monkeypatch.setattr("apps.operations.routes.utcnow", lambda: fixed_now)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        cutoff = fixed_now - timedelta(days=30)
        try:
            async with Session() as db:
                db.add(
                    RetentionPolicy(
                        id="canonical-policy",
                        dataset="canonical_transactions",
                        retain_days=30,
                        archive_before_purge=True,
                    )
                )
                db.add_all(
                    [
                        CanonicalTransaction(
                            id=transaction_id,
                            business_date="2026-10-01",
                            transaction_date=created_at,
                            event_timestamp=created_at,
                            processing_timestamp=created_at,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            currency="USD",
                            signed_amount=Decimal("10"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Matched",
                            disposition="Normal",
                            created_at=created_at,
                        )
                        for transaction_id, created_at in (
                            ("expired", cutoff - timedelta(microseconds=1)),
                            ("at-cutoff", cutoff),
                            ("retained", cutoff + timedelta(seconds=1)),
                        )
                    ]
                )
                await db.commit()

                preview = await preview_retention("canonical_transactions", db, {"user": "it.user"})
                assert preview["eligible_records"] == 1
                assert preview["batch_records"] == 1
                assert preview["more_eligible"] is False

                result = await execute_retention(
                    "canonical_transactions",
                    RetentionRunBody(
                        confirm_purge=True,
                        preview_token=preview["preview_token"],
                        preview_cutoff=preview["cutoff"],
                    ),
                    db,
                    {"user": "it.user"},
                )
                assert result["eligible_records"] == 1
                assert result["archived_records"] == result["purged_records"] == 1
                assert result["purge_confirmed"] is True
                remaining = set((await db.execute(select(CanonicalTransaction.id))).scalars().all())
                assert remaining == {"at-cutoff", "retained"}
                archived = Path(result["archive_location"]).read_text()
                assert json.loads(archived)["id"] == "expired"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sales_audit_retention_refuses_candidates_added_after_preview(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        fixed_now = datetime(2026, 11, 29, 12, tzinfo=UTC)
        monkeypatch.setattr("apps.operations.routes.utcnow", lambda: fixed_now)
        cutoff = fixed_now - timedelta(days=30)
        try:
            async with Session() as db:
                db.add(
                    RetentionPolicy(
                        id="canonical-policy",
                        dataset="canonical_transactions",
                        retain_days=30,
                        archive_before_purge=True,
                    )
                )
                preview = await preview_retention("canonical_transactions", db, {"user": "it.user"})
                db.add(
                    CanonicalTransaction(
                        id="arrived-after-preview",
                        business_date="2026-10-01",
                        transaction_date=cutoff - timedelta(days=1),
                        event_timestamp=cutoff - timedelta(days=1),
                        processing_timestamp=cutoff - timedelta(days=1),
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("10"),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Matched",
                        disposition="Normal",
                        created_at=cutoff - timedelta(days=1),
                    )
                )
                await db.commit()

                with pytest.raises(HTTPException, match="changed after preview") as stale:
                    await execute_retention(
                        "canonical_transactions",
                        RetentionRunBody(
                            confirm_purge=True,
                            preview_token=preview["preview_token"],
                            preview_cutoff=preview["cutoff"],
                        ),
                        db,
                        {"user": "it.user"},
                    )
                assert stale.value.status_code == 409
                assert await db.get(CanonicalTransaction, "arrived-after-preview")
                assert (await db.execute(select(RetentionRun))).scalars().all() == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_processes_a_deterministic_bounded_batch(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr("apps.operations.retention.MAX_RETENTION_BATCH", 1)
        try:
            async with Session() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="canonical_transactions",
                        retain_days=30,
                        archive_before_purge=False,
                        updated_by="it",
                    )
                )
                for identifier in ("tx-b", "tx-a"):
                    db.add(
                        CanonicalTransaction(
                            id=identifier,
                            business_date="2026-08-01",
                            transaction_date=old,
                            event_timestamp=old,
                            processing_timestamp=old,
                            settlement_date="2026-08-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            currency="USD",
                            signed_amount=Decimal("10"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Open",
                            disposition="Open",
                            created_at=old,
                        )
                    )
                await db.commit()
                result = await execute_retention(
                    "canonical_transactions",
                    RetentionRunBody(confirm_purge=True),
                    db,
                    {"user": "it.user"},
                )
                assert result["eligible_records"] == result["purged_records"] == 1
                assert result["more_eligible"] is True
                remaining = (await db.execute(select(CanonicalTransaction.id))).scalars().all()
                assert remaining == ["tx-b"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_archive_byte_limit_purges_only_archived_records(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        old = utcnow() - timedelta(days=45)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with Session() as db:
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                for identifier in ("src-1", "src-2", "src-3"):
                    db.add(
                        SourceRecord(
                            id=identifier,
                            source_system="POS",
                            source_version="1",
                            source_record_id=identifier,
                            delivery_id="delivery",
                            payload=b"{}",
                            payload_hash="0" * 64,
                            received_at=old,
                            source_event_time=old,
                            status="Processed",
                            created_at=old,
                        )
                    )
                await db.commit()

                candidate = (
                    await db.execute(
                        select(*SourceRecord.__table__.columns).where(SourceRecord.id == "src-1")
                    )
                ).first()
                serialized_size = len(
                    (json.dumps(serialise_row(candidate._mapping), sort_keys=True) + "\n").encode()
                )
                monkeypatch.setattr(
                    "apps.operations.retention.MAX_RETENTION_ARCHIVE_BYTES",
                    serialized_size + 1,
                )

                result = await execute_retention(
                    "source_records", RetentionRunBody(confirm_purge=True), db, {"user": "it.user"}
                )

                assert result["eligible_records"] == result["archived_records"] == 1
                assert result["purged_records"] == 1
                assert result["more_eligible"] is True
                remaining = (await db.execute(select(SourceRecord.id))).scalars().all()
                assert remaining == ["src-2", "src-3"]
                with open(result["archive_location"]) as archive_file:
                    rows = [json.loads(line) for line in archive_file]
                assert [row["id"] for row in rows] == ["src-1"]
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("candidate_ids", [["missing"], ["src-1", "missing"]])
def test_retention_rejects_incomplete_candidate_archive(tmp_path, monkeypatch, candidate_ids):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))

        async def changed_candidates(*_args):
            return candidate_ids, None, len(candidate_ids), False

        monkeypatch.setattr("apps.operations.routes.retention_candidates", changed_candidates)
        try:
            async with sessions() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    SourceRecord(
                        id="src-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="src-1",
                        delivery_id="delivery",
                        payload=b"{}",
                        payload_hash="0" * 64,
                        received_at=old,
                        source_event_time=old,
                        status="Processed",
                        created_at=old,
                    )
                )
                await db.commit()

                with pytest.raises(HTTPException) as error:
                    await execute_retention(
                        "source_records",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )
                assert error.value.status_code == 409
                assert "candidates changed" in error.value.detail
                await db.rollback()
                assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 1
                assert await db.scalar(select(func.count()).select_from(RetentionRun)) == 0
                assert not list(tmp_path.rglob("*.jsonl"))
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_removes_archive_when_purge_fails(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))

        async def fail_purge(*args):
            raise RuntimeError("simulated purge failure")

        monkeypatch.setattr("apps.operations.routes.purge_retention_candidates", fail_purge)
        try:
            async with Session() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    SourceRecord(
                        id="src-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="src-1",
                        delivery_id="delivery",
                        payload=b"{}",
                        payload_hash="0" * 64,
                        received_at=old,
                        source_event_time=old,
                        status="Processed",
                        created_at=old,
                    )
                )
                await db.commit()

                with pytest.raises(RuntimeError, match="simulated purge failure"):
                    await execute_retention(
                        "source_records",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )

                await db.rollback()
                assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 1
                assert list(tmp_path.rglob("*.jsonl")) == []
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_does_not_purge_if_archive_directory_sync_fails(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        archive_dir = tmp_path / "source_records"
        archive_dir.mkdir()
        original_sync = retention.sync_directory

        def fail_published_directory(directory):
            if directory == archive_dir:
                raise OSError("simulated directory sync failure")
            original_sync(directory)

        monkeypatch.setattr(retention, "sync_directory", fail_published_directory)
        try:
            async with sessions() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    SourceRecord(
                        id="src-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="src-1",
                        delivery_id="delivery",
                        payload=b"{}",
                        payload_hash="0" * 64,
                        received_at=old,
                        source_event_time=old,
                        status="Processed",
                        created_at=old,
                    )
                )
                await db.commit()
                with pytest.raises(OSError, match="directory sync failure"):
                    await execute_retention(
                        "source_records",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )
                await db.rollback()
                assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 1
                assert await db.scalar(select(func.count()).select_from(RetentionRun)) == 0
                assert not list(tmp_path.rglob("*.jsonl"))
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("committed", [False, True])
def test_retention_preserves_archive_when_commit_outcome_is_unknown(
    tmp_path, monkeypatch, caplog, committed
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with sessions() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    SourceRecord(
                        id="src-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="src-1",
                        delivery_id="delivery",
                        payload=b"{}",
                        payload_hash="0" * 64,
                        received_at=old,
                        source_event_time=old,
                        status="Processed",
                        created_at=old,
                    )
                )
                await db.commit()
                original_commit = db.commit

                async def uncertain_commit():
                    if committed:
                        await original_commit()
                    raise ConnectionError("simulated lost commit response")

                monkeypatch.setattr(db, "commit", uncertain_commit)
                with pytest.raises(ConnectionError, match="lost commit response"):
                    await execute_retention(
                        "source_records",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )

                await db.rollback()
                archives = list(tmp_path.rglob("*.jsonl"))
                assert len(archives) == 1
                assert json.loads(archives[0].read_text())["id"] == "src-1"
                assert str(archives[0]) in caplog.text
                remaining = await db.scalar(select(func.count()).select_from(SourceRecord))
                assert remaining == (0 if committed else 1)
                retention_run = (await db.execute(select(RetentionRun))).scalar_one_or_none()
                if committed:
                    assert retention_run.archive_location == str(archives[0])
                else:
                    assert retention_run is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_empty_retention_run_is_written_to_audit_log():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with Session() as db:
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=False,
                        updated_by="it",
                    )
                )
                await db.commit()

                result = await execute_retention(
                    "source_records", RetentionRunBody(confirm_purge=False), db, {"user": "it.user"}
                )

                audit_event = (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.event_type == "RETENTION_RUN")
                    )
                ).scalar_one()
                assert result["eligible_records"] == 0
                assert audit_event.object_type == "RetentionRun"
                assert audit_event.object_id == result["run_id"]
                assert audit_event.actor == "it.user"
                assert "archived 0, purged 0" in audit_event.action_description
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_policy_changes_are_audited():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with Session() as db:
                user = {"user": "it.user"}
                created = await set_retention(
                    "source_records", RetentionBody(retain_days=90), db, user
                )
                updated = await set_retention(
                    "source_records",
                    RetentionBody(retain_days=120, archive_before_purge=False),
                    db,
                    user,
                )

                events = (
                    (
                        await db.execute(
                            select(AuditEvent)
                            .where(AuditEvent.object_type == "RetentionPolicy")
                            .order_by(AuditEvent.created_at, AuditEvent.id)
                        )
                    )
                    .scalars()
                    .all()
                )

                assert created["id"] == updated["id"]
                assert [event.event_type for event in events] == [
                    "RETENTION_POLICY_CREATED",
                    "RETENTION_POLICY_UPDATED",
                ]
                assert events[0].after_state["previous_settings"] is None
                assert events[0].after_state["retain_days"] == 90
                assert events[1].after_state["previous_settings"] == {
                    "retain_days": 90,
                    "archive_before_purge": True,
                }
                assert events[1].after_state["retain_days"] == 120
                assert events[1].after_state["archive_before_purge"] is False
                assert all(event.actor == "it.user" for event in events)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_policy_creation_propagates_unrelated_integrity_errors(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:

                async def fail_commit():
                    raise IntegrityError(
                        "insert", {}, Exception("UNIQUE constraint failed: retention_policies.id")
                    )

                monkeypatch.setattr(db, "commit", fail_commit)
                with pytest.raises(IntegrityError):
                    await set_retention(
                        "source_records", RetentionBody(retain_days=90), db, {"user": "it"}
                    )
                assert not db.in_transaction()
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_refuses_to_purge_transactions_with_referenced_details(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with Session() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="policy",
                        dataset="canonical_transactions",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    CanonicalTransaction(
                        id="tx1",
                        business_date="2026-08-01",
                        transaction_date=old,
                        event_timestamp=old,
                        processing_timestamp=old,
                        settlement_date="2026-08-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("10"),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Open",
                        disposition="Open",
                        created_at=old,
                    )
                )
                db.add(
                    TransactionLine(
                        id="line1",
                        transaction_id="tx1",
                        line_no=1,
                        item_code="SKU-1",
                        quantity=Decimal("1"),
                        unit_price=Decimal("10"),
                        gross_amount=Decimal("10"),
                    )
                )
                await db.commit()
                with pytest.raises(HTTPException) as error:
                    await execute_retention(
                        "canonical_transactions",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )
                assert error.value.status_code == 409
                assert await db.scalar(select(func.count()).select_from(CanonicalTransaction)) == 1
                assert await db.scalar(select(func.count()).select_from(TransactionLine)) == 1
                assert not list(tmp_path.rglob("*.jsonl"))
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_refuses_to_purge_referenced_source_records(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with Session() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="source-policy",
                        dataset="source_records",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it",
                    )
                )
                db.add(
                    SourceRecord(
                        id="source-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="pos-1",
                        delivery_id="delivery-1",
                        payload=b"{}",
                        payload_hash="0" * 64,
                        received_at=old,
                        source_event_time=old,
                        status="Processed",
                    )
                )
                db.add(
                    CanonicalTransaction(
                        id="tx-source-1",
                        business_date="2026-08-01",
                        transaction_date=old,
                        event_timestamp=old,
                        processing_timestamp=old,
                        settlement_date="2026-08-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("10"),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Open",
                        disposition="Open",
                        source_record_id="source-1",
                    )
                )
                await db.commit()
                with pytest.raises(HTTPException) as error:
                    await execute_retention(
                        "source_records",
                        RetentionRunBody(confirm_purge=True),
                        db,
                        {"user": "it.user"},
                    )
                assert error.value.status_code == 409
                assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 1
                assert await db.scalar(select(func.count()).select_from(CanonicalTransaction)) == 1
                assert not list(tmp_path.rglob("*.jsonl"))
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_batch_run_retention_archives_and_purges_only_completed_runs(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with sessions() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="batch-policy",
                        dataset="batch_runs",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it.user",
                    )
                )
                db.add_all(
                    [
                        BatchRun(
                            id="old-success",
                            business_date="2026-08-01",
                            status="Succeeded",
                            trigger="scheduler",
                            started_at=old,
                            finished_at=old,
                        ),
                        BatchRun(
                            id="old-failure",
                            business_date="2026-08-02",
                            status="Failed",
                            trigger="scheduler",
                            started_at=old,
                            finished_at=old,
                            error="temporary source failure",
                        ),
                        BatchRun(
                            id="active-run",
                            business_date="2026-11-29",
                            status="Running",
                            trigger="scheduler",
                            started_at=old,
                            finished_at=None,
                        ),
                    ]
                )
                await db.commit()

                preview = await preview_retention("batch_runs", db, {"user": "it.user"})
                assert preview["eligible_records"] == 2
                result = await execute_retention(
                    "batch_runs",
                    RetentionRunBody(
                        confirm_purge=True,
                        preview_token=preview["preview_token"],
                        preview_cutoff=preview["cutoff"],
                    ),
                    db,
                    {"user": "it.user"},
                )

                assert result["archived_records"] == result["purged_records"] == 2
                archived = [
                    json.loads(line)
                    for line in Path(result["archive_location"]).read_text().splitlines()
                ]
                assert {row["id"] for row in archived} == {"old-success", "old-failure"}
                remaining = set((await db.execute(select(BatchRun.id))).scalars().all())
                assert remaining == {"active-run"}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_batch_run_retention_never_purges_running_batches(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setenv("NIMBUS_ARCHIVE_DIR", str(tmp_path))
        try:
            async with sessions() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="batch-policy",
                        dataset="batch_runs",
                        retain_days=30,
                        archive_before_purge=True,
                        updated_by="it.user",
                    )
                )
                db.add(
                    BatchRun(
                        id="active-run",
                        business_date="2026-11-29",
                        status="Running",
                        trigger="scheduler",
                        started_at=old,
                        finished_at=None,
                    )
                )
                await db.commit()
                preview = await preview_retention("batch_runs", db, {"user": "it.user"})
                assert preview["eligible_records"] == 0
                assert await db.scalar(select(func.count()).select_from(BatchRun)) == 1
                assert not list(tmp_path.rglob("*.jsonl"))
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_retention_never_purges_hash_chained_audit_events():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with Session() as db:
                old = utcnow() - timedelta(days=45)
                db.add(
                    RetentionPolicy(
                        id="audit-policy",
                        dataset="audit_events",
                        retain_days=30,
                        archive_before_purge=False,
                        updated_by="it",
                    )
                )
                db.add(
                    AuditEvent(
                        id="audit-1",
                        event_type="TEST",
                        actor="test",
                        object_type="Case",
                        object_id="case-1",
                        action_description="test event",
                        created_at=old,
                    )
                )
                await db.commit()
                preview = await preview_retention("audit_events", db, {"user": "it.user"})
                assert preview["retention_supported"] is False
                with pytest.raises(HTTPException, match="append-only and hash-chained") as error:
                    await set_retention(
                        "audit_events", RetentionBody(retain_days=60), db, {"user": "it.user"}
                    )
                assert error.value.status_code == 409
                for confirm_purge in (False, True):
                    with pytest.raises(
                        HTTPException, match="append-only and hash-chained"
                    ) as error:
                        await execute_retention(
                            "audit_events",
                            RetentionRunBody(confirm_purge=confirm_purge),
                            db,
                            {"user": "it.user"},
                        )
                    assert error.value.status_code == 409
                assert await db.scalar(select(func.count()).select_from(AuditEvent)) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())
