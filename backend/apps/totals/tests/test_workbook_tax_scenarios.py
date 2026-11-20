"""Sales audit workbook tax allocation, through POS ingest and store-day re-total."""

import asyncio
from decimal import Decimal

import pytest
from models import AuditTotal, AuditTotalDefinition, Base, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest.service import ingest
from apps.store_days.routes import retotal_store_day
from apps.totals.client_totals import CLIENT_TOTALS


@pytest.mark.parametrize("transaction_type,expected", [("Sale", "1.00"), ("Return", "-1.00")])
def test_approved_added_item_tax_flows_into_workbook_total(transaction_type, expected):
    from models import CanonicalTransaction

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                await db.commit()
                await ingest(
                    db,
                    "POS",
                    "d",
                    [
                        {
                            "source_record_id": "receipt",
                            "record_type": transaction_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "register_id": "001",
                            "amount": "11",
                        }
                    ],
                )
                await db.commit()
                tx = (await db.execute(select(CanonicalTransaction))).scalar_one()
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=tx.id,
                        adjustment_type="ItemAddition",
                        rationale="Receipt item verified",
                        proposed_values={
                            "item_code": "SKU",
                            "quantity": "1",
                            "unit_price": "10",
                            "tax_code": "TAX",
                            "tax_rate": "0.1",
                            "tax_summary_treatment": "add",
                        },
                    ),
                    db,
                    {"user": "maker", "role": "finance"},
                )
                await approve_adjustment(proposal["id"], db, {"user": "reviewer"})
                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                tax = (
                    await db.execute(
                        select(AuditTotal).where(
                            AuditTotal.total_name == "Configured: SLSTAXACC",
                            AuditTotal.level == "Store",
                        )
                    )
                ).scalar_one()
                assert tax.calculated_amount == Decimal(expected)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_workbook_tax_routes_store_amazon_and_ebay_registers_and_returns():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                records = []
                for register, tax in [
                    ("001", "1"),
                    ("892", "2"),
                    ("895", "3"),
                    ("896", "4"),
                    ("897", "5"),
                ]:
                    records.append(
                        {
                            "source_record_id": f"sale-{register}",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "register_id": register,
                            "amount": str(Decimal("10") + Decimal(tax)),
                            "lines": [
                                {
                                    "item_code": "SKU",
                                    "quantity": "1",
                                    "unit_price": "10",
                                    "tax_code": "TAX",
                                    "tax_amount": tax,
                                }
                            ],
                        }
                    )
                records.append(
                    {
                        "source_record_id": "return-amazon",
                        "record_type": "Return",
                        "event_time": "2026-10-01T11:00:00Z",
                        "store_id": "S1",
                        "register_id": "892",
                        "amount": "5.50",
                        "lines": [
                            {
                                "item_code": "SKU",
                                "quantity": "1",
                                "unit_price": "5",
                                "tax_code": "TAX",
                                "tax_amount": "0.50",
                            }
                        ],
                    }
                )
                result = await ingest(db, "POS", "taxes", records)
                assert result["quarantined"] == 0
                await db.commit()
                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.store_day_id == "day",
                                AuditTotal.total_name.in_(
                                    [
                                        "Configured: SLSTAXACC",
                                        "Configured: SLSTXAMZN",
                                        "Configured: SLSTXEBAY",
                                    ]
                                ),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {row.total_name: row.calculated_amount for row in totals} == {
                    "Configured: SLSTAXACC": Decimal("1"),
                    "Configured: SLSTXAMZN": Decimal("6.50"),
                    "Configured: SLSTXEBAY": Decimal("7"),
                }
        finally:
            await engine.dispose()

    asyncio.run(run())


TAX_VARIANCES = [
    pytest.param(
        "SLSTAXACC", "SLSTAXACCP", "SLSTAXACCO", "001", "SLSTAXACCO", id="store-sales-tax"
    ),
    pytest.param(
        "SLSTXAMZN", "SLSTXAMZNP", "SLSTXAMZNO", "892", "SLSTXAMZNP", id="amazon-sales-tax"
    ),
    pytest.param("SLSTXEBAY", "SLSTXEBAYP", "SLSTXEBAYO", "895", "SLSTXEBAYP", id="ebay-sales-tax"),
]


@pytest.mark.parametrize(("calculated", "declared_delta"), [("2", "-1"), ("2", "0"), ("2", "1")])
@pytest.mark.parametrize(
    (
        "calculated_total",
        "declared_total",
        "difference_total",
        "register",
        "source_reference",
    ),
    TAX_VARIANCES,
)
def test_workbook_tax_declaration_differences_create_cases_and_gate_close(
    install_controls,
    calculated,
    declared_delta,
    calculated_total,
    declared_total,
    difference_total,
    register,
    source_reference,
):
    from integrations.ontology.audit_controls import TotalRule
    from models import Case

    from apps.ingest.pos_formats.standard import StandardLog
    from apps.ingest.register_events import ingest_register_events
    from apps.store_days.closures import close_blocker

    install_controls(
        total_rules=[
            TotalRule(
                id="tax-difference",
                name="Tax difference",
                total_name=f"Configured: {difference_total}",
                balance_level="Store",
                comparison="ABS_GT",
                threshold=Decimal("0"),
                threshold_currency="USD",
                severity="High",
            )
        ]
    )
    declared = str(Decimal(calculated) + Decimal(declared_delta))

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                sale = {
                    "source_record_id": "tax-sale",
                    "record_type": "Sale",
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "register_id": register,
                    "amount": "12",
                    "lines": [
                        {
                            "item_code": "SKU-TAX",
                            "quantity": "1",
                            "unit_price": "10",
                            "tax_code": "TAX",
                            "tax_amount": calculated,
                        }
                    ],
                    "tenders": [{"tender_type": "Cash", "amount": "12"}],
                }
                result = await ingest(db, "POS", "tax-sale", [sale])
                assert result["quarantined"] == 0
                event = {
                    "source_record_id": "tax-declaration",
                    "store_id": "S1",
                    "business_date": "2026-10-01",
                    "register_id": "001",
                    "transaction_number": "1",
                    "event_time": "2026-10-01T11:00:00Z",
                    "cashier_id": "",
                    "salesperson_id": "",
                    "type": "total",
                    "rtlog_type": "TOTAL",
                    "sub_type": "",
                    "original_transaction_number": None,
                    "original_register_id": None,
                    "reason_code": None,
                    "vendor": None,
                    "value": declared,
                    "lines": [],
                    "discounts": [],
                    "taxes": [],
                    "tenders": [],
                    "details": {"user_references": [{"field": 1, "value": source_reference}]},
                }
                log = StandardLog(
                    "rtlog", "S1", "2026-10-01", "2026-10-01T00:00:00Z", "POS", [event]
                )
                assert (await ingest_register_events(db, log))["created"] == 1
                await db.commit()
                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                rows = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.total_name.in_(
                                    [
                                        f"Configured: {calculated_total}",
                                        f"Configured: {declared_total}",
                                        f"Configured: {difference_total}",
                                    ]
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                amounts = {row.total_name: row.calculated_amount for row in rows}
                difference = Decimal(calculated) - Decimal(declared)
                assert amounts == {
                    f"Configured: {calculated_total}": Decimal(calculated),
                    f"Configured: {declared_total}": Decimal(declared),
                    f"Configured: {difference_total}": difference,
                }
                cases = (
                    (
                        await db.execute(
                            select(Case).where(Case.case_type == "Rule breach: Tax difference")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(cases) == (difference != 0)
                if cases:
                    assert cases[0].total_exception_amount == abs(difference)
                    assert await close_blocker(db, await db.get(StoreDay, "day")) is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_uncoded_line_tax_is_held_for_review_and_retained_for_export_evidence():
    """An uncoded nonzero tax cannot silently pass audit or disappear from its detail."""
    from models import CanonicalTransaction, TransactionLine, TransactionTax
    from models import Exception as AuditException

    from apps.ingest import reconciliation

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(AuditTotalDefinition(**t, revision=1) for t in CLIENT_TOTALS)
                record = {
                    "source_record_id": "uncoded-tax",
                    "record_type": "Sale",
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "register_id": "001",
                    "amount": "11",
                    "lines": [
                        {
                            "item_code": "SKU",
                            "quantity": "1",
                            "unit_price": "10",
                            "tax_rate": "0.10",
                            "tax_amount": "1",
                        }
                    ],
                    "tenders": [{"tender_type": "Cash", "amount": "11"}],
                }
                result = await ingest(db, "POS", "uncoded", [record])
                assert result["quarantined"] == 0
                await reconciliation.reconcile(db)
                assert (
                    await db.execute(select(TransactionLine.tax_amount))
                ).scalar_one() == Decimal("1")
                assert (await db.execute(select(TransactionTax))).scalars().all() == []
                errors = (await db.execute(select(AuditException.exception_type))).scalars().all()
                assert errors == ["TAX_MISMATCH"]
                transaction = (await db.execute(select(CanonicalTransaction))).scalars().one()
                assert transaction.reconciliation_status == "Exception"
                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                tax_total = (
                    await db.execute(
                        select(AuditTotal).where(AuditTotal.total_name == "Configured: SLSTAXACC")
                    )
                ).scalar_one()
                assert tax_total.calculated_amount == Decimal("0")
                from datetime import UTC, datetime

                from models import ExportDestination

                from apps.exports.selection import build
                from apps.system.models import SystemOption
                from apps.system.options import EXPORT_UNIT_KEY

                destination = ExportDestination(
                    id="dest", name="ERP", kind="file", format="json", config={}
                )
                db.add_all(
                    [
                        destination,
                        SystemOption(
                            key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                        ),
                    ]
                )
                await db.flush()
                records, items, _, _ = await build(db, destination, "audited_transactions")
                assert items == []
                assert records == []
        finally:
            await engine.dispose()

    asyncio.run(run())
