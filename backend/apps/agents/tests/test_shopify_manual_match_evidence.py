"""Approved manual reconciliation is exact, time-bounded Shopify refund evidence."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.agents.evidence_sources import related_shopify_decisions_for_case
from apps.agents.investigation_service import case_source_rows, evidence_for_requirement
from apps.ingest.common import LINEAGE
from apps.ingest.models import ReconciliationMatch
from models import (
    Base,
    CanonicalTransaction,
    Case,
    ExceptionTransaction,
    SourceRecord,
)
from models import Exception as DBException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_shopify_refund_evidence_includes_only_prior_approved_exact_manual_matches():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                cutoff = datetime(2026, 10, 2, 12, tzinfo=UTC)
                case = Case(
                    id="refund-case",
                    case_number="CASE-REFUND",
                    case_type="Shopify Refund Requires Manual Review",
                    business_date="2026-10-02",
                    store_id="S1",
                    status="Open",
                )

                def source(source_id, system):
                    return SourceRecord(
                        id=source_id,
                        source_system=system,
                        source_version="test-v1",
                        source_record_id=source_id,
                        delivery_id=source_id,
                        payload=b"{}",
                        payload_hash=source_id.ljust(64, "0")[:64],
                        received_at=cutoff,
                        source_event_time=cutoff,
                    )

                def transaction(tx_id, source_id, *, order_id, event_time, store="S1"):
                    return CanonicalTransaction(
                        id=tx_id,
                        business_date="2026-10-01",
                        transaction_date=event_time,
                        event_timestamp=event_time,
                        processing_timestamp=event_time,
                        settlement_date="2026-10-01",
                        transaction_type="Order",
                        source_lineage=LINEAGE["Shopify"],
                        currency="USD",
                        signed_amount=Decimal("100.00"),
                        store_id=store,
                        channel_id="ecommerce",
                        payment_reference=order_id,
                        source_record_id=source_id,
                    )

                current_order = transaction(
                    "current-order", "current-source", order_id="ORDER-1", event_time=cutoff
                )
                current_order.business_date = case.business_date
                current_exception = DBException(
                    id="current-exception",
                    case_id=case.id,
                    exception_type="SHOPIFY_REFUND_MANUAL_REVIEW",
                    exception_family="Shopify Reconciliation",
                    source_system="Shopify",
                    detection_origin="Reconciliation",
                    detection_rule_id="SHOPIFY_REFUND_MANUAL_REVIEW",
                    exception_amount=Decimal("25.00"),
                    estimated_exposure=Decimal("25.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="No",
                )
                old_order = transaction(
                    "old-order", "old-source", order_id="ORDER-1", event_time=cutoff.replace(day=1)
                )
                wrong_order = transaction(
                    "wrong-order",
                    "wrong-source",
                    order_id="ORDER-2",
                    event_time=cutoff.replace(day=1),
                )
                db.add_all(
                    [
                        case,
                        source("current-source", "Shopify"),
                        current_order,
                        current_exception,
                        ExceptionTransaction(
                            exception_id=current_exception.id,
                            transaction_id=current_order.id,
                        ),
                        source("old-source", "Shopify"),
                        old_order,
                        source("wrong-source", "Shopify"),
                        wrong_order,
                        ReconciliationMatch(
                            id="approved-match",
                            transaction_ids=["old-order"],
                            store_id="S1",
                            match_type="Shopify to POS",
                            status="Approved",
                            rationale="Matched exact order reference",
                            proposed_by="finance-proposer",
                            reviewed_by="finance-reviewer",
                            reviewed_at=cutoff.replace(day=1, hour=10),
                        ),
                        ReconciliationMatch(
                            id="proposed-match",
                            transaction_ids=["old-order"],
                            store_id="S1",
                            match_type="Shopify to POS",
                            status="Proposed",
                            rationale="Pending review",
                            proposed_by="finance-proposer",
                        ),
                        ReconciliationMatch(
                            id="rejected-match",
                            transaction_ids=["old-order"],
                            store_id="S1",
                            match_type="Shopify to POS",
                            status="Rejected",
                            rationale="Wrong counterpart",
                            proposed_by="finance-proposer",
                            reviewed_by="finance-reviewer",
                            reviewed_at=cutoff.replace(day=1, hour=11),
                        ),
                        ReconciliationMatch(
                            id="future-match",
                            transaction_ids=["old-order"],
                            store_id="S1",
                            match_type="Shopify to POS",
                            status="Approved",
                            rationale="Decision after refund",
                            proposed_by="finance-proposer",
                            reviewed_by="finance-reviewer",
                            reviewed_at=cutoff.replace(hour=13),
                        ),
                        ReconciliationMatch(
                            id="wrong-order-match",
                            transaction_ids=["wrong-order"],
                            store_id="S1",
                            match_type="Shopify to POS",
                            status="Approved",
                            rationale="Different order",
                            proposed_by="finance-proposer",
                            reviewed_by="finance-reviewer",
                            reviewed_at=cutoff.replace(day=1, hour=9),
                        ),
                    ]
                )
                await db.commit()
                decisions, truncated = await related_shopify_decisions_for_case(
                    db,
                    case,
                    [(current_order, await db.get(SourceRecord, "current-source"))],
                )
                assert truncated is False
                assert [decision["decision_id"] for decision in decisions] == ["approved-match"]
                assert decisions[0]["source_system"] == "Reconciliation Match"
                assert decisions[0]["actor"] == "finance-reviewer"
                assert decisions[0]["rationale"] == "Matched exact order reference"
                rows = await case_source_rows(
                    db,
                    case,
                    ["Shopify order", "Refund record", "Manual reconciliation decision"],
                )
                evidence = evidence_for_requirement(
                    "Manual reconciliation decision",
                    rows,
                    exception_type="SHOPIFY_REFUND_MANUAL_REVIEW",
                )
                assert len(evidence) == 1
                assert evidence[0]["source_system"] == "Reconciliation Match"
                assert evidence[0]["source_record_id"] == "approved-match"
                assert evidence[0]["actor"] == "finance-reviewer"
                assert evidence[0]["rationale"] == "Matched exact order reference"
        finally:
            await engine.dispose()

    asyncio.run(run())
