"""Item and tender summary report scenarios, including signed returns and assigned store scope."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from apps.security import authentication as auth
from apps.transactions.item_summary import router as item_router
from apps.transactions.models import CanonicalTransaction, TransactionLine, TransactionTender
from apps.transactions.tender_summary import router as tender_router
from database import get_db
from fastapi import FastAPI
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_item_and_tender_reports_handle_returns_filters_exports_and_scope():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            stamp = datetime(2026, 10, 1, 10, tzinfo=UTC)
            async with sessions() as db:
                for tx_id, store, kind, amount, currency, status in (
                    ("sale", "S1", "Sale", "12.00", "USD", "Matched"),
                    ("return", "S1", "Return", "-2.00", "USD", "Matched"),
                    ("other-store", "S2", "Sale", "99.00", "USD", "Matched"),
                    ("eur-sale", "S1", "Sale", "7.00", "EUR", "Matched"),
                    ("unmatched", "S1", "Sale", "500.00", "USD", "Unmatched"),
                    ("exception", "S1", "Sale", "300.00", "USD", "Exception"),
                ):
                    db.add(
                        CanonicalTransaction(
                            id=tx_id,
                            business_date="2026-10-01",
                            transaction_date=stamp,
                            event_timestamp=stamp,
                            processing_timestamp=stamp,
                            settlement_date="2026-10-01",
                            transaction_type=kind,
                            source_lineage="test-pos",
                            signed_amount=Decimal(amount),
                            currency=currency,
                            store_id=store,
                            register_id="R1",
                            channel_id="Store",
                            reconciliation_status=status,
                            detail_status="Balanced",
                        )
                    )
                await db.flush()
                db.add_all(
                    [
                        TransactionLine(
                            id="l-sale",
                            transaction_id="sale",
                            line_no=1,
                            item_code="SKU-1",
                            description="Tea",
                            quantity=Decimal("2"),
                            unit_price=Decimal("6"),
                            gross_amount=Decimal("12"),
                            tax_amount=Decimal("1"),
                            source_attributes={"item_type": "ITEM"},
                        ),
                        TransactionLine(
                            id="l-return",
                            transaction_id="return",
                            line_no=1,
                            item_code="SKU-1",
                            description="Tea",
                            quantity=Decimal("-1"),
                            unit_price=Decimal("2"),
                            gross_amount=Decimal("-2"),
                            tax_amount=Decimal("-.20"),
                            source_attributes={"item_type": "ITEM"},
                        ),
                        TransactionLine(
                            id="l-other",
                            transaction_id="other-store",
                            line_no=1,
                            item_code="SKU-1",
                            description="Tea",
                            quantity=Decimal("5"),
                            unit_price=Decimal("19.8"),
                            gross_amount=Decimal("99"),
                            tax_amount=Decimal("9"),
                            source_attributes={"item_type": "ITEM"},
                        ),
                        TransactionLine(
                            id="l-eur",
                            transaction_id="eur-sale",
                            line_no=1,
                            item_code="SKU-2",
                            description="Coffee",
                            quantity=Decimal("1"),
                            unit_price=Decimal("7"),
                            gross_amount=Decimal("7"),
                            tax_amount=Decimal(".70"),
                            source_attributes={"item_type": "FOOD"},
                        ),
                        TransactionLine(
                            id="l-unmatched",
                            transaction_id="unmatched",
                            line_no=1,
                            item_code="SKU-1",
                            description="Tea",
                            quantity=Decimal("10"),
                            unit_price=Decimal("50"),
                            gross_amount=Decimal("500"),
                            tax_amount=Decimal("50"),
                            source_attributes={"item_type": "ITEM"},
                        ),
                        TransactionLine(
                            id="l-exception",
                            transaction_id="exception",
                            line_no=1,
                            item_code="SKU-1",
                            description="Tea",
                            quantity=Decimal("6"),
                            unit_price=Decimal("50"),
                            gross_amount=Decimal("300"),
                            tax_amount=Decimal("30"),
                            source_attributes={"item_type": "ITEM"},
                        ),
                        TransactionTender(
                            id="t-sale",
                            transaction_id="sale",
                            tender_type="Cash",
                            amount=Decimal("12"),
                        ),
                        TransactionTender(
                            id="t-return",
                            transaction_id="return",
                            tender_type="Cash",
                            amount=Decimal("-2"),
                        ),
                        TransactionTender(
                            id="t-other",
                            transaction_id="other-store",
                            tender_type="Cash",
                            amount=Decimal("99"),
                        ),
                        TransactionTender(
                            id="t-eur",
                            transaction_id="eur-sale",
                            tender_type="Card",
                            amount=Decimal("7"),
                        ),
                        TransactionTender(
                            id="t-unmatched",
                            transaction_id="unmatched",
                            tender_type="Cash",
                            amount=Decimal("500"),
                        ),
                        TransactionTender(
                            id="t-exception",
                            transaction_id="exception",
                            tender_type="Cash",
                            amount=Decimal("300"),
                        ),
                    ]
                )
                await db.commit()

            identity = {
                "user": "auditor@example.test",
                "role": "analyst",
                "store_scoped": True,
                "stores": ["S1"],
            }
            app = FastAPI()
            app.include_router(item_router)
            app.include_router(tender_router)

            async def current_identity():
                return identity

            async def database():
                async with sessions() as db:
                    yield db

            app.dependency_overrides[auth.current_user] = current_identity
            app.dependency_overrides[get_db] = database
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                items = await client.get(
                    "/api/item-summary",
                    params={
                        "store_id": "S1",
                        "date_from": "2026-10-01",
                        "date_to": "2026-10-01",
                        "q": "Tea",
                    },
                )
                item_type = await client.get("/api/item-summary", params={"item_type": "FOOD"})
                item_csv = await client.get(
                    "/api/item-summary", params={"store_id": "S1", "format": "csv"}
                )
                item_outside_scope = await client.get(
                    "/api/item-summary", params={"store_id": "S2"}
                )
                tenders = await client.get(
                    "/api/tender-summary",
                    params={
                        "store_id": "S1",
                        "date_from": "2026-10-01",
                        "date_to": "2026-10-01",
                        "q": "Cash",
                    },
                )
                unmatched_items = await client.get("/api/item-summary", params={"store_id": "S1", "status": "Unmatched"})
                exception_tenders = await client.get("/api/tender-summary", params={"store_id": "S1", "status": "Exception"})
                tender_csv = await client.get(
                    "/api/tender-summary", params={"store_id": "S1", "format": "csv"}
                )
                tender_outside_scope = await client.get(
                    "/api/tender-summary", params={"store_id": "S2"}
                )
                invalid_dates = await client.get(
                    "/api/item-summary", params={"date_from": "2026-10-02", "date_to": "2026-10-01"}
                )

            assert items.status_code == 200
            item_rows = items.json()["items"]
            assert {row["reconciliation_status"] for row in item_rows} == {"Matched", "Unmatched", "Exception"}
            item = next(row for row in item_rows if row["reconciliation_status"] == "Matched")
            assert item["item_code"] == "SKU-1" and item["transaction_count"] == 2
            assert Decimal(str(item["sold_quantity"])) == Decimal("2.000")
            assert Decimal(str(item["returned_quantity"])) == Decimal("1.000")
            assert Decimal(str(item["net_quantity"])) == Decimal("1.000")
            assert Decimal(str(item["returned_amount"])) == Decimal("2.00")
            assert Decimal(str(item["net_sales"])) == Decimal("10.00")
            assert Decimal(str(item["sold_amount"])) == Decimal("12.00")
            assert "500.00" in item_csv.text and "300.00" in item_csv.text
            assert Decimal(str(item["net_tax"])) == Decimal("0.80")
            assert {row["currency"] for row in items.json()["totals_by_currency"]} == {"USD"}
            assert item_type.json()["items"][0]["item_code"] == "SKU-2"
            assert "SKU-1" in item_csv.text and "SKU-2" in item_csv.text
            assert "other-store" not in item_csv.text and "99.00" not in item_csv.text
            assert item_outside_scope.status_code == 200
            assert item_outside_scope.json()["items"] == []

            assert tenders.status_code == 200
            tender_rows = tenders.json()["items"]
            assert {row["reconciliation_status"] for row in tender_rows} == {"Matched", "Unmatched", "Exception"}
            tender = next(row for row in tender_rows if row["reconciliation_status"] == "Matched")
            assert tender["tender_type"] == "Cash" and tender["transaction_count"] == 2
            assert Decimal(str(tender["received_amount"])) == Decimal("12.00")
            assert Decimal(str(tender["refunded_amount"])) == Decimal("2.00")
            assert Decimal(str(tender["net_amount"])) == Decimal("10.00")
            assert tender["transaction_count"] == 2
            assert unmatched_items.json()["items"][0]["reconciliation_status"] == "Unmatched"
            assert exception_tenders.json()["items"][0]["reconciliation_status"] == "Exception"
            assert "Cash" in tender_csv.text and "99.00" not in tender_csv.text
            assert tender_outside_scope.status_code == 200
            assert tender_outside_scope.json()["items"] == []
            assert invalid_dates.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())
