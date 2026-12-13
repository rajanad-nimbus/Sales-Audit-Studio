"""A corrected POS audit error is re-audited through the governed correction path."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.cases.corrected_detail_review import (
    DetailReview,
    create_incremental_detail_cases,
    raise_new_detail_findings,
    refresh_follow_up_lineage_action,
    review_corrected_detail,
)
from apps.cases.routes_lifecycle import review_case_amounts
from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem
from apps.controls.foundation.routes import (
    FoundationImportApplyBody,
    FoundationImportBody,
    import_references,
    preview_reference_import,
)
from apps.corrections.follow_up import create_follow_up
from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from apps.exports.selection import build
from apps.ingest import reconciliation, service
from apps.ingest.audit_rules import recheck_correctable_detail
from apps.ingest.routes import refresh_audit_errors
from apps.store_days.closures import ReopenRequest, reopen_store_day
from apps.store_days.routes import retotal_store_day as production_retotal_store_day
from apps.system.models import SystemOption
from apps.system.options import EXPORT_UNIT_KEY
from apps.transactions.models import TransactionDiscount, TransactionLine, TransactionTender
from fastapi import HTTPException
from integrations.ontology.nimbus import audit
from models import (
    AuditTotal,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    ExportDestination,
    FoundationReference,
    ReconciliationPolicy,
    StoreDay,
)
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


async def close_store_day(db):
    day = await db.scalar(
        select(StoreDay).where(StoreDay.store_id == "S1", StoreDay.business_date == DAY)
    )
    if day is None:
        db.add(StoreDay(id=str(uuid.uuid4()), store_id="S1", business_date=DAY, status="Closed"))
    else:
        day.status = "Closed"
    await db.flush()


async def retotal_store_day(db):
    day = await db.scalar(
        select(StoreDay).where(StoreDay.store_id == "S1", StoreDay.business_date == DAY)
    )
    if day is None:
        day = StoreDay(id=str(uuid.uuid4()), store_id="S1", business_date=DAY)
        db.add(day)
        await db.flush()
    day.audit_version += 1
    day.totals_stale = False
    day.status = "Auditing"
    db.add(
        AuditTotal(
            id=str(uuid.uuid4()),
            store_day_id=day.id,
            audit_version=day.audit_version,
            total_name="Sales",
            calculated_amount=Decimal("12.00"),
            currency="USD",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    await db.flush()


async def add_transactions(db, *ids: str) -> None:
    """Stored transactions for findings that name transactions by id (rows carry their date)."""
    now = datetime(2026, 10, 1, tzinfo=UTC)
    db.add_all(
        CanonicalTransaction(
            id=row_id,
            business_date=DAY,
            transaction_date=now,
            event_timestamp=now,
            processing_timestamp=now,
            settlement_date=DAY,
            transaction_type="Sale",
            source_lineage="pos-map-v1",
            currency="USD",
            signed_amount=Decimal("10"),
            store_id="S1",
            channel_id="store",
            reconciliation_status="Open",
            disposition="Open",
        )
        for row_id in ids
    )
    await db.flush()


def test_incremental_findings_preserve_previous_case_amounts():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await add_transactions(db, "first", "second")
                await create_incremental_detail_cases(
                    db, [("TRAN_OUT_BAL", "S1", DAY, Decimal("10"), ["first"], "USD")]
                )
                await create_incremental_detail_cases(
                    db, [("TRAN_OUT_BAL", "S1", DAY, Decimal("20"), ["second"], "USD")]
                )
                cases = (await db.execute(select(Case))).scalars().all()
                assert sum(case.total_exception_amount for case in cases) == Decimal("30")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_item_detail_missing_recheck_requires_lines_to_arrive():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await service.ingest(
                    db,
                    "POS",
                    "header-only",
                    [
                        {
                            "source_record_id": "header-only-sale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "100.00",
                            "expected_line_count": 2,
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                assert await recheck_correctable_detail(
                    db, [transaction], "ITEM_DETAIL_MISSING"
                ) == {transaction.id}

                db.add(
                    TransactionLine(
                        id="recovered-line",
                        transaction_id=transaction.id,
                        line_no=1,
                        item_code="SHIRT",
                        quantity=Decimal("1"),
                        unit_price=Decimal("50.00"),
                        gross_amount=Decimal("50.00"),
                        tax_rate=Decimal("0"),
                        tax_amount=Decimal("0.00"),
                    )
                )
                await db.flush()
                assert await recheck_correctable_detail(
                    db, [transaction], "ITEM_DETAIL_MISSING"
                ) == {transaction.id}
                db.add(
                    TransactionLine(
                        id="recovered-line-2",
                        transaction_id=transaction.id,
                        line_no=2,
                        item_code="BELT",
                        quantity=Decimal("1"),
                        unit_price=Decimal("50.00"),
                        gross_amount=Decimal("50.00"),
                        tax_rate=Decimal("0"),
                        tax_amount=Decimal("0.00"),
                    )
                )
                await db.flush()
                assert (
                    await recheck_correctable_detail(db, [transaction], "ITEM_DETAIL_MISSING")
                    == set()
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_product_setup_revalidates_unchanged_pos_item_after_store_day_retotal():
    """The business can create a missing Product without rewriting the POS transaction."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="known-product",
                        category="Item",
                        code="SHIRT",
                        name="Known Product",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                await db.flush()
                await service.ingest(db, "POS", "new-product", [pos_sale("missing SKU")])
                initial = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert initial["exceptions"].get("SKU_NOT_FOUND") == 1
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                    )
                ).scalar_one()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                original_item_code = (
                    await db.execute(select(TransactionLine.item_code))
                ).scalar_one()
                assert original_item_code == "MISSING"

                with pytest.raises(HTTPException, match="remains"):
                    await review_corrected_detail(
                        exception.case_id,
                        DetailReview(rationale="Confirm missing Product case"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )

                db.add(
                    FoundationReference(
                        id="new-product",
                        category="Item",
                        code="MISSING",
                        name="Recovered Product",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                await db.flush()
                with pytest.raises(HTTPException, match="Re-total the affected Store Day"):
                    await review_corrected_detail(
                        exception.case_id,
                        DetailReview(rationale="Check Product setup before day re-total"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                await retotal_store_day(db)

                result = await review_corrected_detail(
                    exception.case_id,
                    DetailReview(rationale="Product created with approved sale-date validity"),
                    db,
                    {"user": "finance", "role": "finance"},
                )

                assert result["status"] == "Closed"
                assert (await db.get(CanonicalTransaction, transaction.id)).id == transaction.id
                assert (
                    await db.execute(select(TransactionLine.item_code))
                ).scalar_one() == "MISSING"
                await db.refresh(exception)
                assert exception.status == "Resolved"
                evidence = (await db.execute(select(EvidenceSnapshot))).scalar_one()
                assert evidence.evidence_data["product_codes_checked"] == ["MISSING"]
                assert evidence.evidence_data["store_day_audit_version"] == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_product_case_stays_open_until_every_linked_transaction_revalidates():
    """A shared Product case cannot close when setup fixes only one linked POS sale."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="known-product-for-catalog-validation",
                        category="Item",
                        code="SHIRT",
                        name="Known Product",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                await db.flush()
                first_sale = pos_sale("missing SKU")
                first_sale["source_record_id"] = "sale-missing-product-1"
                first_sale["payment_reference"] = "PAY-MISSING-1"
                second_sale = pos_sale("missing SKU")
                second_sale["source_record_id"] = "sale-missing-product-2"
                second_sale["event_time"] = f"{DAY}T11:00:00Z"
                second_sale["payment_reference"] = "PAY-MISSING-2"
                second_sale["lines"][0]["item_code"] = "MISSING-2"
                await service.ingest(db, "POS", "two-missing-products", [first_sale, second_sale])

                initial = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert initial["exceptions"].get("SKU_NOT_FOUND") == 2
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                    )
                ).scalars().first()
                assert exception is not None
                linked_cases = (
                    await db.execute(
                        select(DBException.case_id).where(
                            DBException.exception_type == "SKU_NOT_FOUND"
                        )
                    )
                ).scalars().all()
                assert set(linked_cases) == {exception.case_id}

                db.add(
                    FoundationReference(
                        id="new-product-1",
                        category="Item",
                        code="MISSING",
                        name="Recovered Product 1",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                await db.flush()
                await retotal_store_day(db)

                with pytest.raises(HTTPException, match="remains") as remaining:
                    await review_corrected_detail(
                        exception.case_id,
                        DetailReview(rationale="Only the first Product has been established"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                assert remaining.value.status_code == 409
                assert (await db.get(Case, exception.case_id)).status == "Open"
                await db.refresh(exception)
                assert exception.status == "Open"

                db.add(
                    FoundationReference(
                        id="new-product-2",
                        category="Item",
                        code="MISSING-2",
                        name="Recovered Product 2",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                await db.flush()
                await retotal_store_day(db)
                result = await review_corrected_detail(
                    exception.case_id,
                    DetailReview(rationale="Both Product records now cover the sale date"),
                    db,
                    {"user": "finance", "role": "finance"},
                )

                assert result["status"] == "Closed"
                await db.refresh(exception)
                assert exception.status == "Resolved"
                snapshots = (
                    await db.execute(
                        select(EvidenceSnapshot).where(
                            EvidenceSnapshot.evidence_type == "Corrected detail recheck"
                        )
                    )
                ).scalars().all()
                assert snapshots
                for snapshot in snapshots:
                    assert snapshot.evidence_data["transactions_checked"] == 2
                    assert snapshot.evidence_data["all_linked_transactions_passed"] is True
                    assert snapshot.evidence_data["product_codes_checked"] == [
                        "MISSING",
                        "MISSING-2",
                    ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_incremental_case_snapshot_handles_more_than_one_batch(monkeypatch):
    from apps.cases import corrected_detail_review

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:

                def finding(case_id, exception_id, amount):
                    return DBException(
                        id=exception_id,
                        case_id=case_id,
                        exception_type="TRAN_OUT_BAL",
                        exception_family="Audit",
                        source_system="POS",
                        detection_origin="Reconciliation",
                        detection_rule_id="RECON-TRAN_OUT_BAL",
                        exception_amount=amount,
                        estimated_exposure=amount,
                        severity="Medium",
                        confidence="High",
                        close_impact="Yes",
                    )

                for index in range(401):
                    case_id = f"case-{index:03d}"
                    db.add(
                        Case(
                            id=case_id,
                            case_number=case_id,
                            case_type="Balance",
                            status="Open",
                            store_id="S1",
                            business_date=DAY,
                            currency="USD",
                            total_exception_amount=10,
                            total_exposure=10,
                        )
                    )
                    db.add(finding(case_id, f"exception-{index:03d}", 10))
                await db.flush()

                async def add_later_case(_db, _findings):
                    _db.add(finding("case-400", "new-exception", 20))
                    return {"TRAN_OUT_BAL": 1}, 0

                monkeypatch.setattr(
                    corrected_detail_review, "create_reconciliation_cases", add_later_case
                )
                await create_incremental_detail_cases(
                    db, [("TRAN_OUT_BAL", "S1", DAY, Decimal("20"), ["receipt"], "USD")]
                )
                case = await db.get(Case, "case-400")
                assert case.total_exception_amount == Decimal("30")
                assert case.total_exposure == Decimal("30")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_override_does_not_cover_transactions_added_after_approval():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="item",
                        category="Item",
                        code="SHIRT",
                        name="Shirt",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                sale = pos_sale("later receipt")
                sale["lines"][0]["item_code"] = "MISSING"
                await service.ingest(db, "POS", "pos", [sale])
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                await add_transactions(db, "earlier")
                await create_incremental_detail_cases(
                    db, [("SKU_NOT_FOUND", "S1", DAY, Decimal("10"), ["earlier"], "USD")]
                )
                exception = (await db.execute(select(DBException))).scalar_one()
                exception.status = "Overridden"
                exception.override_approved_at = datetime.now(UTC)
                await db.flush()
                audit(
                    db,
                    "CASE_UPDATED",
                    exception.case_id,
                    "Case",
                    exception.case_id,
                    "A later receipt was linked",
                    actor="reconciliation-engine",
                    after={"transaction_ids": [transaction.id]},
                )
                await db.flush()
                findings, _ = await raise_new_detail_findings(db, [transaction])
                assert findings["SKU_NOT_FOUND"] == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_refresh_does_not_raise_detail_errors_for_excluded_duplicate():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="item", category="Item", code="SHIRT", name="Shirt", active=True
                    )
                )
                await service.ingest(db, "POS", "pos", [pos_sale("missing SKU")])
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                transaction.reconciliation_status = "Exception"
                transaction.disposition = "Duplicate"
                await db.flush()
                await close_store_day(db)
                result = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "finance", "role": "finance"},
                )
                assert result["exception_details_examined"] == 0
                assert (
                    not (
                        await db.execute(
                            select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert transaction.disposition == "Duplicate"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_refresh_audit_applies_new_cross_store_return_policy_to_existing_unlinked_returns():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ReconciliationPolicy(
                        id="cross-store-policy",
                        name="cross-store-policy",
                        active=True,
                        allow_cross_store_returns=False,
                    )
                )
                sale_record = {
                    "source_record_id": "POS-SALE-100",
                    "record_type": "Sale",
                    "event_time": f"{DAY}T10:00:00Z",
                    "store_id": "S1",
                    "amount": "10.00",
                    "payment_reference": "SALE-100",
                    "tenders": [{"tender_type": "Cash", "amount": "10.00"}],
                }
                return_record = {
                    "source_record_id": "POS-RETURN-100",
                    "record_type": "Return",
                    "event_time": f"{DAY}T11:00:00Z",
                    "store_id": "S2",
                    "amount": "5.00",
                    "original_reference": "SALE-100",
                    "lines": [{"item_code": "ITEM-1", "quantity": "1", "unit_price": "5.00"}],
                    "tenders": [{"tender_type": "Cash", "amount": "5.00"}],
                }
                assert (await service.ingest(db, "POS", "sale", [sale_record]))["quarantined"] == 0
                assert (await service.ingest(db, "POS", "return", [return_record]))[
                    "quarantined"
                ] == 0
                returned = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.transaction_type == "Return"
                        )
                    )
                ).scalar_one()
                assert returned.original_transaction_id is None
                policy = await db.get(ReconciliationPolicy, "cross-store-policy")
                policy.allow_cross_store_returns = True
                db.add(
                    StoreDay(
                        id="cross-return-day",
                        store_id="S2",
                        business_date=DAY,
                        status="Closed",
                    )
                )
                await db.flush()

                result = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S2",
                    db=db,
                    user={"user": "finance", "role": "finance"},
                )
                await db.refresh(returned)
                assert returned.original_transaction_id is not None
                assert result["returns_linked"] == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_line_tax_correction_recalculates_receipt_balance():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="item", category="Item", code="SHIRT", name="Shirt", active=True
                    )
                )
                sale = pos_sale("tax mismatch")
                sale["lines"][0]["tax_amount"] = "10.00"
                sale["lines"][0]["item_code"] = "MISSING"
                await service.ingest(db, "POS", "pos", [sale])
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                assert transaction.detail_status == "Unbalanced"
                initial = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert "TRAN_OUT_BAL" in initial["exceptions"]
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="TaxLine",
                        proposed_values={
                            "line_no": 1,
                            "tax_code": "VAT",
                            "rate": "0.05",
                            "tax_amount": "5.00",
                        },
                        rationale="Correct receipt tax",
                    ),
                    db,
                    {"user": "preparer", "role": "finance"},
                )
                await approve_adjustment(
                    proposal["id"], db, {"user": "reviewer", "role": "finance"}
                )
                await db.refresh(transaction)
                assert transaction.detail_status == "Balanced"
                hidden = (
                    (
                        await db.execute(
                            select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(hidden) == 1
                assert (await db.get(Case, hidden[0].case_id)).status == "Open"
                await close_store_day(db)
                refreshed = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "reviewer", "role": "finance"},
                )
                assert refreshed["transactions_examined"] == 1
                assert refreshed["transactions_not_reaudited_by_status"] == {}
                assert refreshed["exceptions"] == {"SKU_NOT_FOUND": 1}
                assert refreshed["exception_details_examined"] == 1
                assert refreshed["new_exception_detail_findings"] == {}
                repeated = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "reviewer", "role": "finance"},
                )
                assert repeated["transactions_examined"] == 1
                assert repeated["exceptions"] == {"SKU_NOT_FOUND": 1}
                assert repeated["exception_details_examined"] == 1
                assert repeated["new_exception_detail_findings"] == {}
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "TRAN_OUT_BAL")
                    )
                ).scalar_one()
                await review_case_amounts(
                    exception.case_id,
                    CaseAmountReview(
                        rationale="Reviewed corrected receipt",
                        exceptions=[
                            CaseAmountReviewItem(exception_id=exception.id, amount=0, exposure=0)
                        ],
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                result = await review_corrected_detail(
                    exception.case_id,
                    DetailReview(rationale="Reviewed corrected receipt"),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                assert result["status"] == "Closed"
                hidden = (
                    (
                        await db.execute(
                            select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(hidden) == 1
                assert (await db.get(Case, hidden[0].case_id)).status == "Open"
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.flush()
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert transaction.id not in {item[0] for item in items}
                hidden[0].status = "Overridden"
                hidden[0].override_approved_at = datetime.now(UTC) + timedelta(seconds=30)
                overridden_case = await db.get(Case, hidden[0].case_id)
                overridden_case.status = "Closed"
                overridden_case.amount_needs_review = False
                transaction.reconciliation_status = "Matched"
                await db.flush()
                assert transaction.reconciliation_status == "Matched"
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert transaction.id in {item[0] for item in items}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_grouped_case_stays_open_until_every_linked_item_is_corrected():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="item",
                        category="Item",
                        code="SHIRT",
                        name="Shirt",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                for index in (1, 2):
                    sale = pos_sale("missing SKU")
                    sale.update(
                        source_record_id=f"sale-{index}", payment_reference=f"payment-{index}"
                    )
                    await service.ingest(db, "POS", f"batch-{index}", [sale])
                    await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                cases = (await db.execute(select(Case))).scalars().all()
                assert len(cases) == 1
                case = cases[0]
                transactions = (
                    (
                        await db.execute(
                            select(CanonicalTransaction).order_by(CanonicalTransaction.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                exceptions = (
                    (await db.execute(select(DBException).where(DBException.case_id == case.id)))
                    .scalars()
                    .all()
                )
                assert len(transactions) == len(exceptions) == 2
                finance = {"user": "finance", "role": "finance"}

                async def correct(transaction):
                    proposal = await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="Item",
                            proposed_values={"line_no": 1, "item": "SHIRT"},
                            rationale="Correct receipt item",
                        ),
                        db,
                        {"user": "preparer", "role": "finance"},
                    )
                    await approve_adjustment(
                        proposal["id"], db, {"user": "reviewer", "role": "finance"}
                    )

                await correct(transactions[0])
                await review_case_amounts(
                    case.id,
                    CaseAmountReview(
                        rationale="Reviewed case amounts",
                        exceptions=[
                            CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                            for item in exceptions
                        ],
                    ),
                    db,
                    finance,
                )
                with pytest.raises(HTTPException, match="remains"):
                    await review_corrected_detail(
                        case.id, DetailReview(rationale="Reviewed both receipts"), db, finance
                    )
                assert case.status == "Open"
                await correct(transactions[1])
                if case.amount_needs_review:
                    await review_case_amounts(
                        case.id,
                        CaseAmountReview(
                            rationale="Reviewed updated amounts",
                            exceptions=[
                                CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                                for item in exceptions
                            ],
                        ),
                        db,
                        finance,
                    )
                await retotal_store_day(db)
                result = await review_corrected_detail(
                    case.id, DetailReview(rationale="Reviewed both receipts"), db, finance
                )
                assert result == {"case_id": case.id, "status": "Closed", "transaction_count": 2}
                await correct(transactions[0])
                child = await create_follow_up(db, case.id, finance)
                third = pos_sale("missing SKU")
                third.update(source_record_id="sale-3", payment_reference="payment-3")
                await service.ingest(db, "POS", "batch-3", [third])
                third_tx = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.payment_reference == "payment-3"
                        )
                    )
                ).scalar_one()
                audit(
                    db,
                    "CASE_UPDATED",
                    case.id,
                    "Case",
                    case.id,
                    "Additional affected transaction",
                    after={"transaction_ids": [third_tx.id]},
                )
                await db.commit()
                with pytest.raises(HTTPException, match="parent lineage changed"):
                    await review_corrected_detail(
                        child.id, DetailReview(rationale="Review all receipts"), db, finance
                    )
                refreshed = await refresh_follow_up_lineage_action(child.id, db, finance)
                assert refreshed == {"case_id": child.id, "amount_needs_review": True}
                child_exceptions = (
                    (await db.execute(select(DBException).where(DBException.case_id == child.id)))
                    .scalars()
                    .all()
                )
                await review_case_amounts(
                    child.id,
                    CaseAmountReview(
                        rationale="Reviewed refreshed amounts",
                        exceptions=[
                            CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                            for item in child_exceptions
                        ],
                    ),
                    db,
                    finance,
                )
                with pytest.raises(HTTPException, match="remains"):
                    await review_corrected_detail(
                        child.id, DetailReview(rationale="Review all receipts"), db, finance
                    )
                await correct(third_tx)
                await review_case_amounts(
                    child.id,
                    CaseAmountReview(
                        rationale="Reviewed corrected amounts",
                        exceptions=[
                            CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                            for item in child_exceptions
                        ],
                    ),
                    db,
                    finance,
                )
                await retotal_store_day(db)
                result = await review_corrected_detail(
                    child.id, DetailReview(rationale="Review all receipts"), db, finance
                )
                assert result["status"] == "Closed" and result["transaction_count"] == 3
        finally:
            await engine.dispose()

    asyncio.run(run())


def pos_sale(scenario: str) -> dict:
    if scenario == "missing SKU":
        line = {
            "item_code": "MISSING",
            "quantity": "1",
            "unit_price": "100.00",
            "gross_amount": "100.00",
            "tax_rate": "0",
            "tax_amount": "0.00",
        }
        amount = "100.00"
        discounts = []
    elif scenario == "tax mismatch":
        line = {
            "item_code": "SHIRT",
            "quantity": "1",
            "unit_price": "100.00",
            "gross_amount": "100.00",
            "tax_code": "VAT",
            "tax_rate": "0.10",
            "tax_amount": "5.00",
        }
        amount = "105.00"
        discounts = []
    else:
        line = {
            "item_code": "SHIRT",
            "quantity": "1",
            "unit_price": "100.00",
            "gross_amount": "100.00",
            "tax_rate": "0",
            "tax_amount": "0.00",
        }
        amount = "95.00" if scenario == "manual discount reason" else "100.00"
        discounts = (
            [{"kind": "Manual", "amount": "5.00", "description": "", "line_no": 1}]
            if scenario == "manual discount reason"
            else []
        )
    tender = {"tender_type": "Cash", "amount": amount}
    if scenario == "unknown tender":
        tender["tender_type"] = "Voucher"
    if scenario == "tender over limit":
        tender["reference"] = "ref"
    return {
        "source_record_id": f"sale-{scenario}",
        "event_time": f"{DAY}T10:00:00Z",
        "record_type": "Sale",
        "amount": amount,
        "store_id": "S1",
        "register_id": "R1",
        "payment_reference": f"PAY-{scenario}",
        "lines": [line],
        "discounts": discounts,
        "tenders": [tender],
    }


@pytest.mark.parametrize(
    ("amount", "raises_limit_finding"),
    [("49.99", False), ("50.00", False), ("50.01", True)],
)
def test_tender_over_limit_uses_strict_greater_than_at_the_configured_cap(
    amount, raises_limit_finding
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="cash-limit",
                        category="Tender",
                        code="Cash",
                        name="Cash",
                        active=True,
                        attributes={"max_amount": "50.00"},
                    )
                )
                await db.flush()
                record = pos_sale("tender limit boundary")
                record["amount"] = amount
                record["lines"][0]["unit_price"] = amount
                record["lines"][0]["gross_amount"] = amount
                record["tenders"][0]["amount"] = amount

                ingested = await service.ingest(db, "POS", "pos", [record])
                assert ingested["quarantined"] == 0
                result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})

                assert ("TENDER_OVER_LIMIT" in result["exceptions"]) is raises_limit_finding
                findings = (
                    (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "TENDER_OVER_LIMIT"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(findings) == int(raises_limit_finding)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_tender_limit_is_checked_per_line_for_split_tender_transactions():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="cash-limit",
                            category="Tender",
                            code="Cash",
                            name="Cash",
                            active=True,
                            attributes={"max_amount": "50.00"},
                        ),
                        FoundationReference(
                            id="gift-card",
                            category="Tender",
                            code="GiftCard",
                            name="Gift Card",
                            active=True,
                            attributes={},
                        ),
                    ]
                )
                await db.flush()
                record = pos_sale("split tender below limit")
                record["amount"] = "60.00"
                record["lines"][0]["unit_price"] = "60.00"
                record["lines"][0]["gross_amount"] = "60.00"
                record["tenders"] = [
                    {"tender_type": "Cash", "amount": "30.00"},
                    {"tender_type": "GiftCard", "amount": "30.00"},
                ]

                ingested = await service.ingest(db, "POS", "pos", [record])
                assert ingested["quarantined"] == 0
                result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})

                assert "TENDER_OVER_LIMIT" not in result["exceptions"]
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("scenario", "error_code", "adjustment_type"),
    [
        ("missing SKU", "SKU_NOT_FOUND", "Item"),
        ("tax mismatch", "TAX_MISMATCH", "TaxLine"),
        ("manual discount reason", "DISC_REASON_REQ", "Discount"),
        ("missing tender", "TENDER_MISSING", "TenderAddition"),
        ("unknown tender", "TENDER_NOT_FOUND", "Tender"),
        ("tender reference", "TENDER_REF_REQ", "Reference"),
        ("tender over limit", "TENDER_OVER_LIMIT", "Tender"),
    ],
)
def test_finance_correction_and_reaudit_clear_findings_but_keep_cases_for_review(
    scenario, error_code, adjustment_type
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id=str(uuid.uuid4()),
                        category="Item",
                        code="SHIRT",
                        name="Shirt",
                        active=True,
                        attributes={"effective_from": DAY},
                    )
                )
                if error_code.startswith("TENDER_"):
                    db.add_all(
                        [
                            FoundationReference(
                                id="cash",
                                category="Tender",
                                code="Cash",
                                name="Cash",
                                active=True,
                                attributes={
                                    "requires_reference": True,
                                    "max_amount": "50"
                                    if error_code == "TENDER_OVER_LIMIT"
                                    else "500",
                                },
                            ),
                            FoundationReference(
                                id="gift",
                                category="Tender",
                                code="GiftCard",
                                name="Gift Card",
                                active=True,
                                attributes={},
                            ),
                        ]
                    )
                await db.flush()
                record = pos_sale(scenario)
                if error_code == "TENDER_MISSING":
                    record["tenders"] = []
                result = await service.ingest(db, "POS", "pos", [record])
                assert result["quarantined"] == 0
                initial = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert error_code in initial["exceptions"]
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == error_code)
                    )
                ).scalar_one()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                assert await recheck_correctable_detail(db, [transaction], error_code) == {
                    transaction.id
                }
                with pytest.raises(HTTPException, match="remains"):
                    await review_corrected_detail(
                        exception.case_id,
                        DetailReview(rationale="Review original receipt"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                values = {
                    "Item": {"line_no": 1, "item": "SHIRT"},
                    "TaxLine": {
                        "line_no": 1,
                        "tax_code": "VAT",
                        "rate": "0.05",
                        "tax_amount": "5.00",
                    },
                }
                if adjustment_type == "Discount":
                    discount = (await db.execute(select(TransactionDiscount))).scalar_one()
                    values["Discount"] = {
                        "operation": "update",
                        "discount_id": discount.id,
                        "kind": "Manual",
                        "code": None,
                        "description": "Damaged packaging",
                        "line_no": 1,
                        "amount": "5.00",
                    }
                if adjustment_type in {"Tender", "Reference"}:
                    tender = (await db.execute(select(TransactionTender))).scalar_one()
                    values[adjustment_type] = (
                        {"tender_id": tender.id, "tender_type": "GiftCard"}
                        if adjustment_type == "Tender"
                        else {"tender_id": tender.id, "reference": "verified-reference"}
                    )
                if adjustment_type == "TenderAddition":
                    values[adjustment_type] = {
                        "tender_type": "Cash",
                        "amount": str(transaction.signed_amount),
                        "reference": "verified-cash-reference",
                    }
                correction = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type=adjustment_type,
                        proposed_values=values[adjustment_type],
                        rationale=f"Correct the source details for {error_code}.",
                    ),
                    db,
                    {"user": "preparer", "role": "finance"},
                )
                approved = await approve_adjustment(
                    correction["id"], db, {"user": "independent-reviewer", "role": "finance"}
                )
                assert approved["status"] == "Approved"
                assert await recheck_correctable_detail(db, [transaction], error_code) == set()
                if error_code.startswith("TENDER_"):
                    catalog = (
                        (
                            await db.execute(
                                select(FoundationReference).where(
                                    FoundationReference.category == "Tender"
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for item in catalog:
                        item.active = False
                    await db.flush()
                    with pytest.raises(ValueError, match="active tender catalog"):
                        await recheck_correctable_detail(db, [transaction], error_code)
                    for item in catalog:
                        item.active = True
                    await db.flush()
                    from types import SimpleNamespace

                    if error_code == "TENDER_MISSING":
                        assert await recheck_correctable_detail(
                            db,
                            [
                                SimpleNamespace(
                                    id="no-tender",
                                    transaction_type="Sale",
                                    signed_amount=Decimal("10"),
                                )
                            ],
                            error_code,
                        ) == {"no-tender"}
                    else:
                        with pytest.raises(ValueError, match="Tender detail"):
                            await recheck_correctable_detail(
                                db, [SimpleNamespace(id="no-tender")], error_code
                            )
                if error_code == "SKU_NOT_FOUND":
                    catalog = (await db.execute(select(FoundationReference))).scalar_one()
                    catalog.active = False
                    await db.flush()
                    with pytest.raises(ValueError, match="active item catalog"):
                        await recheck_correctable_detail(db, [transaction], error_code)
                    catalog.active = True
                if error_code == "TAX_MISMATCH":
                    line = (await db.execute(select(TransactionLine))).scalar_one()
                    rate = line.tax_rate
                    line.tax_rate = 0
                    await db.flush()
                    with pytest.raises(ValueError, match="Tax rates"):
                        await recheck_correctable_detail(db, [transaction], error_code)
                    line.tax_rate = rate
                await db.flush()
                with pytest.raises(ValueError, match="Unsupported"):
                    await recheck_correctable_detail(db, [transaction], "OTHER")
                with pytest.raises(ValueError, match="required"):
                    await recheck_correctable_detail(db, [], error_code)

                await close_store_day(db)
                refreshed = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "independent-reviewer", "role": "finance"},
                )

                assert error_code not in refreshed["exceptions"]
                await db.refresh(exception)
                assert exception.status == "Open"
                case = await db.get(Case, exception.case_id)
                assert case.status == "Open"
                assert case.amount_needs_review
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.flush()
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert transaction.id not in {item[0] for item in items}
                with pytest.raises(HTTPException, match="amount review"):
                    await review_corrected_detail(
                        case.id,
                        DetailReview(rationale="Reviewed corrected receipt"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                await review_case_amounts(
                    case.id,
                    CaseAmountReview(
                        rationale="Reviewed corrected receipt",
                        exceptions=[
                            CaseAmountReviewItem(exception_id=exception.id, amount=0, exposure=0)
                        ],
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                if error_code == "SKU_NOT_FOUND":
                    await retotal_store_day(db)
                result = await review_corrected_detail(
                    case.id,
                    DetailReview(rationale="Reviewed corrected receipt"),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                assert result["status"] == "Closed"
                await db.refresh(exception)
                assert exception.status == "Resolved"
                _, items, _, _ = await build(db, destination, "audited_transactions")
                if error_code == "TENDER_MISSING":
                    # Fixing missing tender data does not resolve the independent
                    # source-matching exception; export remains held until that case closes.
                    assert transaction.id not in {item[0] for item in items}
                    assert any(
                        row.exception_type == "UNMATCHED_SALE" and row.status == "Open"
                        for row in (await db.execute(select(DBException))).scalars()
                    )
                else:
                    assert transaction.id in {item[0] for item in items}
                if adjustment_type == "Item":
                    db.add(
                        FoundationReference(
                            id="late-product",
                            category="Item",
                            code="MISSING",
                            name="Late product",
                            active=True,
                        )
                    )
                    await db.flush()
                    later = await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="Item",
                            proposed_values={"line_no": 1, "item": "MISSING"},
                            rationale="Correct item after case closure",
                        ),
                        db,
                        {"user": "preparer", "role": "finance"},
                    )
                    await approve_adjustment(
                        later["id"], db, {"user": "independent-reviewer", "role": "finance"}
                    )
                    await db.refresh(case)
                    assert case.status == "Closed" and case.amount_needs_review
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert transaction.id not in {item[0] for item in items}
                    child = await create_follow_up(
                        db, case.id, {"user": "finance", "role": "finance"}
                    )
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert transaction.id not in {item[0] for item in items}
                    repair = await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="Item",
                            proposed_values={"line_no": 1, "item": "SHIRT"},
                            rationale="Correct follow-up receipt item",
                        ),
                        db,
                        {"user": "preparer", "role": "finance"},
                    )
                    await approve_adjustment(
                        repair["id"], db, {"user": "independent-reviewer", "role": "finance"}
                    )
                    child_errors = (
                        (
                            await db.execute(
                                select(DBException).where(DBException.case_id == child.id)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    await review_case_amounts(
                        child.id,
                        CaseAmountReview(
                            rationale="Reviewed follow-up amounts",
                            exceptions=[
                                CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                                for item in child_errors
                            ],
                        ),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                    await retotal_store_day(db)
                    reviewed = await review_corrected_detail(
                        child.id,
                        DetailReview(rationale="Reviewed corrected follow-up"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                    assert reviewed["status"] == "Closed"
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert transaction.id in {item[0] for item in items}
                    later_again = await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="Item",
                            proposed_values={"line_no": 1, "item": "SHIRT"},
                            rationale="Verify item after follow-up closure",
                        ),
                        db,
                        {"user": "preparer", "role": "finance"},
                    )
                    await approve_adjustment(
                        later_again["id"], db, {"user": "independent-reviewer", "role": "finance"}
                    )
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert transaction.id not in {item[0] for item in items}
                    second = await create_follow_up(
                        db, case.id, {"user": "finance", "role": "finance"}
                    )
                    assert second.id != child.id
                    second_errors = (
                        (
                            await db.execute(
                                select(DBException).where(DBException.case_id == second.id)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    await review_case_amounts(
                        second.id,
                        CaseAmountReview(
                            rationale="Reviewed second follow-up",
                            exceptions=[
                                CaseAmountReviewItem(exception_id=item.id, amount=0, exposure=0)
                                for item in second_errors
                            ],
                        ),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                    await retotal_store_day(db)
                    await review_corrected_detail(
                        second.id,
                        DetailReview(rationale="Reviewed second follow-up"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert transaction.id in {item[0] for item in items}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_pos_line_without_product_code_is_ingested_and_flagged_for_review():
    """A POS status that omits the product field must not discard the sale."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                sale = pos_sale("missing SKU")
                sale["lines"][0].pop("item_code")
                ingested = await service.ingest(db, "POS", "pos", [sale])
                assert ingested["quarantined"] == 0
                result = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert "SKU_NOT_FOUND" in result["exceptions"]
                line = (await db.execute(select(TransactionLine))).scalar_one()
                assert line.item_code == ""
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                    )
                ).scalar_one()
                assert exception.status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_product_created_after_missing_item_detection_requires_new_totals_before_case_closes():
    """ERP Product sync, fresh totals, audit recheck, then Finance case closure."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="known-product",
                        category="Item",
                        code="SHIRT",
                        name="Shirt",
                        active=True,
                    )
                )
                await db.flush()
                ingested = await service.ingest(db, "POS", "pos", [pos_sale("missing SKU")])
                assert ingested["quarantined"] == 0
                initial = await reconciliation.reconcile(db, DAY, store_ids={"S1"})
                assert "SKU_NOT_FOUND" in initial["exceptions"]
                exception = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "SKU_NOT_FOUND")
                    )
                ).scalar_one()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                case = await db.get(Case, exception.case_id)

                # Before the product is created, the saved POS line still fails validation.
                assert await recheck_correctable_detail(db, [transaction], "SKU_NOT_FOUND") == {
                    transaction.id
                }

                async def sync_product(effective_from: str, process_name: str) -> dict:
                    """Use the same reviewed ERP batch endpoints as the IT/Finance UI."""
                    user = {"user": "product-data-steward", "role": "finance"}
                    file_name = f"{process_name}.csv"
                    csv_text = (
                        "category,code,name,active,attr_effective_from\r\n"
                        f"Product,MISSING,New product,true,{effective_from}\r\n"
                    )
                    body = FoundationImportBody(
                        csv_text=csv_text,
                        categories=["Product"],
                        file_name=file_name,
                        process_name=process_name,
                    )
                    preview = await preview_reference_import(body, db, user)
                    assert preview["valid"] is True, preview
                    return await import_references(
                        FoundationImportApplyBody(
                            **body.model_dump(),
                            preview_token=preview["preview_token"],
                            run_id=preview["run_id"],
                        ),
                        db,
                        user,
                    )

                # The ERP sync creates the Product after the original finding.
                created = await sync_product("2026-10-02", "Product setup sync")
                assert {key: created[key] for key in ("created", "updated", "unchanged")} == {
                    "created": 1,
                    "updated": 0,
                    "unchanged": 0,
                }
                product = await db.scalar(
                    select(FoundationReference).where(
                        FoundationReference.category == "Product",
                        FoundationReference.code == "MISSING",
                    )
                )
                assert product is not None
                assert product.attributes == {
                    "effective_from": "2026-10-02",
                    "source": "ERP",
                }
                assert await recheck_correctable_detail(db, [transaction], "SKU_NOT_FOUND") == {
                    transaction.id
                }
                await close_store_day(db)
                invalid_product_refresh = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "finance.reviewer", "role": "finance"},
                )
                assert invalid_product_refresh["exceptions"].get("SKU_NOT_FOUND") == 1
                await db.refresh(transaction)
                assert transaction.reconciliation_status == "Exception"
                changed = await sync_product(DAY, "Product effective date correction")
                assert {key: changed[key] for key in ("created", "updated", "unchanged")} == {
                    "created": 0,
                    "updated": 1,
                    "unchanged": 0,
                }
                await db.refresh(product)
                assert product.attributes["effective_from"] == DAY
                assert await recheck_correctable_detail(db, [transaction], "SKU_NOT_FOUND") == set()

                day = await db.scalar(
                    select(StoreDay).where(StoreDay.store_id == "S1", StoreDay.business_date == DAY)
                )
                if day is None:
                    day = StoreDay(
                        id="product-day",
                        store_id="S1",
                        business_date=DAY,
                        status="Auditing",
                        audit_version=1,
                        totals_stale=False,
                    )
                    db.add(day)
                else:
                    day.audit_version = 1
                    day.totals_stale = False
                db.add(
                    AuditTotal(
                        id="before-product-update",
                        store_day_id=day.id,
                        audit_version=1,
                        total_name="Sales",
                        calculated_amount=Decimal("0"),
                        currency="USD",
                        created_at=datetime(2026, 10, 1, tzinfo=UTC),
                    )
                )
                await db.flush()
                with pytest.raises(HTTPException, match="predate the Product update"):
                    await review_corrected_detail(
                        case.id,
                        DetailReview(rationale="Product exists; verify the new totals first."),
                        db,
                        {"user": "finance.reviewer", "role": "finance"},
                    )
                assert case.status == "Open"

                await close_store_day(db)
                refreshed = await refresh_audit_errors(
                    business_date=DAY,
                    store_id="S1",
                    db=db,
                    user={"user": "finance.reviewer", "role": "finance"},
                )
                assert "SKU_NOT_FOUND" not in refreshed["exceptions"]
                await db.refresh(transaction)
                assert transaction.reconciliation_status == "Matched"
                await db.refresh(exception)
                assert exception.status == "Open"  # Detection is not silently dismissed.
                assert case.status == "Open" and not case.amount_needs_review

                # Reopen and use the production totals calculation after the Product update.
                finance = {"user": "finance.reviewer", "role": "finance"}
                await reopen_store_day(
                    "S1",
                    DAY,
                    ReopenRequest(rationale="Recheck the Product added by ERP sync."),
                    db,
                    finance,
                )
                await production_retotal_store_day(
                    "S1",
                    DAY,
                    db,
                    finance,
                    reason="Recalculate after the approved Product batch sync.",
                )
                current_day = await db.scalar(
                    select(StoreDay).where(
                        StoreDay.store_id == "S1", StoreDay.business_date == DAY
                    )
                )
                current_totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.store_day_id == current_day.id,
                                AuditTotal.audit_version == current_day.audit_version,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                pos_net = next(
                    row
                    for row in current_totals
                    if row.total_name == "POS Net" and row.level == "Store"
                )
                assert pos_net.calculated_amount == Decimal("100.00")

                result = await review_corrected_detail(
                    case.id,
                    DetailReview(
                        rationale="Product exists; the linked POS transaction now passes item validation."
                    ),
                    db,
                    {"user": "finance.reviewer", "role": "finance"},
                )
                await db.refresh(exception)
                await db.refresh(case)
                assert result == {"case_id": case.id, "status": "Closed", "transaction_count": 1}
                assert exception.status == "Resolved"
                assert case.status == "Closed"
                snapshot = (
                    await db.execute(
                        select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case.id)
                    )
                ).scalar_one()
                assert snapshot.evidence_data["store_day_audit_version"] == 2
                assert snapshot.evidence_data["product_codes_checked"] == ["MISSING"]
                assert snapshot.evidence_data["all_linked_transactions_passed"] is True
                totals_created_at = datetime.fromisoformat(snapshot.evidence_data["totals_created_at"])
                product_updated_at = product.updated_at
                if totals_created_at.tzinfo is None:
                    totals_created_at = totals_created_at.replace(tzinfo=UTC)
                if product_updated_at.tzinfo is None:
                    product_updated_at = product_updated_at.replace(tzinfo=UTC)
                assert totals_created_at > product_updated_at
                line = (await db.execute(select(TransactionLine))).scalar_one()
                assert line.item_code == "MISSING"  # POS evidence remains unchanged.
        finally:
            await engine.dispose()

    asyncio.run(run())
