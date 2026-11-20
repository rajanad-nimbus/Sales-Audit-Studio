"""Possible Shopify duplicates stay in human review until a remedy is actually chosen."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.cases.models import EvidenceSnapshot, ExceptionTransaction
from apps.cases.models import Exception as CaseException
from apps.cases.records import create_decision
from apps.cases.schemas import HumanDecisionCreate
from apps.cases.shopify_duplicate_review import (
    DistinctOrderDecision,
    record_distinct_order_decision,
)
from apps.ingest.models import SourceRecord
from apps.transactions.models import CanonicalTransaction, TransactionLine
from models import (
    AuditEvent,
    Base,
    Case,
    HumanDecision,
    Recommendation,
    ValidationObligation,
    Workflow,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance@example.test", "role": "finance"}


def test_possible_duplicate_escalation_does_not_cancel_or_claim_validation():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="possible-duplicate",
                    case_number="CASE-SHOPIFY-POSSIBLE-DUPLICATE",
                    case_type="Possible Duplicate Shopify Order",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="In Review",
                    investigation_status="Ready for Decision",
                    currency="USD",
                    total_exception_amount=Decimal("100.00"),
                )
                recommendation = Recommendation(
                    id="manual-review",
                    case_id=case.id,
                    investigation_id="investigation-1",
                    disposition_type="Escalation",
                    action_class="Manual Review",
                    expected_workflow=(
                        "Compare both order timelines and confirm with the customer or merchant "
                        "before deciding whether either order needs correction."
                    ),
                    financial_impact=Decimal("100.00"),
                    confidence="Medium",
                    status="Proposed",
                )
                db.add_all([case, recommendation])
                await db.commit()

                decision = await create_decision(
                    HumanDecisionCreate(
                        case_id=case.id,
                        recommendation_id=recommendation.id,
                        decision_type="Finance",
                        decision="Escalated",
                        rationale="Merchant confirmation is needed before selecting a remedy.",
                    ),
                    db,
                    FINANCE,
                )

                await db.refresh(case)
                await db.refresh(recommendation)
                assert decision.decision == "Escalated"
                assert recommendation.status == "Escalated"
                assert case.status == "Escalated"
                assert (
                    await db.execute(select(Workflow).where(Workflow.case_id == case.id))
                ).scalars().all() == []
                assert (
                    await db.execute(
                        select(ValidationObligation).where(ValidationObligation.case_id == case.id)
                    )
                ).scalars().all() == []
                saved_decisions = (
                    (
                        await db.execute(
                            select(HumanDecision).where(HumanDecision.case_id == case.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(saved_decisions) == 1
                audit = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.case_id == case.id,
                                AuditEvent.event_type == "HUMAN_DECISION",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(audit) == 1
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_confirmed_distinct_orders_are_audited_and_version_bound():
    async def scenario(other_exception_open: bool, pending_validation: bool = False):
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="distinct-case",
                    case_number="CASE-SHOPIFY-DISTINCT",
                    case_type="Possible Duplicate Shopify Order",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation" if pending_validation else "In Review",
                    investigation_status="Validating" if pending_validation else "In Progress",
                    currency="USD",
                    total_exception_amount=Decimal("100.00"),
                )
                exception = CaseException(
                    id="possible-duplicate-exception",
                    case_id=case.id,
                    exception_type="SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    exception_family="Duplicate",
                    source_system="Shopify",
                    detection_origin="Reconciliation",
                    detection_rule_id="SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    exception_amount=Decimal("100.00"),
                    estimated_exposure=Decimal("100.00"),
                    severity="Medium",
                    confidence="Medium",
                    close_impact="None",
                    status="Pending Validation" if pending_validation else "Open",
                )
                sources = [
                    SourceRecord(
                        id=f"source-{i}",
                        source_system="Shopify",
                        source_version="v1",
                        source_record_id=f"order-{i}",
                        delivery_id="delivery",
                        payload=b'{"customer_id":"customer-1","financial_status":"paid"}',
                        payload_hash=f"hash-{i}",
                        received_at=datetime(2026, 10, 1, 10, i, tzinfo=UTC),
                        source_event_time=datetime(2026, 10, 1, 10, i, tzinfo=UTC),
                    )
                    for i in (1, 2)
                ]
                transactions = [
                    CanonicalTransaction(
                        id=f"tx-{i}",
                        business_date="2026-10-01",
                        transaction_date=datetime(2026, 10, 1, 10, i, tzinfo=UTC),
                        event_timestamp=datetime(2026, 10, 1, 10, i, tzinfo=UTC),
                        processing_timestamp=datetime(2026, 10, 1, 10, i, tzinfo=UTC),
                        settlement_date="2026-10-02",
                        transaction_type="Order",
                        source_lineage="shopify-map-v1",
                        currency="USD",
                        signed_amount=Decimal("100.00"),
                        store_id="S1",
                        channel_id="online",
                        payment_reference=f"order-{i}",
                        source_record_id=f"source-{i}",
                        reconciliation_status="Unmatched",
                    )
                    for i in (1, 2)
                ]
                db.add_all([case, exception, *sources, *transactions])
                workflow = None
                obligation = None
                if pending_validation:
                    recommendation = Recommendation(
                        id="duplicate-recommendation",
                        case_id=case.id,
                        investigation_id="investigation",
                        disposition_type="Review Shopify duplicate",
                        action_class="Manual Review",
                        expected_workflow="Confirm the order pair with the customer",
                        financial_impact=Decimal("100.00"),
                        confidence="Medium",
                        status="Approved",
                    )
                    workflow = Workflow(
                        id="duplicate-workflow",
                        case_id=case.id,
                        recommendation_id=recommendation.id,
                        workflow_type=recommendation.disposition_type,
                        state="Executed",
                        definition_version="v1",
                        current_step="Awaiting validation",
                    )
                    obligation = ValidationObligation(
                        id="duplicate-validation",
                        case_id=case.id,
                        workflow_id=workflow.id,
                        expected_observation="Customer-confirmed Shopify orders are distinct",
                        due_window_hours=24,
                        verification_rule="The exact pair has a version-bound confirmation",
                    )
                    db.add_all([recommendation, workflow, obligation])
                if other_exception_open:
                    db.add(
                        CaseException(
                            id="other-open-exception",
                            case_id=case.id,
                            exception_type="BALANCING_VARIANCE",
                            exception_family="Totals",
                            source_system="Shopify",
                            detection_origin="Reconciliation",
                            detection_rule_id="BALANCING_VARIANCE",
                            exception_amount=Decimal("5.00"),
                            estimated_exposure=Decimal("5.00"),
                            severity="Medium",
                            confidence="High",
                            close_impact="None",
                            status="Open",
                        )
                    )
                db.add_all(
                    TransactionLine(
                        id=f"line-{i}",
                        transaction_id=f"tx-{i}",
                        line_no=1,
                        item_code="SKU-1",
                        quantity=Decimal("1"),
                        unit_price=Decimal("100.00"),
                        gross_amount=Decimal("100.00"),
                    )
                    for i in (1, 2)
                )
                db.add(ExceptionTransaction(exception_id=exception.id, transaction_id="tx-2"))
                await db.commit()

                result = await record_distinct_order_decision(
                    db,
                    case.id,
                    DistinctOrderDecision(
                        transaction_ids=["tx-1", "tx-2"],
                        confirmation_reference="customer-call-42",
                        rationale="Customer confirmed both orders were intentional purchases.",
                    ),
                    {"user": "auditor@example.test", "role": "auditor"},
                )
                await db.refresh(case)
                await db.refresh(exception)
                assert result["decision"] == "distinct"
                assert case.status == (
                    "Pending Validation"
                    if pending_validation and other_exception_open
                    else "In Review"
                    if other_exception_open
                    else "Closed"
                )
                assert exception.status == "Superseded"
                if pending_validation and not other_exception_open:
                    await db.refresh(workflow)
                    await db.refresh(obligation)
                    assert (workflow.state, workflow.current_step) == ("Completed", "Closed")
                    assert (obligation.status, obligation.verification_result) == (
                        "Complete",
                        "Verified",
                    )
                assert (
                    await db.get(CanonicalTransaction, "tx-1")
                ).reconciliation_status == "Unmatched"
                snapshots = (
                    (
                        await db.execute(
                            select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(snapshots) == 1
                assert snapshots[0].evidence_data["payload_hashes"] == ["hash-1", "hash-2"]
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "SHOPIFY_DUPLICATE_DISTINCT_CONFIRMED"
                        )
                    )
                ).scalar_one()
                assert event.object_id == result["pair_key"]
                validation_audit = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.case_id == case.id,
                            AuditEvent.event_type == "VALIDATION_VERIFIED",
                        )
                    )
                ).scalars().all()
                assert len(validation_audit) == (1 if pending_validation and not other_exception_open else 0)
        finally:
            await engine.dispose()

    asyncio.run(scenario(False))
    asyncio.run(scenario(True))
    asyncio.run(scenario(False, pending_validation=True))
    asyncio.run(scenario(True, pending_validation=True))
