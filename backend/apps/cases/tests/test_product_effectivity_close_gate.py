"""A Product added after a sale needs approved validity dates before case closure."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.cases.corrected_detail_review import require_current_product_totals
from apps.controls.foundation.models import FoundationReference
from apps.store_days.models import AuditTotal, StoreDay
from apps.transactions.models import TransactionLine
from fastapi import HTTPException
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def test_late_product_requires_validity_dates_and_fresh_store_day_totals():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(
                            id="day",
                            store_id="S1",
                            business_date="2026-10-01",
                            status="Auditing",
                            audit_version=1,
                            totals_stale=False,
                        ),
                        AuditTotal(
                            id="total",
                            store_day_id="day",
                            audit_version=1,
                            total_name="Sales",
                            calculated_amount=Decimal("10.00"),
                            currency="USD",
                            created_at=datetime(2026, 10, 4, tzinfo=UTC),
                        ),
                        TransactionLine(
                            id="line",
                            transaction_id="tx",
                            business_date="2026-10-01",
                            line_no=1,
                            item_code="SKU-LATE",
                            quantity=1,
                            unit_price=10,
                            gross_amount=10,
                        ),
                        FoundationReference(
                            id="product",
                            category="Item",
                            code="SKU-LATE",
                            name="Late Product",
                            active=True,
                            updated_at=datetime(2026, 10, 2, tzinfo=UTC),
                        ),
                    ]
                )
                await db.flush()
                case = SimpleNamespace(store_id="S1", business_date="2026-10-01")
                with pytest.raises(HTTPException, match="record approved effective dates"):
                    await require_current_product_totals(db, case, ["tx"])

                product = await db.get(FoundationReference, "product")
                product.attributes = {"effective_from": "2026-10-01"}
                product.updated_at = datetime(2026, 10, 2, tzinfo=UTC)
                result = await require_current_product_totals(db, case, ["tx"])
                assert result["product_codes_checked"] == ["SKU-LATE"]
                assert result["store_day_audit_version"] == 1

                product.attributes = {"effective_from": "2026-10-02"}
                product.updated_at = datetime(2026, 10, 2, tzinfo=UTC)
                with pytest.raises(HTTPException, match="not recorded as valid"):
                    await require_current_product_totals(db, case, ["tx"])
        finally:
            await engine.dispose()

    asyncio.run(run())
