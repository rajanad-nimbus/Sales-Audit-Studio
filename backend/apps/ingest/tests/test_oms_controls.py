"""OMS controls must reconcile and report readiness independently from POS controls."""

import asyncio

from apps.ingest import reconciliation, service
from apps.store_days.readiness import (
    COMPLETE,
    NO_CONTROL,
    NOT_RECONCILED,
    ingest_view,
    manifests_by_key,
    transaction_counts,
)
from models import Base, CanonicalTransaction, SourceRecord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def transaction(record_id: str, amount: str) -> dict:
    return {
        "source_record_id": record_id,
        "event_time": f"{DAY}T10:00:00Z",
        "record_type": "Sale",
        "amount": amount,
        "store_id": "S1",
        "currency": "USD",
        "register_id": "R1",
        "transaction_number": record_id,
    }


def control(record_id: str, amount: str) -> dict:
    return {
        "source_record_id": record_id,
        "business_date": DAY,
        "store_id": "S1",
        "currency": "USD",
        "declared_count": 1,
        "declared_total": amount,
    }


def test_pos_and_oms_controls_reconcile_only_their_own_transactions():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await service.ingest(db, "POS", "pos", [transaction("POS-1", "99.00")])
                await service.ingest(db, "OMS", "oms", [transaction("OMS-1", "10.00")])
                await service.ingest(db, "POSControl", "pos-control", [control("POS-C1", "99.00")])
                await service.ingest(db, "OMSControl", "oms-control", [control("OMS-C1", "10.00")])

                findings = []
                await reconciliation.run_controls(
                    db, DAY, lambda *finding: findings.append(finding)
                )

                assert findings == []
                controls = (
                    await db.execute(
                        select(SourceRecord.source_system, SourceRecord.status).where(
                            SourceRecord.source_system.in_(("POSControl", "OMSControl"))
                        )
                    )
                ).all()
                assert set(controls) == {("POSControl", "Processed"), ("OMSControl", "Processed")}

                key = ("S1", DAY)
                counts = await transaction_counts(db, [key])
                statuses = await manifests_by_key(db, [key])
                assert counts[key] == {"POS": 1, "OMS": 1}
                assert statuses[key] == {"POS": {"Processed"}, "OMS": {"Processed"}}
                assert ingest_view(counts[key], statuses[key], gap_open=False)["state"] == COMPLETE
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_pos_control_does_not_certify_oms_and_pending_oms_control_blocks_completion():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await service.ingest(db, "POS", "pos", [transaction("POS-1", "99.00")])
                await service.ingest(db, "OMS", "oms", [transaction("OMS-1", "10.00")])
                await service.ingest(db, "POSControl", "pos-control", [control("POS-C1", "99.00")])
                findings = []
                await reconciliation.run_controls(
                    db, DAY, lambda *finding: findings.append(finding)
                )
                key = ("S1", DAY)
                counts = await transaction_counts(db, [key])
                statuses = await manifests_by_key(db, [key])
                assert counts[key] == {"POS": 1, "OMS": 1}
                assert statuses[key] == {"POS": {"Processed"}}
                assert (
                    ingest_view(counts[key], statuses[key], gap_open=False)["state"] == NO_CONTROL
                )

                await service.ingest(db, "OMSControl", "oms-control", [control("OMS-C1", "10.00")])
                statuses = await manifests_by_key(db, [key])
                pending = ingest_view(counts[key], statuses[key], gap_open=False)
                assert pending["state"] == NOT_RECONCILED

                await reconciliation.run_controls(
                    db, DAY, lambda *finding: findings.append(finding)
                )
                statuses = await manifests_by_key(db, [key])
                assert ingest_view(counts[key], statuses[key], gap_open=False)["state"] == COMPLETE
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_pos_and_oms_controls_exclude_duplicate_candidates_from_source_balance():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                pos_duplicate = transaction("POS-duplicate", "99.00")
                pos_duplicate["transaction_number"] = "POS-1"
                oms_duplicate = transaction("OMS-duplicate", "10.00")
                oms_duplicate["transaction_number"] = "OMS-1"
                await service.ingest(
                    db, "POS", "pos", [transaction("POS-1", "99.00"), pos_duplicate]
                )
                await service.ingest(
                    db, "OMS", "oms", [transaction("OMS-1", "10.00"), oms_duplicate]
                )
                await service.ingest(
                    db, "POSControl", "pos-control", [control("POS-C1", "99.00")]
                )
                await service.ingest(
                    db, "OMSControl", "oms-control", [control("OMS-C1", "10.00")]
                )
                result = await reconciliation.reconcile(db, DAY)
                assert result["exceptions"].get("DUPLICATE_SALES") == 2
                assert "BALANCING_VARIANCE" not in result["exceptions"]
                assert "INCOMPLETE_FEED" not in result["exceptions"]
                duplicate_rows = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.source_record_id.in_(
                                select(SourceRecord.id).where(
                                    SourceRecord.source_record_id.in_(
                                        ("POS-duplicate", "OMS-duplicate")
                                    )
                                )
                            )
                        )
                    )
                ).scalars().all()
                assert len(duplicate_rows) == 2
                assert all(row.disposition == "Awaiting" for row in duplicate_rows)
                controls = (
                    await db.execute(
                        select(SourceRecord.source_system, SourceRecord.status).where(
                            SourceRecord.source_system.in_(
                                ("POSControl", "OMSControl")
                            )
                        )
                    )
                ).all()
                assert set(controls) == {
                    ("POSControl", "Processed"),
                    ("OMSControl", "Processed"),
                }
        finally:
            await engine.dispose()

    asyncio.run(run())
