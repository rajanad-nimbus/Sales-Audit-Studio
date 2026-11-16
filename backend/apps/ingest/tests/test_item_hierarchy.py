"""Style -> SKU -> Barcode: sales are audited and recorded against the transaction-level SKU."""

import asyncio
import uuid

import pytest
from apps.controls.foundation.models import FoundationReference
from apps.controls.foundation.product_effectivity import (
    BARCODE,
    SKU,
    STYLE,
    item_check,
    item_role,
    not_sellable_reason,
    resolve_transaction_item,
)
from apps.controls.foundation.routes import ReferenceBody
from apps.ingest import reconciliation, service
from apps.ingest.shopify import adapter as sa
from apps.transactions.models import TransactionLine
from models import Base
from models import Exception as DBException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def product(code, level=None, tran=2, parent=None, active=True):
    attributes = {}
    if level is not None:
        attributes = {"item_level": level, "tran_level": tran}
        if parent:
            attributes["item_parent"] = parent
    return FoundationReference(
        id=str(uuid.uuid4()),
        category="Product",
        code=code,
        name=code,
        active=active,
        attributes=attributes,
    )


# A style T-100, its SKU T-100-M, and the SKU's barcode 0123456789012.
HIERARCHY = [
    ("T-100", 1, None),
    ("T-100-M", 2, "T-100"),
    ("0123456789012", 3, "T-100-M"),
]


def catalog(*rows):
    return {row.code: row for row in rows}


def full_catalog(**changes):
    return catalog(
        *(
            product(code, level, parent=parent, active=changes.get(code, True))
            for code, level, parent in HIERARCHY
        )
    )


def test_roles_follow_item_and_transaction_levels():
    assert item_role({"item_level": 1, "tran_level": 2}) == STYLE
    assert item_role({"item_level": 2, "tran_level": 2}) == SKU
    assert item_role({"item_level": 3, "tran_level": 2}) == BARCODE
    assert item_role({}) == SKU  # a flat catalog entry is a SKU
    assert item_role({"item_level": 1, "tran_level": 1}) == SKU


def test_barcode_resolves_to_its_sku_and_style_does_not():
    items = full_catalog()
    assert resolve_transaction_item(items, "T-100-M", DAY) == ("T-100-M", SKU)
    assert resolve_transaction_item(items, "0123456789012", DAY) == ("T-100-M", BARCODE)
    assert resolve_transaction_item(items, "T-100", DAY) == (None, STYLE)
    assert resolve_transaction_item(items, "NOPE", DAY) == (None, "")


def test_barcode_under_an_inactive_sku_does_not_resolve():
    items = full_catalog(**{"T-100-M": False})
    assert resolve_transaction_item(items, "0123456789012", DAY) == (None, BARCODE)
    assert "no active SKU" in item_check(items, "0123456789012", DAY)


def test_item_check_explains_each_failure():
    items = full_catalog()
    assert item_check(items, "T-100-M", DAY) is None
    assert item_check(items, "0123456789012", DAY) is None
    assert "style" in item_check(items, "T-100", DAY)
    assert item_check(items, "NOPE", DAY) == "Item is not in the item catalog"
    assert item_check(items, " ", DAY) == "No item code was sent"


def test_corrections_name_the_sku_to_choose_instead():
    items = full_catalog()
    assert not_sellable_reason(items["T-100-M"]) is None
    assert not_sellable_reason(items["T-100"]) == "T-100 is a style. Choose one of its SKUs."
    assert not_sellable_reason(items["0123456789012"]) == (
        "0123456789012 is a barcode. Choose its SKU T-100-M."
    )


def body(**attributes):
    return ReferenceBody(category="Product", code="X-1", name="X", attributes=attributes)


def test_catalog_accepts_and_normalizes_a_hierarchy():
    assert body(item_level="3", tran_level="2", item_parent=" SKU-1 ").attributes == {
        "item_level": 3,
        "tran_level": 2,
        "item_parent": "SKU-1",
    }
    assert body(item_level=1, tran_level=2).attributes == {"item_level": 1, "tran_level": 2}
    assert body().attributes == {}


@pytest.mark.parametrize(
    "attributes",
    [
        {"item_level": 2},
        {"item_level": 4, "tran_level": 2, "item_parent": "P"},
        {"item_level": "two", "tran_level": 2},
        {"item_level": 2, "tran_level": 2},
        {"item_level": 2, "tran_level": 2, "item_parent": "X-1"},
        {"item_parent": "P"},
    ],
)
def test_catalog_rejects_an_incomplete_hierarchy(attributes):
    with pytest.raises(ValidationError):
        body(**attributes)


def sale(order_id, sku):
    return sa.normalize_order(
        {
            "id": order_id,
            "created_at": f"{DAY}T10:00:00Z",
            "financial_status": "paid",
            "currency": "USD",
            "payment_gateway_names": ["manual"],
            "total_price": "110.00",
            "line_items": [
                {"title": sku, "price": "100.00", "quantity": 1, "taxable": True, "sku": sku}
            ],
            "tax_lines": [{"title": "Sales tax", "rate": 0.1, "price": "10.00"}],
        },
        "S1",
    )


def audit(code, **changes):
    """Audit one sale of `code`; return the unknown-item errors and the stored line."""

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(full_catalog(**changes).values())
                await service.ingest(db, "Shopify", "d1", [sale(1, code)])
                await reconciliation.reconcile(db)
                errors = (
                    (
                        await db.execute(
                            select(DBException.exception_type).where(
                                DBException.exception_type == "SKU_NOT_FOUND"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                line = (await db.execute(select(TransactionLine))).scalar_one()
                return errors, line.item_code, line.source_attributes or {}
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_sale_of_a_barcode_is_recorded_against_its_sku():
    errors, item_code, attributes = audit("0123456789012")
    assert errors == []
    assert item_code == "T-100-M"
    assert attributes["mapped_from_barcode"] == "0123456789012"


def test_sale_of_a_sku_passes_unchanged():
    errors, item_code, attributes = audit("T-100-M")
    assert errors == []
    assert item_code == "T-100-M"
    assert "mapped_from_barcode" not in attributes


def test_sale_of_a_style_is_flagged():
    errors, item_code, _ = audit("T-100")
    assert errors == ["SKU_NOT_FOUND"]
    assert item_code == "T-100"


def test_barcode_whose_sku_is_inactive_is_flagged_and_left_as_sold():
    errors, item_code, attributes = audit("0123456789012", **{"T-100-M": False})
    assert errors == ["SKU_NOT_FOUND"]
    assert item_code == "0123456789012"
    assert "mapped_from_barcode" not in attributes


def test_changing_a_sku_invalidates_days_that_sold_its_barcode():
    """Activating a SKU must send days holding its barcode lines back for re-totaling."""
    from apps.store_days.freshness import invalidate_product_days
    from apps.store_days.models import StoreDay

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(full_catalog(**{"T-100-M": False}).values())
                await service.ingest(db, "Shopify", "d1", [sale(1, "0123456789012")])
                await reconciliation.reconcile(db)
                day = StoreDay(
                    id=str(uuid.uuid4()), store_id="S1", business_date=DAY, audit_version=1
                )
                other = StoreDay(
                    id=str(uuid.uuid4()), store_id="S2", business_date=DAY, audit_version=1
                )
                db.add_all([day, other])
                await db.flush()
                await invalidate_product_days(db, {"T-100-M"}, "tester")
                return day.totals_stale, other.totals_stale
        finally:
            await engine.dispose()

    assert asyncio.run(go()) == (True, False)
