"""A finding about missing records is not backed by the store day's own records."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.agents.investigation_service import case_source_rows
from apps.ingest.models import SourceRecord
from models import Base, CanonicalTransaction, Case
from models import Exception as AuditException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def rows_for(family):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                at = datetime(2026, 10, 1, tzinfo=UTC)
                case = Case(
                    id="c1",
                    case_number="C1",
                    case_type="Store day with no orders",
                    business_date="2026-10-01",
                    store_id="S1",
                )
                db.add(case)
                for n in range(3):
                    db.add(
                        SourceRecord(
                            id=f"src-{n}",
                            source_system="POS",
                            source_version="1",
                            source_record_id=f"ext-{n}",
                            delivery_id="d",
                            payload=b"{}",
                            payload_hash=f"h{n}",
                            received_at=at,
                            source_event_time=at,
                        )
                    )
                    db.add(
                        CanonicalTransaction(
                            id=f"t-{n}",
                            source_record_id=f"src-{n}",
                            business_date="2026-10-01",
                            transaction_date=at,
                            event_timestamp=at,
                            processing_timestamp=at,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            currency="USD",
                            signed_amount=Decimal("1.00"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Matched",
                            disposition="Closed",
                        )
                    )
                await db.flush()
                db.add(
                    AuditException(
                        id="e1",
                        case_id="c1",
                        exception_type="NO_ORDERS_DAY",
                        exception_family=family,
                        source_system="Configured Rule",
                        detection_origin="Configured Rule",
                        detection_rule_id="NSA-TXN-DAY-NO-ORDERS",
                        exception_amount=0,
                        estimated_exposure=0,
                        severity="Medium",
                        confidence="High",
                        close_impact="No",
                    )
                )
                await db.commit()
                return len((await case_source_rows(db, case, ["Source record"])).records)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_a_non_transactional_case_gathers_no_store_day_records_as_evidence():
    assert rows_for("Non Transactional") == 0


def test_a_transactional_case_still_gathers_them():
    assert rows_for("Transactional") == 3
