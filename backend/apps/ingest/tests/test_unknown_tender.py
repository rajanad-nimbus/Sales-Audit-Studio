"""A tender the retailer has not enabled in its Tender reference data is an audit error."""

import asyncio

import pytest
from apps.controls.foundation.routes import ReferenceBody
from apps.ingest.reconciliation import reconcile
from apps.ingest.scenarios import line as scenario_line
from apps.ingest.service import ingest
from models import Base, FoundationReference
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def sale(record_id: str, tender: str) -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "store_id": "S1",
        "amount": "10",
        "tenders": [{"tender_type": tender, "amount": "10"}],
    }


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


def test_unknown_tender_is_flagged_only_once_tenders_are_defined():
    async def scenario(db):
        await ingest(db, "POS", "d1", [sale("a", "GiftCard")])
        await db.commit()
        assert "TENDER_NOT_FOUND" not in (await reconcile(db, DAY))["exceptions"]

        db.add(
            FoundationReference(id="t", category="Tender", code="Cash", name="Cash", active=True)
        )
        await ingest(db, "POS", "d2", [sale("b", "GiftCard"), sale("c", "Cash")])
        await db.commit()
        result = await reconcile(db, DAY)
        # a was matched before tenders were defined and is not re-audited; b is flagged; c is enabled.
        assert result["exceptions"]["TENDER_NOT_FOUND"] == 1

    run_with_db(scenario)


def test_configured_gift_card_tender_checks_reference_and_configured_amount_limit():
    async def scenario(db):
        db.add(
            FoundationReference(
                id="gift-card",
                category="Tender",
                code="GiftCard",
                name="Gift Card",
                active=True,
                attributes={"requires_reference": True, "max_amount": "50.00"},
            )
        )
        valid = sale("gift-card-valid", "GiftCard")
        valid["tenders"][0]["reference"] = "GC-2048"
        missing_reference = sale("gift-card-missing-reference", "GiftCard")
        over_limit = sale("gift-card-over-limit", "GiftCard")
        over_limit["tenders"][0]["reference"] = "GC-2049"
        over_limit["amount"] = "60.00"
        over_limit["tenders"][0]["amount"] = "60.00"
        await ingest(db, "POS", "gift-cards", [valid, missing_reference, over_limit])

        result = await reconcile(db, DAY)

        assert "TENDER_NOT_FOUND" not in result["exceptions"]
        assert result["exceptions"]["TENDER_REF_REQ"] == 1
        assert result["exceptions"]["TENDER_OVER_LIMIT"] == 1

    run_with_db(scenario)


def test_nonzero_sale_without_tender_rows_is_flagged_without_a_tender_catalog():
    async def scenario(db):
        record = sale("missing-tender", "Cash")
        record["tenders"] = []
        result = await ingest(db, "POS", "d1", [record])
        assert result["quarantined"] == 0

        audit_result = await reconcile(db, DAY)
        assert audit_result["exceptions"]["TENDER_MISSING"] == 1
        assert "TENDER_NOT_FOUND" not in audit_result["exceptions"]

    run_with_db(scenario)


def test_unknown_product_and_unknown_tender_both_raise_findings_on_one_transaction():
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="known-cash", category="Tender", code="Cash", name="Cash", active=True
                ),
                FoundationReference(
                    id="known-product",
                    category="Item",
                    code="KNOWN",
                    name="Known product",
                    active=True,
                ),
            ]
        )
        record = sale("mixed-rule-findings", "GiftCard")
        record["amount"] = "113.00"
        record["tenders"][0]["amount"] = "113.00"
        record["lines"] = [scenario_line("UNKNOWN")]
        await ingest(db, "POS", "mixed-rule-findings", [record])

        result = await reconcile(db, DAY)

        assert result["exceptions"]["SKU_NOT_FOUND"] == 1
        assert result["exceptions"]["TENDER_NOT_FOUND"] == 1

    run_with_db(scenario)


def test_unknown_product_and_tender_mismatch_both_raise_findings_on_one_transaction():
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="mixed-cash", category="Tender", code="Cash", name="Cash", active=True
                ),
                FoundationReference(
                    id="mixed-known-product",
                    category="Item",
                    code="KNOWN",
                    name="Known product",
                    active=True,
                ),
            ]
        )
        record = sale("mixed-product-balance", "Cash")
        record["amount"] = "113.00"
        record["tenders"][0]["amount"] = "108.00"
        record["lines"] = [scenario_line("UNKNOWN")]
        await ingest(db, "POS", "mixed-product-balance", [record])

        result = await reconcile(db, DAY)

        assert result["exceptions"]["SKU_NOT_FOUND"] == 1
        assert result["exceptions"]["TRAN_OUT_BAL"] == 1
        assert result["exceptions"].get("TENDER_NOT_FOUND", 0) == 0

    run_with_db(scenario)


def test_tender_group_must_be_known():
    ok = ReferenceBody(
        category="Tender", code="V", name="Voucher", attributes={"tender_group": "Voucher"}
    )
    assert ok.attributes["tender_group"] == "Voucher"
    with pytest.raises(ValidationError):
        ReferenceBody(category="Tender", code="X", name="X", attributes={"tender_group": "Crypto"})
    # Other categories are unaffected.
    ReferenceBody(category="Item", code="I", name="I", attributes={"tender_group": "anything"})
