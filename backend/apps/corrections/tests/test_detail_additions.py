"""Existing-receipt additions use the same financial signs and precision as ingest."""

from decimal import Decimal

import pytest

from apps.corrections.detail_additions import (
    normalize_item_addition,
    normalize_tender_addition,
    prepare_item_addition,
    prepare_tender_addition,
)


@pytest.mark.parametrize("quantity", [0, -1, 1.0001, True])
def test_item_addition_rejects_invalid_uom_quantity(quantity):
    with pytest.raises(ValueError, match="uom_quantity"):
        normalize_item_addition(
            {
                "item_code": "SKU",
                "quantity": "1",
                "unit_price": "10",
                "source_attributes": {"uom_quantity": quantity},
            },
            "Sale",
            1,
        )


from fastapi import HTTPException

from apps.corrections.validation import validate_adjustment_values


@pytest.mark.parametrize("kind, sign", [("Sale", 1), ("Return", -1)])
def test_item_and_tender_additions_follow_transaction_sign(kind, sign):
    item = normalize_item_addition(
        {"item_code": "SKU1", "quantity": "2", "unit_price": "5.00"}, kind, 3
    )
    tender = normalize_tender_addition({"tender_type": "Cash", "amount": "10.00"}, kind)
    assert item["line_no"] == 3
    assert item["gross_amount"] == Decimal("10.00") * sign
    assert tender["amount"] == Decimal("10.00") * sign


def test_additions_reject_invalid_values():
    with pytest.raises(ValueError):
        normalize_item_addition({"item_code": "", "quantity": "1", "unit_price": "1"}, "Sale", 1)
    with pytest.raises(ValueError):
        normalize_tender_addition({"tender_type": "Cash", "amount": "1.001"}, "Sale")
    with pytest.raises(ValueError):
        normalize_tender_addition({"tender_type": "Cash", "amount": "1"}, "Deposit")
    with pytest.raises(HTTPException) as taxed:
        validate_adjustment_values(
            "ItemAddition",
            {"item_code": "SKU", "quantity": "1", "unit_price": "10", "tax_rate": "0.1"},
        )
    assert "tax summary treatment" in taxed.value.detail


def test_matched_receipt_item_addition_creates_audit_finding_once():
    import asyncio

    from models import Base, CanonicalTransaction, FoundationReference
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.cases.corrected_detail_review import raise_new_detail_findings
    from apps.cases.models import Exception as AuditException
    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="known", category="Item", code="KNOWN", name="Known", active=True
                    )
                )
                await ingest(
                    db,
                    "POS",
                    "delivery",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10",
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                transaction.reconciliation_status, transaction.disposition = "Matched", "Closed"
                await db.commit()
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemAddition",
                        rationale="Receipt evidence",
                        proposed_values={
                            "item_code": "UNKNOWN",
                            "quantity": "1",
                            "unit_price": "10",
                        },
                    ),
                    db,
                    {"user": "maker", "role": "finance"},
                )
                await approve_adjustment(
                    proposal["id"], db, {"user": "reviewer", "role": "finance"}
                )
                assert transaction.reconciliation_status == "Exception"
                assert (
                    len(
                        (
                            await db.execute(
                                select(AuditException).where(
                                    AuditException.exception_type == "SKU_NOT_FOUND"
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    == 1
                )
                await raise_new_detail_findings(db, [transaction])
                assert (
                    len(
                        (
                            await db.execute(
                                select(AuditException).where(
                                    AuditException.exception_type == "SKU_NOT_FOUND"
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    == 1
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_correcting_return_item_reaudits_later_returns_against_original_sale():
    import asyncio

    from models import Base, CanonicalTransaction, FoundationReference, TransactionLine
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.cases.models import Exception as AuditException
    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="known-product",
                        category="Item",
                        code="SKU",
                        name="Shirt",
                        active=True,
                    )
                )
                await ingest(
                    db,
                    "POS",
                    "delivery",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "100",
                            "transaction_number": "1",
                            "payment_reference": "ORDER-1",
                            "lines": [
                                {
                                    "item_code": "SKU",
                                    "quantity": "1",
                                    "unit_price": "100",
                                    "gross_amount": "100",
                                }
                            ],
                        },
                        {
                            "source_record_id": "ret-1",
                            "record_type": "Return",
                            "event_time": "2026-10-01T12:00:00Z",
                            "store_id": "S1",
                            "amount": "100",
                            "transaction_number": "2",
                            "original_reference": "ORDER-1",
                            "lines": [
                                {
                                    "item_code": "WRONG",
                                    "quantity": "1",
                                    "unit_price": "100",
                                    "gross_amount": "100",
                                }
                            ],
                        },
                        {
                            "source_record_id": "ret-2",
                            "record_type": "Return",
                            "event_time": "2026-10-01T14:00:00Z",
                            "store_id": "S1",
                            "amount": "100",
                            "transaction_number": "3",
                            "original_reference": "ORDER-1",
                            "lines": [
                                {
                                    "item_code": "SKU",
                                    "quantity": "1",
                                    "unit_price": "100",
                                    "gross_amount": "100",
                                }
                            ],
                        },
                    ],
                )
                transactions = (
                    (
                        await db.execute(
                            select(CanonicalTransaction).order_by(
                                CanonicalTransaction.event_timestamp
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                sale, first, second = transactions
                sale.reconciliation_status = first.reconciliation_status = (
                    second.reconciliation_status
                ) = "Matched"
                lines = (
                    (
                        await db.execute(
                            select(TransactionLine).where(
                                TransactionLine.transaction_id == first.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=first.id,
                        adjustment_type="Item",
                        rationale="Verified return receipt",
                        proposed_values={"line_no": lines[0].line_no, "item": "SKU"},
                    ),
                    db,
                    {"user": "maker", "role": "finance"},
                )
                with pytest.raises(HTTPException) as same_user:
                    await approve_adjustment(
                        proposal["id"], db, {"user": "maker", "role": "finance"}
                    )
                assert same_user.value.status_code == 403
                await approve_adjustment(
                    proposal["id"], db, {"user": "reviewer", "role": "finance"}
                )
                await db.refresh(first)
                await db.refresh(second)
                assert first.reconciliation_status == "Matched"
                assert second.reconciliation_status == "Exception"
                finding = (
                    await db.execute(
                        select(AuditException).where(
                            AuditException.exception_type == "RETURN_OVER_SOLD"
                        )
                    )
                ).scalar_one()
                assert finding.case_id
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_tender_addition_contract_rejects_unknown_fields_and_invalid_values():
    validate_adjustment_values("TenderAddition", {"tender_type": "Cash", "amount": "10.00"})
    for values in (
        {"tender_type": "Cash", "amount": "0"},
        {"tender_type": "Cash", "amount": "1", "unexpected": "x"},
        {"tender_type": "Unsupported", "amount": "1"},
    ):
        with pytest.raises(HTTPException) as invalid:
            validate_adjustment_values("TenderAddition", values)
        assert invalid.value.status_code == 422


def test_customer_details_correction_is_merged_approved_and_hidden_from_auditor_response():
    import asyncio

    from models import Base
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest
    from apps.transactions.models import CanonicalTransaction

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "customer-detail-delivery",
                    [
                        {
                            "source_record_id": "sale-customer-details",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10.00",
                            "customer_details": {
                                "name": "Tom",
                                "home_phone": "517-324-3585",
                                "address_line_1": "1246 Everett Avenue",
                            },
                        }
                    ],
                )
                await db.commit()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                assert transaction.customer_details == {
                    "name": "Tom",
                    "home_phone": "517-324-3585",
                    "address_line_1": "1246 Everett Avenue",
                }
                response = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="Customer",
                        proposed_values={"customer_details": {"email": "tom@example.test"}},
                        rationale="Customer provided an updated email",
                    ),
                    db,
                    {"user": "auditor", "role": "analyst"},
                )
                assert "customer_details" not in response["proposed_values"]
                adjustment_id = response["id"]
                await approve_adjustment(adjustment_id, db, {"user": "finance.reviewer"})
                await db.refresh(transaction)
                assert transaction.customer_details == {
                    "name": "Tom",
                    "home_phone": "517-324-3585",
                    "address_line_1": "1246 Everett Avenue",
                    "email": "tom@example.test",
                }
                with pytest.raises(HTTPException, match="unchanged"):
                    await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="Customer",
                            proposed_values={"customer_details": {"email": "tom@example.test"}},
                            rationale="Duplicate detail correction",
                        ),
                        db,
                        {"user": "auditor", "role": "analyst"},
                    )
                cleared = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="Customer",
                        proposed_values={
                            "customer_details": {},
                            "clear_customer_details": True,
                        },
                        rationale="Customer requested removal of contact details",
                    ),
                    db,
                    {"user": "auditor", "role": "analyst"},
                )
                await approve_adjustment(cleared["id"], db, {"user": "finance.reviewer"})
                await db.refresh(transaction)
                assert transaction.customer_details is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_item_quantity_correction_contract_accepts_bounded_nonzero_three_decimal_values():
    from apps.corrections.routes import validate_adjustment_values

    validate_adjustment_values("ItemQuantity", {"line_no": 1, "quantity": "2.125"})
    for values in (
        {"line_no": 1, "quantity": "0"},
        {"line_no": 1, "quantity": "-2"},
        {"line_no": 1, "quantity": "2.1234"},
        {"line_no": 1, "quantity": "2", "unexpected": True},
        {"line_no": 1, "quantity": "2", "applied_quantity": "999"},
    ):
        with pytest.raises(HTTPException) as invalid:
            validate_adjustment_values("ItemQuantity", values)
        assert invalid.value.status_code == 422


def test_item_details_correction_contract_accepts_retail_item_attributes_and_price():
    validate_adjustment_values(
        "ItemDetails",
        {
            "line_no": 1,
            "fields": {
                "unit_price": "12.50",
                "original_unit_price": "15.00",
                "price_override_reason": "Shelf label mismatch",
                "return_reason": "Wrong size",
                "source_attributes": {
                    "customer_order_no": "CO-12",
                    "customer_order_line_no": "3",
                    "customer_order_date": "2026-10-01",
                    "sales_type": "Pickup",
                },
            },
        },
    )


@pytest.mark.parametrize(
    "transaction_type, signed_amount, tender_sign, corrected_amount",
    [("Sale", "12.00", 1, "8.00"), ("Return", "-12.00", -1, "-8.00")],
)
def test_tender_amount_correction_is_scoped_stale_checked_and_finance_approved(
    transaction_type, signed_amount, tender_sign, corrected_amount
):
    import asyncio
    from decimal import Decimal

    from fastapi import HTTPException
    from models import Base, CanonicalTransaction, StoreDay, TransactionTender
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.models import SourceRecord
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "tender-amount-correction",
                    [
                        {
                            "source_record_id": "sale-tender-amount",
                            "record_type": transaction_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": str(abs(Decimal(signed_amount))),
                            "tenders": [
                                {"tender_type": "Cash", "amount": "10.00"},
                                {"tender_type": "Card", "amount": "2.00"},
                            ],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                source_record = (
                    await db.execute(
                        select(SourceRecord).where(SourceRecord.source_record_id == "sale-tender-amount")
                    )
                ).scalar_one()
                original_payload = source_record.payload
                original_payload_hash = source_record.payload_hash
                tenders = (await db.execute(select(TransactionTender).order_by(TransactionTender.id))).scalars().all()
                card = next(row for row in tenders if row.tender_type == "Card")
                day = StoreDay(
                    id="day-tender-amount",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Open",
                    audit_version=1,
                    totals_stale=False,
                )
                db.add(day)
                await db.commit()

                with pytest.raises(HTTPException) as unchanged:
                    await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="TenderAmount",
                            proposed_values={
                                "tender_id": card.id,
                                "amount": str(Decimal("2.00") * tender_sign),
                            },
                            rationale="Receipt confirms the existing tender amount",
                        ),
                        db,
                        {"user": "sales.auditor", "role": "analyst"},
                    )
                assert unchanged.value.status_code == 422
                wrong_sign = str(-Decimal(corrected_amount))
                with pytest.raises(HTTPException) as invalid_sign:
                    await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=transaction.id,
                            adjustment_type="TenderAmount",
                            proposed_values={"tender_id": card.id, "amount": wrong_sign},
                            rationale="Settlement record supports a corrected amount",
                        ),
                        db,
                        {"user": "sales.auditor", "role": "analyst"},
                    )
                assert invalid_sign.value.status_code == 422

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="TenderAmount",
                        proposed_values={"tender_id": card.id, "amount": corrected_amount},
                        rationale="Settlement record confirms the captured card amount was $8.00",
                    ),
                    db,
                    {"user": "sales.auditor", "role": "analyst"},
                )
                assert proposal["proposed_values"]["before_amount"] == str(
                    Decimal("2.00") * tender_sign
                )
                with pytest.raises(HTTPException) as own_approval:
                    await approve_adjustment(proposal["id"], db, {"user": "sales.auditor"})
                assert own_approval.value.status_code == 403

                card.amount = Decimal("3.00") * tender_sign
                await db.commit()
                with pytest.raises(HTTPException) as stale:
                    await approve_adjustment(proposal["id"], db, {"user": "finance.reviewer"})
                assert stale.value.status_code == 409
                card.amount = Decimal("2.00") * tender_sign
                await db.commit()

                await approve_adjustment(proposal["id"], db, {"user": "finance.reviewer"})
                await db.refresh(transaction)
                await db.refresh(day)
                await db.refresh(card)
                await db.refresh(source_record)
                assert card.amount == Decimal(corrected_amount)
                assert transaction.signed_amount == Decimal(signed_amount)
                assert source_record.payload == original_payload
                assert source_record.payload_hash == original_payload_hash
                assert day.totals_stale is True
                from apps.corrections.history import build_history
                from apps.corrections.models import TransactionAdjustment

                adjustment = await db.get(TransactionAdjustment, proposal["id"])
                history = build_history({}, [adjustment])["changes"][0]
                assert history["field"] == f"Tender amount {card.id[:8]}"
                assert history["before"] == str(Decimal("2.00") * tender_sign)
                assert history["after"] == corrected_amount
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "values",
    [
        {"line_no": 1, "fields": {}},
        {"line_no": 1, "fields": {"unit_price": "-1"}},
        {"line_no": 1, "fields": {"unit_price": "1.001"}},
        {"line_no": 1, "fields": {"source_attributes": {"unexpected": "x"}}},
        {"line_no": 1, "fields": {"source_attributes": {"customer_order_date": "yesterday"}}},
        {"line_no": 0, "fields": {"return_reason": "Changed mind"}},
        {"line_no": 1, "fields": {"unexpected": "x"}},
    ],
)
def test_item_details_correction_contract_rejects_unsupported_or_invalid_changes(values):
    with pytest.raises(HTTPException) as invalid:
        validate_adjustment_values("ItemDetails", values)
    assert invalid.value.status_code == 422


@pytest.mark.parametrize("record_type, sign", [("Sale", Decimal("1")), ("Return", Decimal("-1"))])
def test_finance_approval_corrects_item_details_and_recalculates_price_tax_and_history(
    record_type, sign
):
    import asyncio

    from models import (
        Base,
        CanonicalTransaction,
        TransactionAdjustment,
        TransactionLine,
        TransactionTax,
    )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.history import build_history
    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest
    from apps.store_days.models import StoreDay

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "item-details-correction",
                    [
                        {
                            "source_record_id": "sale-item-details",
                            "record_type": record_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "22.00",
                            "lines": [
                                {
                                    "item_code": "SKU-1",
                                    "quantity": "2",
                                    "unit_price": "10.00",
                                    "tax_code": "VAT",
                                    "tax_rate": "0.10",
                                    "source_attributes": {
                                        "department": "12",
                                        "sales_type": "Delivery",
                                    },
                                }
                            ],
                            "taxes": [
                                {
                                    "tax_code": "VAT",
                                    "tax_name": "VAT",
                                    "rate": "0.10",
                                    "taxable_amount": "20.00",
                                    "tax_amount": "2.00",
                                }
                            ],
                            "tenders": [{"tender_type": "Cash", "amount": "22.00"}],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                line = (await db.execute(select(TransactionLine))).scalar_one()
                day = StoreDay(
                    id="day-item-details",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Open",
                    audit_version=1,
                    totals_stale=False,
                )
                db.add(day)
                await db.commit()

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemDetails",
                        rationale="Verified receipt shows a price override and pickup order",
                        proposed_values={
                            "line_no": line.line_no,
                            "fields": {
                                "unit_price": "12.50",
                                "original_unit_price": "15.00",
                                "price_override_reason": "Shelf label mismatch",
                                "return_reason": "Wrong size",
                                "source_attributes": {
                                    "customer_order_no": "CO-12",
                                    "customer_order_line_no": "3",
                                    "customer_order_date": "2026-10-01",
                                    "sales_type": "Pickup",
                                },
                            },
                        },
                    ),
                    db,
                    {"user": "auditor", "role": "finance"},
                )
                assert proposal["proposed_values"]["before"]["unit_price"] == "10.00"
                approved = await approve_adjustment(
                    proposal["id"], db, {"user": "reviewer", "role": "finance"}
                )
                await db.refresh(line)
                tax_summary = (await db.execute(select(TransactionTax))).scalar_one()
                adjustment = await db.get(TransactionAdjustment, proposal["id"])

                assert approved["status"] == "Approved"
                assert line.unit_price == Decimal("12.50")
                assert line.original_unit_price == Decimal("15.00")
                assert line.price_override_reason == "Shelf label mismatch"
                assert line.return_reason == "Wrong size"
                assert line.gross_amount == sign * Decimal("25.00")
                assert line.tax_amount == sign * Decimal("2.50")
                assert line.source_attributes == {
                    "department": "12",
                    "sales_type": "Pickup",
                    "customer_order_no": "CO-12",
                    "customer_order_line_no": "3",
                    "customer_order_date": "2026-10-01",
                }
                assert tax_summary.taxable_amount == sign * Decimal("25.00")
                assert tax_summary.tax_amount == sign * Decimal("2.50")
                assert transaction.detail_status == "Unbalanced"
                assert day.totals_stale
                change = build_history({}, [adjustment])["changes"][0]
                assert change["before"] == {
                    "unit_price": "10.00",
                    "original_unit_price": None,
                    "price_override_reason": None,
                    "return_reason": None,
                    "source_attributes": {
                        "customer_order_no": None,
                        "customer_order_line_no": None,
                        "customer_order_date": None,
                        "sales_type": "Delivery",
                    },
                }
                assert change["after"]["unit_price"] == "12.50"
                assert change["after"]["source_attributes"]["sales_type"] == "Pickup"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_item_details_approval_rejects_a_stale_line_snapshot():
    import asyncio

    from fastapi import HTTPException
    from models import Base, CanonicalTransaction, TransactionLine
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest
    from apps.store_days.models import StoreDay

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "stale-item-details-correction",
                    [
                        {
                            "source_record_id": "stale-item-details-sale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10.00",
                            "lines": [
                                {"item_code": "SKU-1", "quantity": "1", "unit_price": "10.00"}
                            ],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                line = (await db.execute(select(TransactionLine))).scalar_one()
                db.add(
                    StoreDay(
                        id="day-stale-item-details",
                        store_id="S1",
                        business_date="2026-10-01",
                        status="Open",
                        audit_version=1,
                        totals_stale=False,
                    )
                )
                await db.commit()
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemDetails",
                        rationale="Correct the override reason",
                        proposed_values={
                            "line_no": line.line_no,
                            "fields": {"price_override_reason": "Verified"},
                        },
                    ),
                    db,
                    {"user": "auditor", "role": "finance"},
                )
                line.unit_price = Decimal("11.00")
                await db.commit()
                with pytest.raises(HTTPException, match="Item details changed") as stale:
                    await approve_adjustment(
                        proposal["id"], db, {"user": "reviewer", "role": "finance"}
                    )
                assert stale.value.status_code == 409
                await db.refresh(line)
                assert line.unit_price == Decimal("11.00")
                assert line.price_override_reason is None
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "record_type, sign",
    [("Sale", Decimal("1")), ("Return", Decimal("-1"))],
)
def test_approved_item_quantity_correction_recalculates_line_tax_and_preserves_transaction_direction(
    record_type, sign
):
    import asyncio

    from models import (
        Base,
        CanonicalTransaction,
        TransactionAdjustment,
        TransactionLine,
        TransactionTax,
    )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "quantity-correction",
                    [
                        {
                            "source_record_id": f"{record_type}-1",
                            "record_type": record_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "11.00",
                            "lines": [
                                {
                                    "item_code": "SKU-1",
                                    "quantity": "1",
                                    "unit_price": "10.00",
                                    "tax_code": "VAT",
                                    "tax_rate": "0.10",
                                }
                            ],
                            "taxes": [
                                {
                                    "tax_code": "VAT",
                                    "tax_name": "VAT",
                                    "rate": "0.10",
                                    "taxable_amount": "10.00",
                                    "tax_amount": "1.00",
                                }
                            ],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                line = (await db.execute(select(TransactionLine))).scalar_one()
                from apps.store_days.models import StoreDay

                day = StoreDay(
                    id=f"day-{record_type}",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Open",
                    audit_version=1,
                    totals_stale=False,
                )
                db.add(day)
                await db.commit()
                from apps.transactions.detail_routes import transaction_item_lines

                line_lookup = await transaction_item_lines(
                    transaction.id, db, {"user": "auditor", "role": "finance"}
                )
                assert line_lookup["items"][0]["quantity"] == line.quantity
                assert line_lookup["items"][0]["unit_price"] == line.unit_price
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemQuantity",
                        proposed_values={"line_no": line.line_no, "quantity": "2.25"},
                        rationale="Verified corrected receipt quantity",
                    ),
                    db,
                    {"user": "auditor", "role": "finance"},
                )
                assert Decimal(proposal["proposed_values"]["before_quantity"]) == sign
                approved = await approve_adjustment(
                    proposal["id"], db, {"user": "reviewer", "role": "finance"}
                )
                await db.refresh(line)
                tax = (await db.execute(select(TransactionTax))).scalar_one()
                adjustment = await db.get(TransactionAdjustment, proposal["id"])
                assert approved["status"] == "Approved"
                assert line.quantity == sign * Decimal("2.250")
                assert line.gross_amount == sign * Decimal("22.50")
                assert line.tax_amount == sign * Decimal("2.25")
                assert tax.taxable_amount == sign * Decimal("22.50")
                assert tax.tax_amount == sign * Decimal("2.25")
                assert transaction.detail_status == "Unbalanced"
                assert day.totals_stale
                assert Decimal(adjustment.proposed_values["before_quantity"]) == sign
                assert Decimal(adjustment.proposed_values["applied_quantity"]) == line.quantity
                from apps.corrections.history import build_history

                change = build_history({}, [adjustment])["changes"][0]
                assert Decimal(change["before"]["quantity"]) == sign
                assert Decimal(change["after"]["quantity"]) == line.quantity
                from apps.exports.models import ExportDestination
                from apps.exports.selection import build

                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.commit()
                exported, items, _, _ = await build(db, destination, "transaction_corrections")
                assert len(exported) == 1
                assert exported[0]["adjustment_type"] == "ItemQuantity"
                assert Decimal(exported[0]["proposed_values"]["applied_quantity"]) == line.quantity
                assert items[0][0] == adjustment.id
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_item_quantity_correction_rejects_a_stale_line_snapshot():
    import asyncio

    from fastapi import HTTPException
    from models import Base, CanonicalTransaction, TransactionLine
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "quantity-correction-stale",
                    [
                        {
                            "source_record_id": "sale-stale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10.00",
                            "lines": [
                                {"item_code": "SKU-1", "quantity": "1", "unit_price": "10.00"}
                            ],
                        }
                    ],
                )
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                line = (await db.execute(select(TransactionLine))).scalar_one()
                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemQuantity",
                        proposed_values={"line_no": line.line_no, "quantity": "2"},
                        rationale="Verified count",
                    ),
                    db,
                    {"user": "auditor", "role": "finance"},
                )
                line.unit_price = Decimal("12.00")
                await db.commit()
                with pytest.raises(HTTPException) as stale:
                    await approve_adjustment(
                        proposal["id"], db, {"user": "reviewer", "role": "finance"}
                    )
                assert stale.value.status_code == 409
                await db.refresh(line)
                assert line.quantity == Decimal("1.000")
                assert line.unit_price == Decimal("12.00")
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "transaction_type, signed_amount", [("Sale", "10.00"), ("Return", "-10.00")]
)
def test_approved_tender_addition_persists_and_recalculates_balance(
    transaction_type, signed_amount
):
    import asyncio

    from integrations.ontology.nimbus import audit
    from models import (
        AuditEvent,
        Base,
        CanonicalTransaction,
        Case,
        ExportDestination,
        StoreDay,
        TransactionAdjustment,
        TransactionTender,
    )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.exports.selection import build
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "delivery",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": transaction_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10",
                        }
                    ],
                )
                await db.commit()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                day = StoreDay(
                    id="day",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Auditing",
                    audit_version=1,
                    totals_stale=False,
                )
                case = Case(
                    id="case",
                    case_number="C1",
                    case_type="Receipt",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="In Review",
                    investigation_status="Ready for Decision",
                    evidence_completeness=100,
                )
                db.add_all([day, case])
                audit(
                    db,
                    "CASE_CREATED",
                    case.id,
                    "Case",
                    case.id,
                    "created",
                    after={"transaction_ids": [transaction.id]},
                )
                await db.commit()
                item_proposal = await prepare_item_addition(
                    db, transaction, {"item_code": "SKU1", "quantity": "1", "unit_price": "10.00"}
                )
                assert item_proposal["line_no"] == 1
                assert len(item_proposal["item_snapshot"]) == 64
                with pytest.raises(ValueError):
                    await prepare_item_addition(db, transaction, item_proposal)
                proposed = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="TenderAddition",
                        proposed_values={
                            "tender_type": "Card",
                            "amount": "10.00",
                            "reference": "4111111111111111",
                            "authorization": "AUTH-7",
                            "source_attributes": {
                                "authorization_source": "Electronic",
                                "verification_type": "PIN Entered",
                                "mode_of_entry": "Magnetic Stripe One Read",
                                "special_condition": "Electronic-secured",
                            },
                        },
                        rationale="Receipt payment recovered",
                    ),
                    db,
                    {"user": "analyst", "role": "finance"},
                )
                proposal = proposed["proposed_values"]
                assert "4111111111111111" not in str(proposal)
                with pytest.raises(ValueError):
                    await prepare_tender_addition(db, transaction, proposal)
                addition_id = proposed["id"]
                with pytest.raises(HTTPException) as own_approval:
                    await approve_adjustment(
                        addition_id, db, {"user": "analyst", "role": "finance"}
                    )
                assert own_approval.value.status_code == 403
                transaction.tender_type = "Card"
                await db.commit()
                with pytest.raises(HTTPException) as stale:
                    await approve_adjustment(addition_id, db, {"user": "finance.user"})
                assert stale.value.status_code == 409
                transaction.tender_type = None
                await db.commit()
                await approve_adjustment(addition_id, db, {"user": "finance.user"})
                assert day.totals_stale and case.amount_needs_review and case.status == "Open"
                assert case.evidence_completeness == 0
                assert (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.case_id == case.id,
                                AuditEvent.event_type == "CASE_EVIDENCE_STALE",
                            )
                        )
                    )
                    .scalars()
                    .one()
                )
                tender = (await db.execute(select(TransactionTender))).scalar_one()
                assert tender.transaction_id == transaction.id
                assert tender.amount == Decimal(signed_amount)
                assert "4111111111111111" not in tender.reference
                assert tender.authorization == "AUTH-7"
                assert tender.source_attributes == {
                    "authorization_source": "Electronic",
                    "verification_type": "PIN Entered",
                    "mode_of_entry": "Magnetic Stripe One Read",
                    "special_condition": "Electronic-secured",
                }
                assert transaction.detail_status == "Balanced"
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.commit()
                records, _, _, _ = await build(db, destination, "transaction_corrections")
                assert len(records) == 1
                assert records[0]["adjustment_type"] == "TenderAddition"
                assert records[0]["proposed_values"]["created_tender_id"] == tender.id
                assert Decimal(records[0]["proposed_values"]["applied_amount"]) == Decimal(
                    signed_amount
                )
                assert "4111111111111111" not in str(records[0])
                approval = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "TRANSACTION_ADJUSTMENT_APPROVED",
                            AuditEvent.object_id == addition_id,
                        )
                    )
                ).scalar_one()
                assert approval.after_state["created_tender_id"] == tender.id
                assert approval.after_state["amount"] == signed_amount
                assert approval.after_state["source_attributes"] == tender.source_attributes
                assert "4111111111111111" not in str(approval.after_state)
                from apps.corrections.history import build_history

                tender_history = build_history(
                    {}, [await db.get(TransactionAdjustment, addition_id)]
                )["changes"][0]
                assert tender_history["after"]["source_attributes"] == tender.source_attributes
                assert tender_history["after"]["authorization"] == "AUTH-7"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "transaction_type, signed_amount", [("Sale", "10.00"), ("Return", "-10.00")]
)
def test_item_addition_proposal_and_independent_approval(transaction_type, signed_amount):
    import asyncio
    from types import SimpleNamespace

    from integrations.ontology.nimbus import audit
    from models import (
        AuditEvent,
        Base,
        CanonicalTransaction,
        Case,
        ExportDestination,
        StoreDay,
        TransactionLine,
    )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.exports.selection import build
    from apps.ingest.service import ingest
    from apps.totals.calculation import aggregate_parameter_definition

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "delivery",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": transaction_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10",
                        }
                    ],
                )
                await db.commit()
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                day = StoreDay(
                    id="day",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Auditing",
                    audit_version=1,
                    totals_stale=False,
                )
                db.add(day)
                case = Case(
                    id="case",
                    case_number="C1",
                    case_type="Receipt",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="In Review",
                    investigation_status="Ready for Decision",
                    evidence_completeness=100,
                )
                db.add(case)
                audit(
                    db,
                    "CASE_CREATED",
                    case.id,
                    "Case",
                    case.id,
                    "created",
                    after={"transaction_ids": [transaction.id]},
                )
                await db.commit()
                proposed = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        adjustment_type="ItemAddition",
                        proposed_values={
                            "item_code": "SKU1",
                            "quantity": "1",
                            "unit_price": "10.00",
                            "description": "Weighted coffee",
                            "source_attributes": {
                                "item_type": "FOOD",
                                "item_status": transaction_type,
                                "selling_uom": "KG",
                                "uom_quantity": 1.001,
                                "department": "0042",
                            },
                        },
                        rationale="Receipt item recovered",
                    ),
                    db,
                    {"user": "maker", "role": "finance"},
                )
                with pytest.raises(HTTPException) as same_user:
                    await approve_adjustment(proposed["id"], db, {"user": "maker"})
                assert same_user.value.status_code == 403
                original_amount = transaction.signed_amount
                transaction.signed_amount = Decimal("11.00")
                await db.commit()
                with pytest.raises(HTTPException) as stale:
                    await approve_adjustment(proposed["id"], db, {"user": "reviewer"})
                assert stale.value.status_code == 409
                transaction.signed_amount = original_amount
                await db.commit()
                await approve_adjustment(proposed["id"], db, {"user": "reviewer"})
                assert day.totals_stale
                assert case.amount_needs_review and case.status == "Open"
                assert case.evidence_completeness == 0
                stale_events = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.case_id == case.id,
                                AuditEvent.event_type == "CASE_EVIDENCE_STALE",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(stale_events) == 1
                line = (await db.execute(select(TransactionLine))).scalar_one()
                assert (line.line_no, line.item_code, line.gross_amount) == (
                    1,
                    "SKU1",
                    Decimal(signed_amount),
                )
                assert line.description == "Weighted coffee"
                assert line.source_attributes == {
                    "item_type": "FOOD",
                    "item_status": transaction_type,
                    "selling_uom": "KG",
                    "uom_quantity": 1.001,
                    "department": "0042",
                }
                definition = SimpleNamespace(
                    parameters=[{"realm": "Line", "field": "gross_amount"}],
                    restrictions=[],
                    aggregation="Sum",
                    level="Store",
                    rollups=[],
                    measure="Amount",
                )
                rows = {"Line": {transaction.id: [line]}}
                included, count = aggregate_parameter_definition(
                    definition,
                    [transaction],
                    rows,
                    amounts=None,
                    taxes={},
                    fuel_items_included=True,
                    fuel_department="0042",
                )
                assert included == {(None, None): Decimal(signed_amount)} and count == 1
                excluded, count = aggregate_parameter_definition(
                    definition,
                    [transaction],
                    rows,
                    amounts=None,
                    taxes={},
                    fuel_items_included=False,
                    fuel_department="0042",
                )
                assert excluded == {} and count == 0
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                await db.commit()
                records, _, _, _ = await build(db, destination, "transaction_corrections")
                assert len(records) == 1
                assert records[0]["proposed_values"]["created_line_id"] == line.id
                assert Decimal(records[0]["proposed_values"]["applied_gross_amount"]) == Decimal(
                    signed_amount
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("treatment", ["add", "included", "included_missing"])
@pytest.mark.parametrize("transaction_type,sign", [("Sale", 1), ("Return", -1)])
def test_taxed_item_addition_respects_reviewed_summary_treatment(treatment, transaction_type, sign):
    import asyncio

    from models import (
        Base,
        CanonicalTransaction,
        TransactionAdjustment,
        TransactionLine,
        TransactionTax,
    )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
    from apps.ingest.service import ingest

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "d",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": transaction_type,
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "11",
                        }
                    ],
                )
                await db.commit()
                tx = (await db.execute(select(CanonicalTransaction))).scalar_one()
                if treatment == "included":
                    db.add(
                        TransactionTax(
                            id="tax",
                            transaction_id=tx.id,
                            tax_code="TAX",
                            tax_name="TAX",
                            rate=Decimal("0.1"),
                            taxable_amount=Decimal("10") * sign,
                            tax_amount=Decimal("1") * sign,
                        )
                    )
                    await db.commit()
                proposed = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=tx.id,
                        adjustment_type="ItemAddition",
                        rationale="Verified receipt tax",
                        proposed_values={
                            "item_code": "SKU",
                            "quantity": "1",
                            "unit_price": "10",
                            "tax_code": "TAX",
                            "tax_rate": "0.1",
                            "tax_summary_treatment": "included"
                            if treatment == "included_missing"
                            else treatment,
                        },
                    ),
                    db,
                    {"user": "maker", "role": "finance"},
                )
                if treatment == "included_missing":
                    with pytest.raises(HTTPException) as missing:
                        await approve_adjustment(proposed["id"], db, {"user": "reviewer"})
                    assert missing.value.status_code == 409
                    await db.rollback()
                    assert (
                        await db.get(TransactionAdjustment, proposed["id"])
                    ).status == "Proposed"
                    assert (await db.execute(select(TransactionLine))).scalars().all() == []
                    return
                if treatment == "included":
                    tax = await db.get(TransactionTax, "tax")
                    tax.tax_amount = Decimal("2") * sign
                    await db.commit()
                    with pytest.raises(HTTPException) as stale:
                        await approve_adjustment(proposed["id"], db, {"user": "reviewer"})
                    assert stale.value.status_code == 409
                    tax.tax_amount = Decimal("1") * sign
                    await db.commit()
                await approve_adjustment(proposed["id"], db, {"user": "reviewer"})
                taxes = (await db.execute(select(TransactionTax))).scalars().all()
                assert len(taxes) == 1 and taxes[0].tax_amount == Decimal("1.00") * sign
        finally:
            await engine.dispose()

    asyncio.run(run())
