"""The configured sales audit duplicate lookback applies to historical POS sales."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from apps.cases.models import Case
from apps.ingest import reconciliation, service
from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.system.models import SystemOption
from apps.system.options import DUPLICATE_MISSING_CHECKS_KEY
from apps.transactions.models import CanonicalTransaction
from models import Base
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.mark.parametrize(
    ("age_days", "checks_enabled", "prior_deleted", "expected_duplicates"),
    [
        (14, True, False, 1),  # The configured boundary is inclusive.
        (15, True, False, 0),  # A sale outside the configured lookback is ignored.
        (7, False, False, 0),  # The master option gates historical checks too.
        (0, True, False, 1),  # An active same-day duplicate remains an audit finding.
        (0, True, True, 0),  # Deleted same-day sales do not block eligible re-upload.
        (7, True, True, 0),  # Deleted historical sales do not create false duplicates.
    ],
)
def test_historical_duplicate_lookback_boundary_and_master_option(
    age_days, checks_enabled, prior_deleted, expected_duplicates
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ReconciliationPolicy(
                        id="policy",
                        name="14 day duplicate window",
                        duplicate_lookback_days=14,
                        updated_at=datetime.now(UTC),
                    )
                )
                db.add(
                    SystemOption(
                        key=DUPLICATE_MISSING_CHECKS_KEY,
                        value="true" if checks_enabled else "false",
                        updated_at=datetime.now(UTC),
                    )
                )
                current_day = "2026-10-20"
                prior_day = (
                    (datetime.fromisoformat(current_day) - timedelta(days=age_days))
                    .date()
                    .isoformat()
                )
                record = {
                    "record_type": "Sale",
                    "store_id": "S1",
                    "register_id": "R1",
                    "transaction_number": "TX-42",
                    "amount": "25.00",
                    "currency": "USD",
                    "tender_type": "Cash",
                }
                prior = await service.ingest(
                    db,
                    "POS",
                    "prior-day",
                    [
                        {
                            **record,
                            "source_record_id": "prior-sale",
                            "event_time": f"{prior_day}T10:00:00Z",
                        }
                    ],
                )
                assert prior["quarantined"] == 0
                await reconciliation.reconcile(db, prior_day)

                if prior_deleted:
                    deleted = (
                        await db.execute(
                            select(CanonicalTransaction).where(
                                CanonicalTransaction.business_date == prior_day,
                                CanonicalTransaction.transaction_number == "TX-42",
                            )
                        )
                    ).scalar_one()
                    deleted.disposition = "Deleted"
                    deleted.reconciliation_status = "Deleted"
                    await db.commit()

                current = await service.ingest(
                    db,
                    "POS",
                    "current-day",
                    [
                        {
                            **record,
                            "source_record_id": "current-sale",
                            "event_time": f"{current_day}T10:00:00Z",
                        }
                    ],
                )
                assert current["quarantined"] == 0
                await reconciliation.reconcile(db, current_day)

                duplicates = (
                    (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "DUPLICATE_SALES"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(duplicates) == expected_duplicates
                assert all(row.case_id for row in duplicates)
                duplicate_case_ids = {row.case_id for row in duplicates}
                cases = (
                    (await db.execute(select(Case.id).where(Case.id.in_(duplicate_case_ids))))
                    .scalars()
                    .all()
                )
                assert len(cases) == expected_duplicates
                current_sale = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.business_date == current_day,
                            CanonicalTransaction.transaction_number == "TX-42",
                            CanonicalTransaction.source_record_id.in_(
                                select(SourceRecord.id).where(
                                    SourceRecord.source_record_id == "current-sale"
                                )
                            ),
                        )
                    )
                ).scalar_one()
                assert current_sale.signed_amount == 25
                if age_days == 0 and prior_deleted:
                    assert current_sale.source_record_id is not None
                    deleted_rows = (
                        await db.execute(
                            select(CanonicalTransaction).where(
                                CanonicalTransaction.business_date == current_day,
                                CanonicalTransaction.transaction_number == "TX-42",
                                CanonicalTransaction.disposition == "Deleted",
                            )
                        )
                    ).scalars().all()
                    assert len(deleted_rows) == 1
                    assert deleted_rows[0].reconciliation_status == "Deleted"
        finally:
            await engine.dispose()

    asyncio.run(run())
