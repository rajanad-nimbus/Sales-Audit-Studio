"""Post-correction Shopify revision review must prove current audit and settlement outcomes."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.cases.shopify_revision_review import (
    ShopifyRevisionReview,
    review_shopify_revisions,
)
from apps.corrections.models import TransactionAdjustment
from apps.ingest import reconciliation, service
from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.store_days.models import AuditTotal, StoreDay
from apps.transactions.models import CanonicalTransaction
from fastapi import HTTPException
from models import AuditEvent, Base, Case
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
SETTLEMENT_DATE = "2026-10-02"
FINANCE = {"user": "reviewer@example.test", "role": "finance"}


async def prepare_revision_case(db, *, bank_amount="90.00", cancelled=False, full_refund=False):
    await service.ingest(
        db,
        "Shopify",
        "shopify-original",
        [
            {
                "source_record_id": "SHOP-ORDER-1",
                "record_type": "Order",
                "store_id": "S1",
                "event_time": f"{DAY}T10:00:00Z",
                "amount": "100.00",
                "currency": "USD",
                "payment_reference": "PAY-1",
                "financial_status": "paid",
                "cancelled_at": None,
            }
        ],
    )
    await service.ingest(
        db,
        "Shopify",
        "shopify-revision",
        [
            {
                "source_record_id": "SHOP-ORDER-1",
                "record_type": "Order",
                "store_id": "S1",
                "event_time": f"{DAY}T10:00:00Z",
                "amount": "90.00",
                "currency": "USD",
                "payment_reference": "PAY-1",
                "financial_status": "refunded" if cancelled else "paid",
                "cancelled_at": f"{DAY}T11:00:00Z" if cancelled else None,
            }
        ],
    )
    transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
    case = (await db.execute(select(Case))).scalar_one()
    sources = (
        await db.execute(
            select(SourceRecord).where(SourceRecord.source_record_id == "SHOP-ORDER-1")
        )
    ).scalars().all()
    revision = next(row for row in sources if row.status == "Quarantined")
    detection_at = datetime.now(UTC) - timedelta(seconds=10)
    revision.received_at = detection_at
    now = datetime.now(UTC)
    transaction.signed_amount = Decimal("90.00")
    transaction.reconciliation_status = "Unmatched"
    adjustment = TransactionAdjustment(
        id="revision-adjustment-1",
        transaction_id=transaction.id,
        source_record_id=revision.id,
        adjustment_type="Amount",
        proposed_values={"corrected_amount": "90.00"},
        rationale="Finance approved the revised Shopify order.",
        status="Approved",
        proposed_by="maker@example.test",
        reviewed_by="approver@example.test",
        reviewed_at=now - timedelta(seconds=5),
    )
    db.add(adjustment)
    db.add(
        AuditEvent(
            id="revision-detected-event",
            event_type="SHOPIFY_ORDER_REVISION_DETECTED",
            actor="shopify-connector",
            object_type="ShopifyOrderRevision",
            object_id=revision.id,
            case_id=case.id,
            action_description="A changed Shopify order snapshot was quarantined",
            after_state={
                "transaction_id": transaction.id,
                "source_record_id": revision.id,
            },
            created_at=detection_at,
        )
    )
    await service.ingest(
        db,
        "Processor",
        "processor-1",
        [
            {
                "source_record_id": "CAPTURE-1",
                "record_type": "Capture",
                "store_id": "S1",
                "event_time": f"{DAY}T10:00:00Z",
                "amount": "90.00",
                "currency": "USD",
                "payment_reference": "PAY-1",
                "settled_on": f"{SETTLEMENT_DATE}T10:00:00Z",
            }
        ],
    )
    if full_refund:
        await service.ingest(
            db,
            "Shopify",
            "shopify-full-refund",
            [
                {
                    "source_record_id": "SHOP-REFUND-1",
                    "record_type": "Refund",
                    "store_id": "S1",
                    "event_time": f"{DAY}T11:30:00Z",
                    "amount": "90.00",
                    "currency": "USD",
                    "payment_reference": "PAY-1",
                    "order_id": "PAY-1",
                    "refund_id": "REFUND-1",
                }
            ],
        )
        await service.ingest(
            db,
            "Processor",
            "processor-refund-1",
            [
                {
                    "source_record_id": "PROCESSOR-REFUND-1",
                    "record_type": "Refund",
                    "store_id": "S1",
                    "event_time": f"{DAY}T11:31:00Z",
                    "amount": "90.00",
                    "currency": "USD",
                    "payment_reference": "PAY-1",
                    "settled_on": f"{SETTLEMENT_DATE}T10:00:00Z",
                }
            ],
        )
    await service.ingest(
        db,
        "Bank",
        "bank-1",
        [
            {
                "source_record_id": "DEPOSIT-1",
                "record_type": "Deposit",
                "store_id": "S1",
                "event_time": f"{SETTLEMENT_DATE}T10:00:00Z",
                "amount": bank_amount,
                "currency": "USD",
                "settled_on": f"{SETTLEMENT_DATE}T10:00:00Z",
            },
            *(
                [
                    {
                        "source_record_id": "WITHDRAWAL-1",
                        "record_type": "Withdrawal",
                        "store_id": "S1",
                        "event_time": f"{SETTLEMENT_DATE}T11:00:00Z",
                        "amount": "90.00",
                        "currency": "USD",
                        "settled_on": f"{SETTLEMENT_DATE}T11:00:00Z",
                    }
                ]
                if full_refund
                else []
            ),
        ],
    )
    day = StoreDay(
        id="shopify-revision-day",
        store_id="S1",
        business_date=DAY,
        status="Closed",
        audit_version=1,
        totals_stale=False,
    )
    db.add(day)
    await db.flush()
    db.add(
        AuditTotal(
            id="current-total-1",
            store_day_id=day.id,
            audit_version=1,
            total_name="NET_SALES",
            calculated_amount=Decimal("0.00" if full_refund else "90.00"),
            currency="USD",
            created_at=datetime.now(UTC) - timedelta(seconds=2),
        )
    )
    db.add(
        ReconciliationPolicy(
            id="revision-policy",
            name="Revision settlement policy",
            amount_tolerance=Decimal("0"),
            amount_tolerance_currency="USD",
            settlement_day_tolerance=1,
            duplicate_lookback_days=0,
            active=True,
        )
    )
    await reconciliation.reconcile(db, DAY, store_ids={"S1"})
    await reconciliation.reconcile_bank_settlements(db, SETTLEMENT_DATE, store_ids={"S1"})
    return case.id, transaction.id, revision.id


def run(scenario_fn):
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                return await scenario_fn(db)
        finally:
            await engine.dispose()

    return asyncio.run(scenario())


def test_shopify_revision_case_closes_after_correction_reaudit_and_bank_match():
    async def scenario(db):
        case_id, transaction_id, revision_id = await prepare_revision_case(db)

        result = await review_shopify_revisions(
            case_id,
            ShopifyRevisionReview(rationale="Reviewed corrected order and settled payment."),
            db,
            FINANCE,
        )

        case = await db.get(Case, case_id)
        exception = (
            await db.execute(
                select(DBException).where(
                    DBException.exception_type == "SHOPIFY_ORDER_REVISION_REVIEW"
                )
            )
        ).scalar_one()
        review = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == case_id,
                    AuditEvent.event_type == "SHOPIFY_ORDER_REVISION_REVIEWED",
                )
            )
        ).scalar_one()
        assert result == {"case_id": case_id, "status": "Closed", "verified": True}
        assert case.status == "Closed"
        assert exception.status == "Resolved"
        assert review.after_state["transaction_ids"] == [transaction_id]
        assert review.after_state["source_record_ids"] == [revision_id]
        assert review.after_state["audit_version"] == 1

    run(scenario)


def test_shopify_revision_case_stays_open_when_bank_reconciliation_has_variance():
    async def scenario(db):
        case_id, _, _ = await prepare_revision_case(db, bank_amount="80.00")

        with pytest.raises(HTTPException, match="BANK_VARIANCE"):
            await review_shopify_revisions(
                case_id,
                ShopifyRevisionReview(rationale="Review payment settlement after correction."),
                db,
                FINANCE,
            )

        case = await db.get(Case, case_id)
        exception = (
            await db.execute(
                select(DBException).where(
                    DBException.exception_type == "SHOPIFY_ORDER_REVISION_REVIEW"
                )
            )
        ).scalar_one()
        assert case.status == "Open"
        assert exception.status == "Open"
        assert (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == case_id,
                    AuditEvent.event_type == "SHOPIFY_ORDER_REVISION_REVIEWED",
                )
            )
        ).scalars().all() == []

    run(scenario)


def test_shopify_revision_case_stays_open_without_independently_approved_correction():
    async def scenario(db):
        case_id, _, _ = await prepare_revision_case(db)
        adjustment = await db.get(TransactionAdjustment, "revision-adjustment-1")
        adjustment.status = "Proposed"
        await db.flush()

        with pytest.raises(HTTPException, match="independently approved governed correction"):
            await review_shopify_revisions(
                case_id,
                ShopifyRevisionReview(rationale="Review corrected order after approval."),
                db,
                FINANCE,
            )

        case = await db.get(Case, case_id)
        assert case.status == "Open"

    run(scenario)


def test_shopify_revision_case_stays_open_when_closed_day_totals_are_stale():
    async def scenario(db):
        case_id, _, _ = await prepare_revision_case(db)
        day = await db.get(StoreDay, "shopify-revision-day")
        day.totals_stale = True
        await db.flush()

        with pytest.raises(HTTPException, match="Re-total the closed Store Day"):
            await review_shopify_revisions(
                case_id,
                ShopifyRevisionReview(rationale="Review corrected order and current totals."),
                db,
                FINANCE,
            )

        assert (await db.get(Case, case_id)).status == "Open"

    run(scenario)


def test_shopify_cancellation_revision_cannot_close_without_refund_lifecycle():
    async def scenario(db):
        case_id, _, _ = await prepare_revision_case(db, cancelled=True)

        with pytest.raises(HTTPException, match="Reconcile every Shopify refund"):
            await review_shopify_revisions(
                case_id,
                ShopifyRevisionReview(rationale="Review the canceled order and refund evidence."),
                db,
                FINANCE,
            )

        assert (await db.get(Case, case_id)).status == "Open"

    run(scenario)


def test_shopify_cancellation_revision_closes_only_after_full_refund_and_bank_outflow_match():
    async def scenario(db):
        case_id, transaction_id, revision_id = await prepare_revision_case(
            db, cancelled=True, full_refund=True
        )

        result = await review_shopify_revisions(
            case_id,
            ShopifyRevisionReview(rationale="Verified full refund and net bank settlement."),
            db,
            FINANCE,
        )

        review = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == case_id,
                    AuditEvent.event_type == "SHOPIFY_ORDER_REVISION_REVIEWED",
                )
            )
        ).scalar_one()
        assert result == {"case_id": case_id, "status": "Closed", "verified": True}
        assert review.after_state["transaction_ids"] == [transaction_id]
        assert review.after_state["source_record_ids"] == [revision_id]
        assert review.after_state["shopify_refund_transaction_ids"]
        assert review.after_state["processor_refund_transaction_ids"]
        assert review.after_state["bank_transaction_ids"]

    run(scenario)
