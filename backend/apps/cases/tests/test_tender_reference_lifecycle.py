"""A required POS tender reference must be corrected and independently rechecked."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.cases.corrected_detail_review import DetailReview, review_corrected_detail
from apps.cases.routes_lifecycle import review_case_amounts
from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem
from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from fastapi import HTTPException
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    FoundationReference,
    TransactionTender,
)
from models import Exception as AuditException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_required_tender_reference_uses_approved_correction_then_fresh_review():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case_id = "case-tender-ref"
                transaction_id = "tx-tender-ref"
                tender_id = "tender-line-1"
                now = datetime(2026, 10, 1, 18, tzinfo=UTC)
                case = Case(
                    id=case_id,
                    case_number="CASE-TENDER-REF-1",
                    case_type="Required Tender Reference",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Open",
                    investigation_status="In Progress",
                    amount_needs_review=False,
                )
                transaction = CanonicalTransaction(
                    id=transaction_id,
                    business_date="2026-10-01",
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="POS",
                    currency="USD",
                    signed_amount=Decimal("24.00"),
                    store_id="S1",
                    channel_id="store",
                    tender_type="Card",
                    reconciliation_status="Exception",
                )
                tender = TransactionTender(
                    id=tender_id,
                    transaction_id=transaction_id,
                    tender_type="Card",
                    amount=Decimal("24.00"),
                    reference=None,
                )
                exception = AuditException(
                    id="exception-tender-ref",
                    case_id=case_id,
                    exception_type="TENDER_REF_REQ",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="Reconciliation",
                    detection_rule_id="TENDER_REF_REQ",
                    exception_amount=Decimal("24.00"),
                    estimated_exposure=Decimal("24.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                db.add_all(
                    [
                        case,
                        transaction,
                        tender,
                        exception,
                        FoundationReference(
                            id="tender-card",
                            category="Tender",
                            code="Card",
                            name="Card",
                            active=True,
                            attributes={"requires_reference": True},
                        ),
                        AuditEvent(
                            id="case-created-tender-ref",
                            event_type="CASE_CREATED",
                            actor="reconciliation-engine",
                            object_type="Case",
                            object_id=case_id,
                            case_id=case_id,
                            action_description="Required tender reference missing",
                            after_state={"transaction_ids": [transaction_id]},
                        ),
                    ]
                )
                await db.commit()

                with pytest.raises(HTTPException, match="audit error remains"):
                    await review_corrected_detail(
                        case_id,
                        DetailReview(rationale="Checked the source receipt evidence"),
                        db,
                        {"user": "finance-reviewer", "role": "finance"},
                    )
                await db.rollback()
                assert (await db.get(Case, case_id)).status == "Open"

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction_id,
                        adjustment_type="Reference",
                        proposed_values={
                            "tender_id": tender_id,
                            "reference": "AUTH-20261001-7781",
                        },
                        rationale="Verified against the processor receipt",
                    ),
                    db,
                    {"user": "finance-preparer", "role": "finance"},
                )
                await approve_adjustment(
                    proposal["id"], db, {"user": "finance-approver", "role": "finance"}
                )
                tender = await db.get(TransactionTender, tender_id)
                case = await db.get(Case, case_id)
                assert tender is not None and tender.reference == "AUTH-20261001-7781"
                assert case is not None and case.status == "Open"
                assert case.amount_needs_review is True

                with pytest.raises(HTTPException, match="Finance amount review"):
                    await review_corrected_detail(
                        case_id,
                        DetailReview(rationale="Rechecked the approved tender reference"),
                        db,
                        {"user": "finance-reviewer", "role": "finance"},
                    )
                await db.rollback()
                await review_case_amounts(
                    case_id,
                    CaseAmountReview(
                        rationale="Confirmed exception amount after source correction",
                        exceptions=[
                            CaseAmountReviewItem(
                                exception_id="exception-tender-ref",
                                amount=Decimal("24.00"),
                                exposure=Decimal("24.00"),
                            )
                        ],
                    ),
                    db,
                    {"user": "finance-reviewer", "role": "finance"},
                )

                result = await review_corrected_detail(
                    case_id,
                    DetailReview(rationale="Rechecked the approved tender reference"),
                    db,
                    {"user": "finance-reviewer", "role": "finance"},
                )

                case = await db.get(Case, case_id)
                exception = await db.get(AuditException, "exception-tender-ref")
                snapshots = (
                    (
                        await db.execute(
                            select(EvidenceSnapshot).where(
                                EvidenceSnapshot.case_id == case_id,
                                EvidenceSnapshot.exception_id == exception.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                review_events = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.case_id == case_id,
                                AuditEvent.event_type == "CORRECTED_DETAIL_REVIEWED",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert result == {
                    "case_id": case_id,
                    "status": "Closed",
                    "transaction_count": 1,
                }
                assert case is not None and case.investigation_status == "Resolved"
                assert exception is not None and exception.status == "Resolved"
                assert len(snapshots) == 1
                assert snapshots[0].evidence_status == "Complete"
                assert snapshots[0].evidence_data["error_code"] == "TENDER_REF_REQ"
                assert snapshots[0].evidence_data["rationale"] == (
                    "Rechecked the approved tender reference"
                )
                assert len(review_events) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())
