"""Repeated returns allocate sold quantity by event order and hold only the excess return."""

import asyncio
from datetime import UTC, datetime

from apps.audit.models import AuditEvent
from apps.ingest import reconciliation, scenarios, service
from apps.system.models import SystemOption
from apps.system.options import EXPORT_UNIT_KEY
from apps.transactions.models import CanonicalTransaction
from models import Base, ExportDestination
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_only_return_that_crosses_sold_quantity_is_held_from_export():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                scenario = next(
                    item
                    for item in scenarios.scenarios()
                    if item.name == "return twice the same item"
                )
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY,
                        value="Transaction",
                        updated_at=datetime.now(UTC),
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                result = await service.ingest(db, "POS", "repeated-return", scenario.pos)
                assert result["quarantined"] == 0
                await reconciliation.reconcile(db)

                transactions = (await db.execute(select(CanonicalTransaction))).scalars().all()
                sale = next(row for row in transactions if row.transaction_type == "Sale")
                returns = sorted(
                    (row for row in transactions if row.transaction_type == "Return"),
                    key=lambda row: (row.event_timestamp, row.processing_timestamp, row.id),
                )
                assert len(returns) == 2
                assert returns[0].reconciliation_status == "Matched"
                assert returns[1].reconciliation_status == "Exception"

                event = (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.event_type == "CASE_CREATED")
                    )
                ).scalar_one()
                assert event.after_state["transaction_ids"] == [returns[1].id]

                from apps.exports.selection import build

                _, items, _, _ = await build(db, destination, "audited_transactions")
                selected = {item[0] for item in items}
                assert sale.id in selected
                assert returns[0].id in selected
                assert returns[1].id not in selected
        finally:
            await engine.dispose()

    asyncio.run(run())
