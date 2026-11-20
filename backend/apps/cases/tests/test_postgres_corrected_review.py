"""Concurrent Finance review is serialized on PostgreSQL."""

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.cases.corrected_detail_review import DetailReview, review_corrected_detail
from apps.cases.routes_lifecycle import review_case_amounts
from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem
from apps.corrections.follow_up import create_follow_up
from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from apps.exports.eligibility import transaction_export_invalid
from apps.store_days.freshness import lock_configuration
from apps.transactions.models import TransactionLine, TransactionTender
from fastapi import HTTPException
from integrations.ontology.nimbus import audit
from models import (
    AuditEvent,
    AuditTotal,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    FoundationReference,
    StoreDay,
)
from models import Exception as AuditException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


def test_product_reference_update_waits_for_corrected_detail_recheck_lock():
    async def run():
        engine = create_async_engine(URL)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as review, sessions() as product_update:
                await lock_configuration(review)
                update_waiting = asyncio.create_task(
                    lock_configuration(product_update, exclusive=True)
                )
                await asyncio.sleep(0.1)
                assert not update_waiting.done()
                await review.commit()
                await asyncio.wait_for(update_waiting, timeout=5)
                await product_update.rollback()
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_only_one_concurrent_corrected_detail_review_closes_case():
    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            now = datetime(2026, 10, 1, tzinfo=UTC)

            async def retotal(db):
                day = await db.scalar(select(StoreDay).where(
                    StoreDay.store_id == "S1", StoreDay.business_date == "2026-10-01"
                ))
                if day is None:
                    day = StoreDay(
                        id="day", store_id="S1", business_date="2026-10-01",
                        status="Auditing", audit_version=0, totals_stale=False,
                    )
                    db.add(day)
                    await db.flush()
                day.audit_version += 1
                day.totals_stale = False
                db.add(AuditTotal(
                    id=str(uuid.uuid4()), store_day_id=day.id,
                    audit_version=day.audit_version, total_name="Sales",
                    calculated_amount=Decimal("10.00"), currency="USD",
                    created_at=datetime.now(UTC) + timedelta(seconds=1),
                ))
                await db.flush()

            async with sessions() as db:
                db.add(Case(id="case", case_number="C1", case_type="Unknown Item", business_date="2026-10-01", store_id="S1"))
                db.add(CanonicalTransaction(id="tx", business_date="2026-10-01", transaction_date=now,
                    event_timestamp=now, processing_timestamp=now, settlement_date="2026-10-01",
                    transaction_type="Sale", source_lineage="pos-map-v1", currency="USD",
                    signed_amount=Decimal("10"), store_id="S1", channel_id="store",
                    reconciliation_status="Exception", disposition="Awaiting"))
                await db.flush()
                db.add(TransactionLine(id="line", transaction_id="tx", line_no=1, item_code="SKU",
                    quantity=1, unit_price=10, gross_amount=10, tax_rate=0, tax_amount=0))
                db.add(TransactionTender(
                    id="tender", transaction_id="tx", tender_type="Cash", amount=Decimal("10.00")
                ))
                db.add(AuditException(id="error", case_id="case", exception_type="SKU_NOT_FOUND",
                    exception_family="Transaction Audit", source_system="POS", detection_origin="Reconciliation",
                    detection_rule_id="rule", exception_amount=10, estimated_exposure=10,
                    severity="High", confidence="High", close_impact="Yes"))
                db.add(AuditEvent(id="created", event_type="CASE_CREATED", actor="test", object_type="Case",
                    object_id="case", case_id="case", action_description="Created", after_state={"transaction_ids": ["tx"]}))
                db.add(AuditEvent(id="updated", event_type="CASE_UPDATED", actor="test", object_type="Case",
                    object_id="case", case_id="case", action_description="Additional transaction", after_state={"transaction_ids": ["tx"]}))
                await db.commit()

                # Business path: POS reports an unknown Product, then an authorized
                # user adds it. The exception must remain open until totals are
                # recalculated after that Product setup.
                with pytest.raises(HTTPException, match="active item catalog"):
                    await review_corrected_detail(
                        "case", DetailReview(rationale="Check missing Product"), db,
                        {"user": "reviewer", "role": "finance"},
                    )
                await db.rollback()
                db.add(FoundationReference(
                    id="item", category="Item", code="SKU", name="Item", active=True,
                    attributes={"effective_from": "2026-10-01"},
                ))
                await db.commit()
                with pytest.raises(HTTPException, match="Re-total the affected Store Day"):
                    await review_corrected_detail(
                        "case", DetailReview(rationale="Check new Product setup"), db,
                        {"user": "reviewer", "role": "finance"},
                    )
                await db.rollback()
                await retotal(db)
                await db.commit()

                proposal = await propose_adjustment(AdjustmentBody(
                    transaction_id="tx", adjustment_type="Item",
                    proposed_values={"line_no": 1, "item": "SKU"}, rationale="Confirm item from receipt",
                ), db, {"user": "preparer", "role": "finance"})
            async with sessions() as correction, sessions() as review:
                await correction.execute(select(CanonicalTransaction).where(
                    CanonicalTransaction.id == "tx").with_for_update())
                waiting = asyncio.create_task(review_corrected_detail(
                    "case", DetailReview(rationale="Reviewed corrected receipt"), review,
                    {"user": "reviewer", "role": "finance"}))
                await asyncio.sleep(0.1)
                assert not waiting.done()
                await approve_adjustment(proposal["id"], correction, {"user": "approver", "role": "finance"})
                with pytest.raises(HTTPException, match="amount review"):
                    await asyncio.wait_for(waiting, timeout=5)
                await review.rollback()
            async with sessions() as db:
                case = await db.get(Case, "case")
                assert case.status == "Open" and case.amount_needs_review
                case.amount_needs_review = False
                await retotal(db)
                await db.commit()
            async with sessions() as first, sessions() as second:
                results = await asyncio.gather(*[
                    review_corrected_detail("case", DetailReview(rationale="Reviewed corrected receipt"), session,
                        {"user": user, "role": "finance"})
                    for session, user in ((first, "one"), (second, "two"))
                ], return_exceptions=True)
                assert sum(isinstance(result, dict) for result in results) == 1
                assert sum(isinstance(result, HTTPException) and result.status_code == 409 for result in results) == 1
            async with sessions() as db:
                assert (await db.get(Case, "case")).status == "Closed"
                assert len((await db.execute(select(EvidenceSnapshot))).scalars().all()) == 1
                proposal = await propose_adjustment(AdjustmentBody(
                    transaction_id="tx", adjustment_type="Item", proposed_values={"line_no": 1, "item": "SKU"},
                    rationale="Confirm receipt after case review",
                ), db, {"user": "preparer", "role": "finance"})
                await approve_adjustment(proposal["id"], db, {"user": "approver", "role": "finance"})
                case = await db.get(Case, "case")
                await db.refresh(case)
                assert case.status == "Closed" and case.amount_needs_review
                stale = (await db.execute(select(AuditEvent).where(
                    AuditEvent.case_id == "case", AuditEvent.event_type == "CASE_EVIDENCE_STALE"
                ))).scalars().all()
                assert any(event.after_state["case_closed"] for event in stale)
                child = await create_follow_up(db, "case", {"user": "finance", "role": "finance"})
                query = select(transaction_export_invalid(db, "ERP", CanonicalTransaction)).where(CanonicalTransaction.id == "tx")
                assert await db.scalar(query) is True
                audit(db, "CASE_EVIDENCE_STALE", "case", "TransactionAdjustment", "propagated", "Further correction")
                audit(db, "CASE_EVIDENCE_STALE", child.id, "TransactionAdjustment", "propagated", "Further correction", after={"case_closed": False})
                child.status = "Closed"
                child.amount_needs_review = False
                await db.flush()
                assert await db.scalar(query) is False
                proposal = await propose_adjustment(AdjustmentBody(
                    transaction_id="tx", adjustment_type="Item", proposed_values={"line_no": 1, "item": "SKU"},
                    rationale="Confirm item after follow-up",
                ), db, {"user": "preparer", "role": "finance"})
                await approve_adjustment(proposal["id"], db, {"user": "approver", "role": "finance"})
                assert await db.scalar(query) is True
                second = await create_follow_up(db, "case", {"user": "finance", "role": "finance"})
                assert second.id != child.id
                errors = (await db.execute(select(AuditException).where(AuditException.case_id == second.id))).scalars().all()
                await review_case_amounts(second.id, CaseAmountReview(
                    rationale="Reviewed follow-up amounts", exceptions=[CaseAmountReviewItem(
                        exception_id=item.id, amount=0, exposure=0
                    ) for item in errors],
                ), db, {"user": "finance", "role": "finance"})
                await retotal(db)
                await review_corrected_detail(second.id, DetailReview(rationale="Reviewed second follow-up"), db,
                    {"user": "finance", "role": "finance"})
                assert await db.scalar(query) is False
                audit(db, "CASE_EVIDENCE_STALE", "case", "TransactionAdjustment", "new", "Further correction")
                await db.flush()
                assert await db.scalar(query) is True
        finally:
            if engine:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
