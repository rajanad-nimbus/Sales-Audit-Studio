"""Tax summary corrections require independent review and invalidate Store Day totals."""

import asyncio
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_approved_tax_summary_correction_updates_tax_and_stales_day():
    from models import Base, CanonicalTransaction, TransactionAdjustment, TransactionTax

    from apps.corrections.history import build_history
    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest
    from apps.store_days.models import StoreDay

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "tax-summary-correction",
                    [
                        {
                            "source_record_id": "sale-tax-summary",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "107.50",
                            "lines": [
                                {
                                    "item_code": "SKU-TAX",
                                    "quantity": "1",
                                    "unit_price": "100.00",
                                    "gross_amount": "100.00",
                                    "tax_code": "TX",
                                    "tax_rate": "0.0750",
                                    "tax_amount": "7.50",
                                }
                            ],
                            "taxes": [
                                {
                                    "tax_code": "TX",
                                    "tax_name": "Sales tax",
                                    "rate": "0.0750",
                                    "taxable_amount": "100.00",
                                    "tax_amount": "2.50",
                                }
                            ],
                            "tenders": [{"tender_type": "Cash", "amount": "107.50"}],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                tax = (await db.execute(select(TransactionTax))).scalar_one()
                day = StoreDay(
                    id="day-tax-summary",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Open",
                    audit_version=1,
                    totals_stale=False,
                )
                db.add(day)
                await db.commit()

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="TaxDetail",
                        rationale="Receipt confirms $7.50 tax on the $100.00 taxable sale",
                        proposed_values={
                            "tax_id": tax.id,
                            "tax_code": "TX",
                            "tax_name": "Sales tax",
                            "rate": "0.075",
                            "taxable_amount": "100.00",
                            "tax_amount": "7.50",
                        },
                    ),
                    db,
                    {"user": "auditor", "role": "analyst"},
                )
                assert proposal["status"] == "Proposed"
                assert tax.tax_amount == Decimal("2.50")
                assert not day.totals_stale

                approved = await approve_adjustment(
                    proposal["id"], db, {"user": "finance-reviewer", "role": "finance"}
                )
                await db.refresh(tax)
                await db.refresh(day)
                adjustment = await db.get(TransactionAdjustment, proposal["id"])

                assert approved["status"] == "Approved"
                assert adjustment.proposed_by == "auditor"
                assert adjustment.reviewed_by == "finance-reviewer"
                assert tax.tax_amount == Decimal("7.50")
                assert transaction.detail_status == "Balanced"
                assert day.totals_stale
                changes = build_history({}, [adjustment])["changes"]
                assert len(changes) == 1
                assert changes[0]["before"]["tax_amount"] == "2.50"
                assert changes[0]["after"]["tax_amount"] == "7.50"
        finally:
            await engine.dispose()

    asyncio.run(run())
