"""Configured item-discount limits compare recorded discounts with their own sale lines."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.ingest import audit_rules, reconciliation
from apps.transactions.models import CanonicalTransaction, TransactionDiscount, TransactionLine
from integrations.ontology.audit_controls import AuditControls, TransactionRule
from integrations.ontology.ontology_integration import integration
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def test_configured_discount_over_item_price_flags_only_the_excess_and_rechecks(monkeypatch):
    rule = TransactionRule(
        id="line-discount-limit",
        name="Discount must not exceed item price",
        error_code="DISCOUNT_EXCEEDS_ITEM_PRICE",
        conditions=(),
        record_type="Sale",
        start_date=DAY,
        end_date=DAY,
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", transaction_rules=(rule,)),
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                transactions = []
                for tx_id, tx_type, amount in (
                    ("below", "Sale", "100"),
                    ("equal", "Sale", "100"),
                    ("over", "Sale", "100"),
                    ("return", "Return", "-100"),
                    ("unallocated", "Sale", "100"),
                ):
                    row = CanonicalTransaction(
                        id=tx_id,
                        business_date=DAY,
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=DAY,
                        transaction_type=tx_type,
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal(amount),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Unmatched",
                    )
                    transactions.append(row)
                    db.add(row)
                await db.flush()

                for tx_id in ("below", "equal", "over", "return"):
                    db.add(
                        TransactionLine(
                            id=f"line-{tx_id}",
                            transaction_id=tx_id,
                            line_no=1,
                            item_code="SKU-1",
                            quantity=1,
                            unit_price=100,
                            gross_amount=100,
                        )
                    )
                for discount_id, tx_id, line_no, amount in (
                    ("d-below", "below", 1, "99.99"),
                    ("d-equal", "equal", 1, "100.00"),
                    ("d-over-a", "over", 1, "60.00"),
                    ("d-over-b", "over", 1, "40.01"),
                    ("d-return", "return", 1, "101.00"),
                    ("d-unallocated", "unallocated", None, "101.00"),
                ):
                    db.add(
                        TransactionDiscount(
                            id=discount_id,
                            transaction_id=tx_id,
                            line_no=line_no,
                            kind="Coupon",
                            amount=Decimal(amount),
                        )
                    )
                await db.flush()

                findings = []

                def capture(code, amount, transaction, **details):
                    findings.append((code, amount, transaction.id, details["detection_rule_id"]))

                await audit_rules.run_configured_transaction_rules(db, transactions, capture)
                assert findings == [("DISCOUNT_EXCEEDS_ITEM_PRICE", Decimal("0.01"), "over", rule.id)]
                definition = await reconciliation.error_definition(
                    db, "DISCOUNT_EXCEEDS_ITEM_PRICE"
                )
                assert definition["label"] == "Discount exceeds item price"
                assert "Discount detail" in definition["evidence"]
                assert await audit_rules.recheck_correctable_detail(
                    db,
                    [row for row in transactions if row.id in {"over", "equal"}],
                    "DISCOUNT_EXCEEDS_ITEM_PRICE",
                ) == {"over"}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_approved_total_discount_rule_flags_coupon_over_transaction_amount_and_rechecks(monkeypatch):
    rule = TransactionRule(
        id="discount-total-limit",
        name="Discount total must not exceed transaction amount",
        error_code="DISCOUNT_EXCEEDS_TRANSACTION",
        conditions=({"field": "discount_total", "operator": "gt_transaction_amount", "value": None},),
        record_type="Sale",
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-test", transaction_rules=(rule,)),
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)

                def transaction_row(transaction_id, transaction_type, amount):
                    return CanonicalTransaction(
                        id=transaction_id,
                        business_date=DAY,
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=DAY,
                        transaction_type=transaction_type,
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal(amount),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Unmatched",
                    )

                over = transaction_row("over-discount", "Sale", "100.00")
                balanced = transaction_row("balanced-discount", "Sale", "100.00")
                return_tx = transaction_row("return-discount", "Return", "-100.00")
                db.add_all([over, balanced, return_tx])
                db.add_all(
                    [
                        TransactionLine(
                            id="line-over",
                            transaction_id=over.id,
                            line_no=1,
                            item_code="SKU-1",
                            quantity=Decimal("1"),
                            unit_price=Decimal("220.00"),
                            gross_amount=Decimal("220.00"),
                        ),
                        TransactionLine(
                            id="line-balanced",
                            transaction_id=balanced.id,
                            line_no=1,
                            item_code="SKU-2",
                            quantity=Decimal("1"),
                            unit_price=Decimal("200.00"),
                            gross_amount=Decimal("200.00"),
                        ),
                        TransactionLine(
                            id="line-return",
                            transaction_id=return_tx.id,
                            line_no=1,
                            item_code="SKU-3",
                            quantity=Decimal("-1"),
                            unit_price=Decimal("220.00"),
                            gross_amount=Decimal("-220.00"),
                        ),
                        TransactionDiscount(
                            id="coupon-over-a",
                            transaction_id=over.id,
                            line_no=None,
                            kind="Coupon",
                            amount=Decimal("70.00"),
                        ),
                        TransactionDiscount(
                            id="coupon-over-b",
                            transaction_id=over.id,
                            line_no=None,
                            kind="Coupon",
                            amount=Decimal("50.00"),
                        ),
                        TransactionDiscount(
                            id="coupon-balanced",
                            transaction_id=balanced.id,
                            line_no=None,
                            kind="Coupon",
                            amount=Decimal("100.00"),
                        ),
                        TransactionDiscount(
                            id="coupon-return",
                            transaction_id=return_tx.id,
                            line_no=None,
                            kind="Coupon",
                            amount=Decimal("120.00"),
                        ),
                    ]
                )
                await db.flush()
                findings = []
                await audit_rules.run_configured_transaction_rules(
                    db,
                    [over, balanced, return_tx],
                    lambda code, amount, row, **details: findings.append(
                        (code, amount, row.id, details["detection_rule_id"])
                    ),
                )
                definition = await reconciliation.error_definition(
                    db, "DISCOUNT_EXCEEDS_TRANSACTION"
                )
                assert definition["label"] == "Discount exceeds transaction amount"
                assert "Discount detail" in definition["evidence"]
                still_invalid = await audit_rules.recheck_correctable_detail(
                    db, [over, balanced, return_tx], "DISCOUNT_EXCEEDS_TRANSACTION"
                )
                over_discount = await db.get(TransactionDiscount, "coupon-over-b")
                over_discount.amount = Decimal("30.00")
                assert await audit_rules.recheck_correctable_detail(
                    db, [over, balanced, return_tx], "DISCOUNT_EXCEEDS_TRANSACTION"
                ) == set()
                return findings, still_invalid
        finally:
            await engine.dispose()

    assert asyncio.run(run()) == (
        [("DISCOUNT_EXCEEDS_TRANSACTION", Decimal("20.00"), "over-discount", rule.id)],
        {"over-discount"},
    )
