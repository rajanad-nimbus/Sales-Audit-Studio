"""Repeat-reconciliation behavior for group-level bank settlement findings."""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from apps.ingest import reconciliation
from models import Base, CanonicalTransaction, Case, ExceptionTransaction, Recommendation, utcnow
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.parametrize(
    "expected_error",
    ["BANK_VARIANCE", "MISSING_DEPOSIT"],
)
@pytest.mark.parametrize("close_existing_case", [False, True], ids=["still-open", "already-closed"])
def test_group_variance_rerun_reuses_open_case_and_creates_new_case_after_close(
    expected_error, close_existing_case
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                finding = (expected_error, "S1", "2026-10-01", Decimal("10"), [], "USD")
                counts, created = await reconciliation.create_reconciliation_cases(db, [finding])
                assert counts[expected_error] == 1
                assert created == 1
                await db.flush()
                original_exception = (
                    (
                        await db.execute(
                            select(DBException).where(DBException.exception_type == expected_error)
                        )
                    )
                    .scalars()
                    .one()
                )
                original_case = await db.get(Case, original_exception.case_id)
                original_case_id = original_case.id
                recommendation = Recommendation(
                    id="recommendation-1",
                    case_id=original_case_id,
                    investigation_id="investigation-1",
                    disposition_type="Manual Review",
                    action_class="Escalation",
                    expected_workflow="Review",
                    financial_impact=Decimal("10"),
                    confidence="High",
                )
                db.add(recommendation)
                await db.flush()
                if close_existing_case:
                    original_case.status = "Closed"
                await db.flush()

                counts, created = await reconciliation.create_reconciliation_cases(db, [finding])
                assert counts[expected_error] == 1
                assert created == (1 if close_existing_case else 0)

                exceptions = (
                    (
                        await db.execute(
                            select(DBException).where(DBException.exception_type == expected_error)
                        )
                    )
                    .scalars()
                    .all()
                )
                cases = (await db.execute(select(Case))).scalars().all()
                if close_existing_case:
                    assert len(cases) == 2
                    assert {case.status for case in cases} == {"Closed", "Open"}
                    assert len({exception.case_id for exception in exceptions}) == 2
                    assert recommendation.status == "Proposed"
                else:
                    # The same finding again changes nothing: no copy, no new review.
                    assert len(cases) == 1
                    assert len(exceptions) == 1
                    assert {exception.case_id for exception in exceptions} == {original_case_id}
                    assert cases[0].total_exception_amount == Decimal("10.00")
                    assert cases[0].amount_needs_review is False
                    assert recommendation.status == "Proposed"

                    # A different amount updates the same exception and asks for a review.
                    changed = (expected_error, "S1", "2026-10-01", Decimal("25"), [], "USD")
                    await reconciliation.create_reconciliation_cases(db, [changed])
                    await db.flush()
                    exceptions = (
                        (
                            await db.execute(
                                select(DBException).where(
                                    DBException.exception_type == expected_error
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(exceptions) == 1
                    assert exceptions[0].exception_amount == Decimal("25.00")
                    assert cases[0].total_exception_amount == Decimal("25.00")
                    assert cases[0].amount_needs_review is True
                    assert cases[0].evidence_completeness == 0
                    assert recommendation.status == "Needs Review"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_missing_refund_case_uses_the_narrative_24_hour_evidence_deadline():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                before = utcnow()
                _, created = await reconciliation.create_reconciliation_cases(
                    db,
                    [("MISSING_REFUND", "S1", "2026-10-01", Decimal("94.22"), [], "USD")],
                )
                after = utcnow()
                assert created == 1
                case = (await db.execute(select(Case))).scalars().one()
                assert case.priority == "Normal"
                due_at = case.sla_due_at.replace(tzinfo=before.tzinfo)
                assert before + timedelta(hours=24) <= due_at <= after + timedelta(hours=24)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_reconciliation_exception_retains_its_exact_transaction_lineage():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                event_time = utcnow()
                db.add(
                    CanonicalTransaction(
                        id="sale-1",
                        source_lineage="POS",
                        transaction_type="Sale",
                        signed_amount=Decimal("25.00"),
                        store_id="S1",
                        currency="USD",
                        business_date="2026-10-01",
                        channel_id="store",
                        transaction_date=event_time,
                        event_timestamp=event_time,
                        processing_timestamp=event_time,
                        settlement_date="2026-10-01",
                    )
                )
                await reconciliation.create_reconciliation_cases(
                    db,
                    [("SKU_NOT_FOUND", "S1", "2026-10-01", Decimal("5"), ["sale-1"], "USD")],
                )
                linked = (await db.execute(select(ExceptionTransaction))).scalars().all()
                assert len(linked) == 1
                assert linked[0].transaction_id == "sale-1"
                assert linked[0].exception_id == await db.scalar(select(DBException.id))
        finally:
            await engine.dispose()

    asyncio.run(run())
