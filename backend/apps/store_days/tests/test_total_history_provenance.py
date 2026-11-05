"""Total revision history links each calculated version to its append-only audit event."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.audit.models import AuditEvent
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.total_history import (
    export_total_history,
    retotal_version,
    search_total_history,
)
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_total_history_returns_the_actor_and_timestamp_for_each_revision():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                created_at = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
                day = StoreDay(
                    id="day-1", store_id="S1", business_date="2026-10-01", audit_version=2
                )
                db.add(day)
                db.add(
                    AuditTotal(
                        id="total-1",
                        store_day_id=day.id,
                        audit_version=2,
                        total_name="Cash",
                        level="Store",
                        calculated_amount=Decimal("100.00"),
                        currency="USD",
                    )
                )
                event = AuditEvent(
                    id="event-1",
                    event_type="STORE_DAY_RETOTALED",
                    actor="finance-user",
                    object_type="StoreDay",
                    object_id=day.id,
                    case_id=None,
                    action_description="Store day S1/2026-10-01 re-totaled (version 2)",
                    after_state={
                        "audit_version": 2,
                        "store_id": "S1",
                        "business_date": "2026-10-01",
                        "reason": "Late source feed was applied",
                    },
                    created_at=created_at,
                )
                db.add(event)
                await db.flush()

                result = await search_total_history(
                    store_id="S1",
                    date_from=None,
                    date_to=None,
                    total_name=None,
                    level=None,
                    dimension=None,
                    min_version=None,
                    page=1,
                    page_size=50,
                    db=db,
                    user={"user": "finance-user"},
                )
                row = result["items"][0]
                assert row["recalculated_by"] == "finance-user"
                assert row["recalculated_at"] == created_at
                assert row["recalculation_event"] == "STORE_DAY_RETOTALED"
                assert row["recalculation_reason"] == "Late source feed was applied"
                assert row["recalculation_description"].endswith("version 2)")

                exported = await export_total_history(
                    store_id="S1",
                    date_from=None,
                    date_to=None,
                    total_name=None,
                    level=None,
                    dimension=None,
                    min_version=None,
                    db=db,
                    user={"user": "finance-user"},
                )
                csv_text = exported.body.decode()
                assert "Recalculated by" in csv_text
                assert "finance-user" in csv_text
                assert "STORE_DAY_RETOTALED" in csv_text
                assert "Re-total reason" in csv_text
                assert "Late source feed was applied" in csv_text

                # Earlier re-total events did not store the version as structured metadata.
                legacy = AuditEvent(
                    id="event-legacy",
                    event_type="STORE_DAY_RETOTALED",
                    actor="legacy-auditor",
                    object_type="StoreDay",
                    object_id=day.id,
                    case_id=None,
                    action_description="Store day S1/2026-10-01 re-totaled (version 1)",
                    after_state={},
                    created_at=created_at,
                )
                assert retotal_version(legacy) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())
