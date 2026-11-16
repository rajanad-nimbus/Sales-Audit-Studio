"""Operator reference findings close only after effective-dated setup and fresh totals."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.cases.corrected_detail_review import (
    DetailReview,
    require_current_reference_totals,
    review_corrected_detail,
)
from fastapi import HTTPException
from models import (
    AuditEvent,
    AuditTotal,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    FoundationReference,
    Recommendation,
    StoreDay,
    TransactionLine,
    ValidationObligation,
    Workflow,
)
from models import Exception as AuditException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
ACTOR = {"user": "finance-reviewer", "role": "finance"}


def test_unknown_store_reference_close_gate_requires_effective_date_and_fresh_day_totals():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                timestamp = datetime(2026, 10, 2, tzinfo=UTC)
                case = Case(
                    id="case-store-reference",
                    case_number="CASE-STORE-REFERENCE",
                    case_type="Store not found",
                    business_date=DAY,
                    store_id="S1",
                )
                transaction = CanonicalTransaction(
                    id="tx-store-reference",
                    business_date=DAY,
                    transaction_date=timestamp,
                    event_timestamp=timestamp,
                    processing_timestamp=timestamp,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    currency="USD",
                    signed_amount=Decimal("10.00"),
                    store_id="S1",
                    channel_id="Store",
                    reconciliation_status="Exception",
                )
                db.add_all(
                    [
                        case,
                        transaction,
                        FoundationReference(
                            id="store-s1",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"effective_from": DAY},
                            updated_at=timestamp,
                        ),
                        StoreDay(
                            id="day-store-reference",
                            store_id="S1",
                            business_date=DAY,
                            status="Auditing",
                            audit_version=1,
                            totals_stale=False,
                        ),
                        AuditTotal(
                            id="total-store-reference",
                            store_day_id="day-store-reference",
                            audit_version=1,
                            total_name="Sales",
                            calculated_amount=Decimal("10.00"),
                            currency="USD",
                            created_at=datetime(2026, 10, 3, tzinfo=UTC),
                        ),
                    ]
                )
                await db.flush()
                result = await require_current_reference_totals(
                    db, case, [transaction], "STORE_NOT_FOUND"
                )
                assert result["store_codes_checked"] == ["S1"]
                assert result["store_day_audit_version"] == 1
                assert result["effective_references_checked"][0]["effective_on_transaction_date"] is True
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("effective_from", "totals_at", "expected_error"),
    [
        (None, "2026-10-04", "Record approved effective dates"),
        ("2026-10-02", "2026-10-04", "audit error remains"),
        ("2026-10-01", "2026-10-01", "totals predate the reference update"),
    ],
)
def test_register_case_stays_open_when_effectivity_or_store_day_freshness_fails(
    effective_from, totals_at, expected_error
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                timestamp = datetime(2026, 10, 2, tzinfo=UTC)
                db.add_all(
                    [
                        Case(
                            id="case-register",
                            case_number="CASE-REGISTER-1",
                            case_type="Register not found",
                            business_date=DAY,
                            store_id="S1",
                            status="Open",
                            investigation_status="In Progress",
                            amount_needs_review=False,
                        ),
                        CanonicalTransaction(
                            id="tx-register",
                            business_date=DAY,
                            transaction_date=timestamp,
                            event_timestamp=timestamp,
                            processing_timestamp=timestamp,
                            settlement_date=DAY,
                            transaction_type="Sale",
                            source_lineage="POS",
                            currency="USD",
                            signed_amount=Decimal("10.00"),
                            store_id="S1",
                            channel_id="Store",
                            register_id="R1",
                            cashier_id="C1",
                            transaction_number="42",
                            reconciliation_status="Exception",
                        ),
                        TransactionLine(
                            id="line-register",
                            transaction_id="tx-register",
                            line_no=1,
                            item_code="SKU-1",
                            quantity=1,
                            unit_price=10,
                            gross_amount=10,
                        ),
                        AuditException(
                            id="exception-register",
                            case_id="case-register",
                            exception_type="REGISTER_NOT_FOUND",
                            exception_family="Register Audit",
                            source_system="POS",
                            detection_origin="Reconciliation",
                            detection_rule_id="REGISTER_NOT_FOUND",
                            exception_amount=Decimal("10.00"),
                            estimated_exposure=Decimal("10.00"),
                            severity="High",
                            confidence="High",
                            close_impact="Yes",
                            status="Open",
                        ),
                        FoundationReference(
                            id="register-r1",
                            category="Register",
                            code="R1",
                            name="Register 1",
                            active=True,
                            attributes={"effective_from": effective_from},
                            updated_at=timestamp,
                        ),
                        FoundationReference(
                            id="cashier-c1",
                            category="Cashier",
                            code="C1",
                            name="Cashier 1",
                            active=True,
                            attributes={"effective_from": "2026-09-01"},
                            updated_at=timestamp,
                        ),
                        StoreDay(
                            id="day-register",
                            store_id="S1",
                            business_date=DAY,
                            status="Auditing",
                            audit_version=1,
                            totals_stale=False,
                        ),
                        AuditTotal(
                            id="total-register",
                            store_day_id="day-register",
                            audit_version=1,
                            total_name="Sales",
                            calculated_amount=Decimal("10.00"),
                            currency="USD",
                            created_at=datetime.fromisoformat(totals_at).replace(tzinfo=UTC),
                        ),
                        AuditEvent(
                            id="created-register-case",
                            event_type="CASE_CREATED",
                            actor="reconciliation-engine",
                            object_type="Case",
                            object_id="case-register",
                            case_id="case-register",
                            action_description="Unknown POS register",
                            after_state={"transaction_ids": ["tx-register"]},
                        ),
                    ]
                )
                await db.commit()
                with pytest.raises(HTTPException, match=expected_error):
                    await review_corrected_detail(
                        "case-register",
                        DetailReview(rationale="Verified the source register and setup dates"),
                        db,
                        ACTOR,
                    )
                case = await db.get(Case, "case-register")
                exception = await db.get(AuditException, "exception-register")
                assert case is not None and case.status == "Open"
                assert exception is not None and exception.status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_effective_register_can_close_after_fresh_store_day_recheck():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                timestamp = datetime(2026, 10, 2, tzinfo=UTC)
                db.add_all(
                    [
                        Case(
                            id="case-register-valid",
                            case_number="CASE-REGISTER-2",
                            case_type="Register not found",
                            business_date=DAY,
                            store_id="S1",
                            status="Pending Validation",
                            investigation_status="In Progress",
                            amount_needs_review=False,
                        ),
                        CanonicalTransaction(
                            id="tx-register-valid",
                            business_date=DAY,
                            transaction_date=timestamp,
                            event_timestamp=timestamp,
                            processing_timestamp=timestamp,
                            settlement_date=DAY,
                            transaction_type="Sale",
                            source_lineage="POS",
                            currency="USD",
                            signed_amount=Decimal("10.00"),
                            store_id="S1",
                            channel_id="Store",
                            register_id="R1",
                            cashier_id="C1",
                            transaction_number="42",
                            reconciliation_status="Exception",
                        ),
                        TransactionLine(
                            id="line-register-valid",
                            transaction_id="tx-register-valid",
                            line_no=1,
                            item_code="SKU-1",
                            quantity=1,
                            unit_price=10,
                            gross_amount=10,
                        ),
                        AuditException(
                            id="exception-register-valid",
                            case_id="case-register-valid",
                            exception_type="REGISTER_NOT_FOUND",
                            exception_family="Register Audit",
                            source_system="POS",
                            detection_origin="Reconciliation",
                            detection_rule_id="REGISTER_NOT_FOUND",
                            exception_amount=Decimal("10.00"),
                            estimated_exposure=Decimal("10.00"),
                            severity="High",
                            confidence="High",
                            close_impact="Yes",
                            status="Open",
                        ),
                        FoundationReference(
                            id="register-r1-valid",
                            category="Register",
                            code="R1",
                            name="Register 1",
                            active=True,
                            attributes={"effective_from": DAY},
                            updated_at=timestamp,
                        ),
                        FoundationReference(
                            id="cashier-c1-valid",
                            category="Cashier",
                            code="C1",
                            name="Cashier 1",
                            active=True,
                            attributes={"effective_from": "2026-09-01"},
                            updated_at=timestamp,
                        ),
                        StoreDay(
                            id="day-register-valid",
                            store_id="S1",
                            business_date=DAY,
                            status="Auditing",
                            audit_version=1,
                            totals_stale=False,
                        ),
                        AuditTotal(
                            id="total-register-valid",
                            store_day_id="day-register-valid",
                            audit_version=1,
                            total_name="Sales",
                            calculated_amount=Decimal("10.00"),
                            currency="USD",
                            created_at=datetime(2026, 10, 3, tzinfo=UTC),
                        ),
                        AuditEvent(
                            id="created-register-valid-case",
                            event_type="CASE_CREATED",
                            actor="reconciliation-engine",
                            object_type="Case",
                            object_id="case-register-valid",
                            case_id="case-register-valid",
                            action_description="Register reference was added and rechecked",
                            after_state={"transaction_ids": ["tx-register-valid"]},
                        ),
                        Recommendation(
                            id="recommendation-register-valid",
                            case_id="case-register-valid",
                            investigation_id="investigation-register-valid",
                            disposition_type="Correct reference",
                            action_class="Manual Review",
                            expected_workflow="Add an approved Register reference",
                            financial_impact=Decimal("0.00"),
                            confidence="High",
                            status="Approved",
                        ),
                        Workflow(
                            id="workflow-register-valid",
                            case_id="case-register-valid",
                            recommendation_id="recommendation-register-valid",
                            workflow_type="Register reference update",
                            state="Reported",
                            definition_version="v1",
                            current_step="Awaiting validation",
                        ),
                        ValidationObligation(
                            id="validation-register-valid",
                            case_id="case-register-valid",
                            workflow_id="workflow-register-valid",
                            expected_observation="The Register reference covers the sale date",
                            due_window_hours=24,
                            verification_rule="Fresh evidence confirms the corrected reference",
                            status="Pending",
                        ),
                    ]
                )
                await db.commit()
                result = await review_corrected_detail(
                    "case-register-valid",
                    DetailReview(rationale="Verified source register and current audited totals"),
                    db,
                    ACTOR,
                )
                assert result["status"] == "Closed"
                workflow = await db.get(Workflow, "workflow-register-valid")
                validation = await db.get(ValidationObligation, "validation-register-valid")
                snapshot = await db.scalar(
                    select(EvidenceSnapshot).where(
                        EvidenceSnapshot.case_id == "case-register-valid"
                    )
                )
                assert workflow is not None and workflow.state == "Completed"
                assert validation is not None and validation.status == "Complete"
                assert snapshot is not None
                [checked_reference] = snapshot.evidence_data["effective_references_checked"]
                assert checked_reference == {
                    "category": "Register",
                    "code": "R1",
                    "effective_from": DAY,
                    "effective_to": None,
                    "effective_on_transaction_date": True,
                    "updated_at": "2026-10-02T00:00:00",
                }
        finally:
            await engine.dispose()

    asyncio.run(run())
