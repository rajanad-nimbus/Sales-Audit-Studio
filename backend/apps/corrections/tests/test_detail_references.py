"""Configured item and tender references use the governed correction lifecycle."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    Base,
    CanonicalTransaction,
    FoundationReference,
    TransactionLine,
    TransactionTender,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.corrections.routes import (
    AdjustmentBody,
    approve_adjustment,
    propose_adjustment,
)
from apps.transactions.detail_routes import transaction_changes

NOW = datetime(2026, 11, 1, 12, tzinfo=UTC)


def test_detail_reference_validation_requires_one_typed_target():
    from apps.corrections.validation import validate_adjustment_values

    validate_adjustment_values(
        "DetailReference",
        {"level": "Item", "reference_field": "COLOR_CODE", "line_no": 1, "value": "RED"},
    )
    validate_adjustment_values(
        "DetailReference",
        {
            "level": "Tender",
            "reference_field": "PAYMENT_KIND",
            "tender_id": "tender-1",
            "value": "VISA",
        },
    )
    for values in (
        {"level": "Item", "reference_field": "COLOR_CODE", "value": "RED"},
        {
            "level": "Item",
            "reference_field": "COLOR_CODE",
            "line_no": 1,
            "tender_id": "tender-1",
            "value": "RED",
        },
        {
            "level": "Tender",
            "reference_field": "PAYMENT_KIND",
            "tender_id": "tender-1",
            "line_no": 1,
            "value": "VISA",
        },
        {"level": "Item", "reference_field": "not a code", "line_no": 1, "value": "RED"},
    ):
        with pytest.raises(HTTPException) as error:
            validate_adjustment_values("DetailReference", values)
        assert error.value.status_code == 422


def test_item_replacement_requires_an_active_product_reference():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                db.add(
                    CanonicalTransaction(
                        id="transaction-1",
                        business_date="2026-11-01",
                        transaction_date=NOW,
                        event_timestamp=NOW,
                        processing_timestamp=NOW,
                        settlement_date="2026-11-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("15.00"),
                        store_id="S1",
                        channel_id="store",
                        tender_type="Card",
                        payment_reference="PAY-1",
                        reconciliation_status="Unmatched",
                    )
                )
                db.add(
                    TransactionLine(
                        id="line-1",
                        transaction_id="transaction-1",
                        line_no=1,
                        item_code="UNKNOWN",
                        description="Shirt",
                        quantity=Decimal("1"),
                        unit_price=Decimal("15.00"),
                        gross_amount=Decimal("15.00"),
                    )
                )
                db.add(
                    FoundationReference(
                        id="product-active",
                        category="Product",
                        code="SHIRT-1",
                        name="Shirt",
                        active=True,
                    )
                )
                db.add(
                    FoundationReference(
                        id="product-inactive",
                        category="Item",
                        code="SHIRT-OLD",
                        name="Old shirt",
                        active=False,
                    )
                )
                db.add(
                    FoundationReference(
                        id="product-future",
                        category="Item",
                        code="SHIRT-FUTURE",
                        name="Future shirt",
                        active=True,
                        attributes={"effective_from": "2026-11-02"},
                    )
                )
                await db.commit()
                finance = {"user": "finance@example.com", "role": "finance"}

                for code in ("NOT-IN-CATALOG", "SHIRT-OLD", "SHIRT-FUTURE"):
                    with pytest.raises(HTTPException) as rejected:
                        await propose_adjustment(
                            AdjustmentBody(
                                transaction_id="transaction-1",
                                adjustment_type="Item",
                                proposed_values={"line_no": 1, "item": code},
                                rationale="POS code verified against the receipt",
                            ),
                            db,
                            finance,
                        )
                    assert rejected.value.status_code == 422
                    if code == "NOT-IN-CATALOG":
                        assert "Product steward create it in ERP and sync it" in rejected.value.detail
                        assert "request" not in rejected.value.detail.lower()
                    if code == "NOT-IN-CATALOG":
                        assert "Product steward create it in ERP and sync it" in rejected.value.detail
                        assert "request" not in rejected.value.detail.lower()

                proposal = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id="transaction-1",
                        adjustment_type="Item",
                        proposed_values={"line_no": 1, "item": "SHIRT-1"},
                        rationale="POS code verified against the receipt",
                    ),
                    db,
                    finance,
                )
                product = await db.get(FoundationReference, "product-active")
                product.active = False
                await db.commit()
                with pytest.raises(HTTPException) as stale_product:
                    await approve_adjustment(
                        proposal["id"], db, {"user": "reviewer@example.com", "role": "finance"}
                    )
                assert stale_product.value.status_code == 409
                line = await db.get(TransactionLine, "line-1")
                assert line.item_code == "UNKNOWN"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_item_and_tender_detail_references_require_active_matching_fields_and_are_approved():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                db.add(
                    CanonicalTransaction(
                        id="transaction-1",
                        business_date="2026-11-01",
                        transaction_date=NOW,
                        event_timestamp=NOW,
                        processing_timestamp=NOW,
                        settlement_date="2026-11-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("15.00"),
                        store_id="S1",
                        channel_id="store",
                        tender_type="Card",
                        payment_reference="PAY-1",
                        reconciliation_status="Unmatched",
                    )
                )
                db.add_all(
                    [
                        TransactionLine(
                            id="line-1",
                            transaction_id="transaction-1",
                            line_no=1,
                            item_code="SKU-1",
                            description="Shirt",
                            quantity=Decimal("1"),
                            unit_price=Decimal("15.00"),
                            gross_amount=Decimal("15.00"),
                            source_attributes={"COLOR_CODE": "BLUE"},
                        ),
                        TransactionTender(
                            id="tender-1",
                            transaction_id="transaction-1",
                            tender_type="Card",
                            amount=Decimal("15.00"),
                            reference="PAY-1",
                            source_attributes={"PAYMENT_KIND": "CREDIT"},
                        ),
                        FoundationReference(
                            id="field-color",
                            category="ReferenceField",
                            code="COLOR_CODE",
                            name="Color",
                            active=True,
                            attributes={"level": "Item"},
                        ),
                        FoundationReference(
                            id="field-payment",
                            category="ReferenceField",
                            code="PAYMENT_KIND",
                            name="Payment kind",
                            active=True,
                            attributes={"level": "Tender"},
                        ),
                        FoundationReference(
                            id="field-inactive",
                            category="ReferenceField",
                            code="OLD_CODE",
                            name="Old code",
                            active=False,
                            attributes={"level": "Item"},
                        ),
                    ]
                )
                await db.commit()
                finance = {"user": "finance@example.com", "role": "finance"}
                item = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id="transaction-1",
                        adjustment_type="DetailReference",
                        proposed_values={
                            "level": "Item",
                            "reference_field": "COLOR_CODE",
                            "line_no": 1,
                            "value": "RED",
                        },
                        rationale="Verified product label",
                    ),
                    db,
                    finance,
                )
                tender = await propose_adjustment(
                    AdjustmentBody(
                        transaction_id="transaction-1",
                        adjustment_type="DetailReference",
                        proposed_values={
                            "level": "Tender",
                            "reference_field": "PAYMENT_KIND",
                            "tender_id": "tender-1",
                            "value": "DEBIT",
                        },
                        rationale="Processor receipt confirms debit tender",
                    ),
                    db,
                    finance,
                )
                assert item["proposed_values"]["before_value"] == "BLUE"
                assert tender["proposed_values"]["before_value"] == "CREDIT"

                with pytest.raises(HTTPException) as inactive:
                    await propose_adjustment(
                        AdjustmentBody(
                            transaction_id="transaction-1",
                            adjustment_type="DetailReference",
                            proposed_values={
                                "level": "Item",
                                "reference_field": "OLD_CODE",
                                "line_no": 1,
                                "value": "NEW",
                            },
                            rationale="Inactive fields cannot be corrected",
                        ),
                        db,
                        finance,
                    )
                assert inactive.value.status_code == 422

                line = await db.get(TransactionLine, "line-1")
                line.source_attributes = {"COLOR_CODE": "GREEN"}
                await db.commit()
                with pytest.raises(HTTPException) as stale_detail:
                    await approve_adjustment(item["id"], db, finance)
                assert stale_detail.value.status_code == 409
                line.source_attributes = {"COLOR_CODE": "BLUE"}
                await db.commit()

                field = await db.get(FoundationReference, "field-payment")
                field.active = False
                await db.commit()
                with pytest.raises(HTTPException) as stale_definition:
                    await approve_adjustment(tender["id"], db, finance)
                assert stale_definition.value.status_code == 409
                field.active = True
                await db.commit()

                await approve_adjustment(item["id"], db, finance)
                await approve_adjustment(tender["id"], db, finance)
                line = await db.get(TransactionLine, "line-1")
                tender_row = await db.get(TransactionTender, "tender-1")
                assert line.source_attributes["COLOR_CODE"] == "RED"
                assert tender_row.source_attributes["PAYMENT_KIND"] == "DEBIT"

                history = await transaction_changes("transaction-1", db, finance)
                changes = {row["id"]: row for row in history["changes"]}
                assert (changes[item["id"]]["before"], changes[item["id"]]["after"]) == (
                    "BLUE",
                    "RED",
                )
                assert (changes[tender["id"]]["before"], changes[tender["id"]]["after"]) == (
                    "CREDIT",
                    "DEBIT",
                )
                assert history["original"]["item_reference_attributes"]["1"]["COLOR_CODE"] == "BLUE"
                assert (
                    history["current"]["tender_reference_attributes"]["tender-1"]["PAYMENT_KIND"]
                    == "DEBIT"
                )
        finally:
            await engine.dispose()

    asyncio.run(run())
