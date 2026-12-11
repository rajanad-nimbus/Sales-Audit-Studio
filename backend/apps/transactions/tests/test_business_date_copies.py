"""A transaction's rows carry its business date; a linked return carries its sale's; none change."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as DBException
from apps.corrections.models import TransactionAdjustment
from apps.ingest.models import RegisterEvent, RegisterEventAdjustment
from apps.transactions.business_date import BusinessDateChanged
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

NOW = datetime(2026, 10, 5, tzinfo=UTC)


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


def transaction(row_id, day, kind="Sale", **extra) -> CanonicalTransaction:
    return CanonicalTransaction(
        id=row_id,
        business_date=day,
        transaction_date=NOW,
        event_timestamp=NOW,
        processing_timestamp=NOW,
        settlement_date=day,
        transaction_type=kind,
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10"),
        store_id="S1",
        channel_id="store",
        reconciliation_status="Open",
        disposition="Open",
        **extra,
    )


def test_every_child_row_gets_its_transactions_date_when_inserted():
    async def scenario(db):
        db.add(transaction("t1", "2026-10-01"))
        db.add(
            Case(
                id="c1",
                case_number="C-1",
                case_type="T",
                business_date="2026-10-01",
                store_id="S1",
                currency="USD",
            )
        )
        db.add(
            DBException(
                id="e1",
                case_id="c1",
                exception_type="X",
                exception_family="F",
                source_system="POS",
                detection_origin="R",
                detection_rule_id="X",
                exception_amount=Decimal("1"),
                estimated_exposure=Decimal("1"),
                severity="Low",
                confidence="High",
                close_impact="No",
            )
        )
        db.add(
            RegisterEvent(
                id="ev1",
                source_record_id="src-ev1",
                source_format="rtlog",
                transaction_number="1",
                store_id="S1",
                business_date="2026-10-02",
                register_id="R1",
                event_type="no_sale",
                event_time=NOW,
            )
        )
        # Children go in the same flush as their parent, before it, and in later flushes.
        db.add_all(
            [
                TransactionLine(
                    id="l1",
                    transaction_id="t1",
                    line_no=1,
                    item_code="I",
                    quantity=1,
                    unit_price=1,
                    gross_amount=1,
                ),
                TransactionTax(id="x1", transaction_id="t1", tax_code="V", tax_name="VAT"),
                TransactionTender(id="n1", transaction_id="t1", tender_type="Cash", amount=1),
            ]
        )
        await db.flush()
        db.add_all(
            [
                TransactionDiscount(id="d1", transaction_id="t1", kind="promo", amount=1),
                TransactionAdjustment(
                    id="a1",
                    transaction_id="t1",
                    adjustment_type="X",
                    proposed_values={},
                    rationale="r",
                    proposed_by="p",
                ),
                TransactionAdjustment(
                    id="a2",
                    adjustment_type="X",
                    proposed_values={},
                    rationale="r",
                    proposed_by="p",
                ),
                ExceptionTransaction(exception_id="e1", transaction_id="t1"),
                RegisterEventAdjustment(
                    id="ra1", event_id="ev1", proposed_values={}, rationale="r", proposed_by="p"
                ),
            ]
        )
        await db.commit()

        for model, row_id, expected in [
            (TransactionLine, "l1", "2026-10-01"),
            (TransactionTax, "x1", "2026-10-01"),
            (TransactionTender, "n1", "2026-10-01"),
            (TransactionDiscount, "d1", "2026-10-01"),
            (TransactionAdjustment, "a1", "2026-10-01"),
            (TransactionAdjustment, "a2", None),
            (RegisterEventAdjustment, "ra1", "2026-10-02"),
        ]:
            row = await db.get(model, row_id)
            assert row.business_date == expected, (model.__name__, row_id)
        link = (await db.execute(select(ExceptionTransaction))).scalar_one()
        assert link.business_date == "2026-10-01"

    run(scenario)


def test_a_return_carries_its_sales_date_at_ingest_and_when_linked_later():
    async def scenario(db):
        db.add(transaction("sale", "2026-10-01"))
        db.add(transaction("r1", "2026-10-03", "Return", original_transaction_id="sale"))
        db.add(transaction("r2", "2026-10-04", "Return", original_reference="ref"))
        await db.commit()
        assert (await db.get(CanonicalTransaction, "r1")).original_business_date == "2026-10-01"
        assert (await db.get(CanonicalTransaction, "r2")).original_business_date is None

        (await db.get(CanonicalTransaction, "r2")).original_transaction_id = "sale"
        await db.commit()
        assert (await db.get(CanonicalTransaction, "r2")).original_business_date == "2026-10-01"

    run(scenario)


def test_a_business_date_never_changes_after_receipt():
    async def scenario(db):
        db.add(transaction("sale", "2026-10-01"))
        db.add(TransactionTender(id="n1", transaction_id="sale", tender_type="Cash", amount=1))
        db.add(transaction("r1", "2026-10-03", "Return", original_transaction_id="sale"))
        await db.commit()

        (await db.get(CanonicalTransaction, "sale")).business_date = "2026-10-09"
        with pytest.raises(BusinessDateChanged):
            await db.commit()
        await db.rollback()

        (await db.get(TransactionTender, "n1")).business_date = "2026-10-09"
        with pytest.raises(BusinessDateChanged):
            await db.commit()
        await db.rollback()

        (await db.get(CanonicalTransaction, "r1")).original_business_date = "2026-10-09"
        with pytest.raises(BusinessDateChanged):
            await db.commit()
        await db.rollback()

        # Other edits still work.
        (await db.get(CanonicalTransaction, "sale")).store_id = "S2"
        await db.commit()

    run(scenario)


def test_no_application_code_assigns_a_business_date_except_the_insert_hook():
    import re
    from pathlib import Path

    root = Path(__file__).parents[3]
    pattern = re.compile(
        r"^\s*[\w.\[\]]+\.(original_)?business_date\s*=[^=]|\.values\([^)]*business_date"
    )
    offenders = []
    for folder in ("apps", "integrations"):
        for path in (root / folder).rglob("*.py"):
            parts = path.relative_to(root).parts
            if "tests" in parts or "development" in parts:
                continue
            if path.name == "business_date.py" and path.parent.name == "transactions":
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(root)}:{number}")
    assert offenders == []
