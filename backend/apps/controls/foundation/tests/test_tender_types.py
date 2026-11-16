"""Tender types: validated attributes, a dedicated API, and the rules they drive."""

import asyncio

import pytest
from apps.controls.foundation.routes import ReferenceBody
from apps.controls.foundation.tenders import (
    TenderBody,
    create_tender,
    list_tenders,
    normalize_attributes,
    update_tender,
)
from apps.ingest.reconciliation import reconcile
from apps.ingest.service import ingest
from fastapi import HTTPException
from models import AuditEvent, Base, FoundationReference
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance", "role": "finance"}
DAY = "2026-10-01"


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_attributes_are_validated_and_normalized():
    assert normalize_attributes({}) == {
        "tender_group": "Other",
        "requires_reference": False,
        "max_amount": None,
        "oracle_non_merch_code": None,
    }
    assert (
        normalize_attributes({"oracle_non_merch_code": " CASH "})["oracle_non_merch_code"] == "CASH"
    )
    assert normalize_attributes({"max_amount": "250", "x": 1})["max_amount"] == "250.00"
    for bad in (
        {"tender_group": "Crypto"},
        {"requires_reference": "yes"},
        {"max_amount": "-5"},
        {"max_amount": "lots"},
        {"max_amount": "NaN"},
        {"oracle_non_merch_code": "TOO_LONG"},
        {"oracle_non_merch_code": "BAD\n"},
    ):
        with pytest.raises(ValueError):
            normalize_attributes(bad)
    # The generic foundation form applies the same checks to a Tender.
    with pytest.raises(ValidationError):
        ReferenceBody(category="Tender", code="Cash", name="Cash", attributes={"max_amount": "0"})


def test_tender_references_are_read_only_outside_foundation_sync():
    async def scenario(db):
        row = FoundationReference(
            id="voucher",
            category="Tender",
            code="Voucher",
            name="Voucher",
            active=True,
            attributes={"tender_group": "Voucher", "max_amount": "500.00"},
        )
        db.add(row)
        await db.commit()
        with pytest.raises(HTTPException) as create_error:
            await create_tender(TenderBody(code="Cash", name="Cash"), FINANCE)
        with pytest.raises(HTTPException) as update_error:
            await update_tender(
                row.id,
                TenderBody(code="Voucher", name="Gift voucher", active=False),
                FINANCE,
            )
        assert create_error.value.status_code == 405
        assert "ERP-owned" in create_error.value.detail
        assert update_error.value.status_code == 405
        assert "ERP-owned" in update_error.value.detail

        listing = await list_tenders(None, db, FINANCE)
        assert [t["code"] for t in listing["items"]] == ["Voucher"]
        assert "Cash" in listing["known_codes"] and "Voucher" in listing["groups"]
        assert listing["items"][0]["name"] == "Voucher"
        events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
        assert events == []

    run_with_db(scenario)


def sale(record_id, tender, amount, reference=None):
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "store_id": "S1",
        "amount": amount,
        "tenders": [{"tender_type": tender, "amount": amount, "reference": reference}],
    }


def test_reference_and_limit_rules_flag_the_right_transactions():
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="a",
                    category="Tender",
                    code="Cash",
                    name="Cash",
                    active=True,
                    attributes={"max_amount": "100"},
                ),
                FoundationReference(
                    id="b",
                    category="Tender",
                    code="GiftCard",
                    name="Gift card",
                    active=True,
                    attributes={"requires_reference": True},
                ),
            ]
        )
        await ingest(
            db,
            "POS",
            "d",
            [
                sale("ok1", "Cash", "40"),
                sale("big", "Cash", "150"),  # over the Cash limit
                sale("noref", "GiftCard", "20"),  # reference required, none given
                sale("ref", "GiftCard", "20", reference="GC-1"),  # fine
                sale("off", "Voucher", "10"),  # not enabled
            ],
        )
        await db.commit()
        exceptions = (await reconcile(db, DAY))["exceptions"]
        assert exceptions["TENDER_OVER_LIMIT"] == 1
        assert exceptions["TENDER_REF_REQ"] == 1
        assert exceptions["TENDER_NOT_FOUND"] == 1

    run_with_db(scenario)
