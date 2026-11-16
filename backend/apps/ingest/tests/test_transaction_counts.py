"""Approved activity-count rules flag refund patterns without assuming a default limit."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.cases.models import Case
from apps.controls.foundation.models import FoundationReference
from apps.ingest.reconciliation import create_reconciliation_cases
from apps.ingest.transaction_counts import run_transaction_count_rules
from apps.transactions.models import CanonicalTransaction
from models import Base
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-12-01"
STAMP = datetime(2026, 12, 1, 10, tzinfo=UTC)


def refund_row(identifier, transaction_type, cashier, business_date=DAY, currency="USD"):
    return CanonicalTransaction(
        id=identifier,
        business_date=business_date,
        transaction_date=STAMP,
        event_timestamp=STAMP,
        processing_timestamp=STAMP,
        settlement_date=business_date,
        transaction_type=transaction_type,
        source_lineage="POS",
        currency=currency,
        signed_amount=Decimal("-12.00"),
        store_id="S1",
        register_id="R1",
        cashier_id=cashier,
        channel_id="Store",
    )


def test_approved_refund_count_rule_covers_all_scopes_and_is_rerun_safe(install_controls):
    from integrations.ontology.audit_controls import TransactionCountRule

    install_controls(
        transaction_count_rules=[
            TransactionCountRule(
                id="refunds-by-store",
                name="Store return count",
                transaction_types=("Return", "Refund"),
                error_code="EXCESSIVE_REFUNDS",
                balance_level="Store",
                comparison="GTE",
                threshold=4,
                start_date=DAY,
                location_traits=("Outlet",),
            ),
            TransactionCountRule(
                id="refunds-by-register",
                name="Register return count",
                transaction_types=("Return", "Refund"),
                error_code="EXCESSIVE_REFUNDS",
                balance_level="Register",
                comparison="GT",
                threshold=2,
                start_date=DAY,
            ),
            TransactionCountRule(
                id="refunds-by-cashier",
                name="Cashier return count",
                transaction_types=("Return", "Refund"),
                error_code="EXCESSIVE_REFUNDS",
                balance_level="Cashier",
                comparison="GTE",
                threshold=3,
                start_date=DAY,
            )
        ]
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="refund-store",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"location_traits": ["Outlet"]},
                        ),
                        refund_row("return-1", "Return", "C1"),
                        refund_row("return-2", "Return", "C1"),
                        refund_row("refund-3", "Refund", "C1", currency="CAD"),
                        refund_row("return-4", "Return", "C2"),
                        refund_row("sale-5", "Sale", "C1"),
                        refund_row("return-prior-day", "Return", "C1", "2026-11-30"),
                        refund_row("return-prior-day-2", "Return", "C1", "2026-11-30"),
                        refund_row("return-prior-day-3", "Refund", "C1", "2026-11-30"),
                        refund_row("return-prior-day-4", "Return", "C1", "2026-11-30"),
                    ]
                )
                await db.flush()
                findings = []

                def add(code, store, day, amount, currency, rule_id=None, rule_name=None):
                    findings.append(
                        (code, store, day, amount, [], currency, rule_id, rule_name)
                    )

                await run_transaction_count_rules(
                    db,
                    add,
                    business_date=DAY,
                )
                outside_effective_dates = []
                await run_transaction_count_rules(
                    db,
                    lambda *finding: outside_effective_dates.append(finding),
                    business_date="2026-11-30",
                )
                assert outside_effective_dates == []
                assert {finding[6] for finding in findings} == {
                    "refunds-by-store",
                    "refunds-by-register",
                    "refunds-by-cashier",
                }
                assert all(
                    finding[:5] == ("EXCESSIVE_REFUNDS", "S1", DAY, Decimal("0"), [])
                    and finding[5] is None
                    for finding in findings
                )

                await create_reconciliation_cases(db, findings)
                await create_reconciliation_cases(db, findings)
                exceptions = (
                    (await db.execute(select(DBException))).scalars().all()
                )
                cases = (await db.execute(select(Case))).scalars().all()
                assert len(exceptions) == 3
                assert {exception.detection_rule_id for exception in exceptions} == {
                    "refunds-by-store",
                    "refunds-by-register",
                    "refunds-by-cashier",
                }
                assert len(cases) == 3
                assert {case.case_type for case in cases} == {"Excessive Refund Activity"}
        finally:
            await engine.dispose()

    asyncio.run(run())
