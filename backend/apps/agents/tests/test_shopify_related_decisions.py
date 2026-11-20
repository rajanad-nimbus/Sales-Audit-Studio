"""Exact-order prior Finance decisions are investigation evidence, with duplicates/conflicts visible."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.agents.agent_tools import EvidenceTools
from apps.agents.investigation_service import case_source_rows, evidence_for_requirement
from apps.ingest.common import LINEAGE
from models import (
    Base,
    CanonicalTransaction,
    Case,
    ExceptionTransaction,
    HumanDecision,
    Recommendation,
    SourceRecord,
)
from models import (
    Exception as DBException,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.mark.parametrize(
    ("decisions", "expected_count", "expected_duplicate", "expected_conflict"),
    [
        ([], 0, False, False),
        (["Approved"], 1, False, False),
        (["Approved", "Approved"], 2, True, False),
        (["Approved", "Rejected"], 2, False, True),
    ],
    ids=["no-prior-decision", "single-decision", "duplicate-decision", "conflicting-decisions"],
)
def test_shopify_refund_investigation_reads_exact_order_decision_history(
    decisions, expected_count, expected_duplicate, expected_conflict
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime.now(UTC)
                current_case = Case(
                    id="current-case",
                    case_number="CASE-SHOPIFY-REFUND",
                    case_type="Shopify Refund Requires Manual Review",
                    business_date="2026-10-02",
                    store_id="S1",
                    status="Open",
                )
                current_rows = []
                for transaction_type, record_id, amount in (
                    ("Order", "current-order-source", Decimal("100.00")),
                    ("Refund", "current-refund-source", Decimal("25.00")),
                ):
                    source = SourceRecord(
                        id=record_id,
                        source_system="Shopify",
                        source_version="test-v1",
                        source_record_id=record_id,
                        delivery_id=record_id,
                        payload=b"{}",
                        payload_hash=record_id.ljust(64, "0")[:64],
                        received_at=now,
                        source_event_time=now,
                    )
                    transaction = CanonicalTransaction(
                        id=f"tx-{record_id}",
                        business_date="2026-10-02",
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date="2026-10-02",
                        transaction_type=transaction_type,
                        source_lineage=LINEAGE["Shopify"],
                        currency="USD",
                        signed_amount=amount,
                        store_id="S1",
                        channel_id="ecommerce",
                        payment_reference="ORDER-9001",
                        source_record_id=source.id,
                    )
                    current_rows.extend((source, transaction))

                prior_rows = []
                for index, decision_value in enumerate(decisions):
                    suffix = str(index + 1)
                    prior_case = Case(
                        id=f"prior-case-{suffix}",
                        case_number=f"CASE-PRIOR-{suffix}",
                        case_type="Shopify Order Review",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Closed",
                    )
                    prior_source = SourceRecord(
                        id=f"prior-source-{suffix}",
                        source_system="Shopify",
                        source_version="test-v1",
                        source_record_id=f"prior-order-{suffix}",
                        delivery_id=f"prior-delivery-{suffix}",
                        payload=b"{}",
                        payload_hash=(f"prior-{suffix}".ljust(64, "0"))[:64],
                        received_at=now,
                        source_event_time=now,
                    )
                    prior_transaction = CanonicalTransaction(
                        id=f"prior-tx-{suffix}",
                        business_date="2026-10-01",
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date="2026-10-01",
                        transaction_type="Order",
                        source_lineage=LINEAGE["Shopify"],
                        currency="USD",
                        signed_amount=Decimal("100.00"),
                        store_id="S1",
                        channel_id="ecommerce",
                        payment_reference="ORDER-9001",
                        source_record_id=prior_source.id,
                    )
                    exception = DBException(
                        id=f"prior-exception-{suffix}",
                        case_id=prior_case.id,
                        exception_type="SHOPIFY_EOD_TOTAL_MISMATCH",
                        exception_family="Shopify Reconciliation",
                        source_system="Shopify",
                        detection_origin="Reconciliation",
                        detection_rule_id="SHOPIFY_EOD_TOTAL_MISMATCH",
                        exception_amount=Decimal("25.00"),
                        estimated_exposure=Decimal("25.00"),
                        severity="Medium",
                        confidence="High",
                        close_impact="No",
                    )
                    recommendation = Recommendation(
                        id=f"prior-recommendation-{suffix}",
                        case_id=prior_case.id,
                        investigation_id=f"prior-investigation-{suffix}",
                        disposition_type="Escalation",
                        action_class="Manual Review",
                        expected_workflow="Review prior reconciliation",
                        financial_impact=Decimal("25.00"),
                        confidence="High",
                        status="Approved",
                    )
                    human_decision = HumanDecision(
                        id=f"prior-decision-{suffix}",
                        case_id=prior_case.id,
                        recommendation_id=recommendation.id,
                        decision_type="Approve",
                        decision=decision_value,
                        actor=f"finance-{suffix}",
                        authority_check="RequireHuman",
                    )
                    link = ExceptionTransaction(
                        exception_id=exception.id,
                        transaction_id=prior_transaction.id,
                    )
                    prior_rows.extend(
                        [
                            prior_case,
                            prior_source,
                            prior_transaction,
                            exception,
                            recommendation,
                            human_decision,
                            link,
                        ]
                    )

                db.add_all([current_case, *current_rows, *prior_rows])
                await db.commit()

                requirements = ["Shopify order", "Refund record", "Manual reconciliation decision"]
                rows = await case_source_rows(db, current_case, requirements)
                evidence = evidence_for_requirement(
                    "Manual reconciliation decision",
                    rows,
                    exception_type="SHOPIFY_REFUND_MANUAL_REVIEW",
                )
                assert len(evidence) == expected_count
                if not expected_count:
                    assert evidence == []
                else:
                    assert {item["source_system"] for item in evidence} == {
                        "Prior sales audit decision"
                    }
                    assert all(
                        item["source_record_id"].startswith("prior-decision-") for item in evidence
                    )
                    assert {item["truncated"] for item in evidence} == {False}

                    tools = EvidenceTools(
                        db, current_case, allowed={"list_related_shopify_decisions"}
                    )
                    listed = await tools.call("list_related_shopify_decisions", {})
                    assert len(listed["decisions"]) == expected_count
                    assert {row["duplicate_decision"] for row in listed["decisions"]} == {
                        expected_duplicate
                    }
                    assert {row["conflict_detected"] for row in listed["decisions"]} == {
                        expected_conflict
                    }
                    assert all(
                        row["payment_reference"] == "ORDER-9001" for row in listed["decisions"]
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())
