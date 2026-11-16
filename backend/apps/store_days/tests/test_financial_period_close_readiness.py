"""Finance period close is a final gate after operational close, audit and reconciliation."""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.ingest.common import LINEAGE
from apps.ingest.models import SourceRecord
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.periods import PeriodCloseBody, close_period, period_close_readiness
from apps.transactions.models import CanonicalTransaction
from fastapi import HTTPException
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
FINANCE = {"user": "finance.lead", "role": "finance"}


def run(scenario):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(go())


async def seed_closed_day(db, *, stale: bool = False):
    day = StoreDay(
        id="store-day",
        store_id="S1",
        business_date=DAY,
        status="Closed",
        audit_version=3,
        totals_stale=stale,
        closed_at=datetime(2026, 10, 2, tzinfo=UTC),
        closed_by="store-day-agent",
    )
    db.add_all(
        [
            day,
            SourceRecord(
                id="control",
                source_system="POSControl",
                source_version="v1",
                source_record_id="control",
                delivery_id="control",
                payload=json.dumps({"store_id": "S1", "business_date": DAY}).encode(),
                payload_hash="control",
                received_at=datetime(2026, 10, 1, tzinfo=UTC),
                source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
                status="Processed",
            ),
            AuditTotal(
                id="total",
                store_day_id=day.id,
                audit_version=3,
                total_name="POS Net",
                calculated_amount=Decimal("100.00"),
                currency="USD",
            ),
        ]
    )
    await db.commit()


async def reconcile(db):
    db.add(
        AuditEvent(
            id="recon",
            event_type="RECONCILIATION_RUN_COMPLETED",
            actor="reconciliation-engine",
            object_type="ReconciliationRun",
            object_id="run",
            action_description="completed",
            after_state={"business_date": DAY, "store_ids": ["S1"]},
            created_at=datetime(2026, 10, 3, tzinfo=UTC),
        )
    )
    await db.commit()


async def processor_settlement(db):
    event_time = datetime(2026, 10, 1, 10, tzinfo=UTC)
    db.add(
        CanonicalTransaction(
            id="processor-settlement",
            business_date=DAY,
            transaction_date=event_time,
            event_timestamp=event_time,
            processing_timestamp=event_time,
            settlement_date=DAY,
            transaction_type="Capture",
            source_lineage=LINEAGE["Processor"],
            currency="USD",
            signed_amount=Decimal("100.00"),
            store_id="S1",
            channel_id="online",
            settlement_reference="batch-1",
            reconciliation_status="Matched",
            disposition="Closed",
            created_at=datetime(2026, 10, 4, tzinfo=UTC),
        )
    )
    await db.commit()


async def reconcile_bank(db, *, completed_at):
    db.add(
        AuditEvent(
            id="bank-recon",
            event_type="BANK_SETTLEMENT_RECONCILIATION_COMPLETED",
            actor="reconciliation-engine",
            object_type="ReconciliationRun",
            object_id="bank-run",
            action_description="completed bank settlement reconciliation",
            after_state={"settlement_date": DAY, "store_ids": ["S1"]},
            created_at=completed_at,
        )
    )
    await db.commit()


def test_financial_period_close_requires_audited_days():
    async def scenario(db):
        await seed_closed_day(db, stale=True)
        with pytest.raises(HTTPException) as refused:
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)
        assert refused.value.status_code == 422
        assert "is not audited" in refused.value.detail

    run(scenario)


def test_financial_period_close_readiness_reports_blockers_before_submission():
    async def scenario(db):
        await seed_closed_day(db, stale=True)
        result = await period_close_readiness(period_end=DAY, db=db, user=FINANCE)
        assert not result["ready"]
        assert any("is not audited" in blocker for blocker in result["blockers"])

    run(scenario)


def test_financial_period_close_requires_post_close_source_reconciliation():
    async def scenario(db):
        await seed_closed_day(db)
        with pytest.raises(HTTPException, match="post-close source reconciliation"):
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)

    run(scenario)


def test_financial_period_close_ignores_reconciliation_completed_before_day_close():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        event = await db.get(AuditEvent, "recon")
        event.created_at = datetime(2026, 10, 1, 23, tzinfo=UTC)
        await db.commit()
        with pytest.raises(HTTPException, match="post-close source reconciliation"):
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)

    run(scenario)


def test_financial_period_close_requires_bank_reconciliation_after_settlement_evidence():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        await processor_settlement(db)
        with pytest.raises(HTTPException, match="completed bank settlement reconciliation"):
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)

    run(scenario)


def test_financial_period_close_rejects_bank_reconciliation_stale_to_new_evidence():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        await reconcile_bank(db, completed_at=datetime(2026, 10, 3, tzinfo=UTC))
        await processor_settlement(db)
        with pytest.raises(HTTPException, match="completed bank settlement reconciliation"):
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)

    run(scenario)


def test_financial_period_close_accepts_bank_reconciliation_after_settlement_evidence():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        await processor_settlement(db)
        await reconcile_bank(db, completed_at=datetime(2026, 10, 5, tzinfo=UTC))
        result = await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)
        assert result["status"] == "Closed"

    run(scenario)


def test_financial_period_close_requires_unresolved_cases_to_be_closed():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        db.add(
            Case(
                id="case",
                case_number="CASE-1",
                status="Open",
                case_type="RECONCILIATION",
                business_date=DAY,
                store_id="S1",
            )
        )
        await db.commit()
        with pytest.raises(HTTPException, match="unresolved case CASE-1"):
            await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)

    run(scenario)


def test_financial_period_close_succeeds_when_audit_reconciliation_and_cases_are_ready():
    async def scenario(db):
        await seed_closed_day(db)
        await reconcile(db)
        result = await close_period(PeriodCloseBody(period_end=DAY), db, FINANCE)
        assert result["status"] == "Closed"

    run(scenario)
