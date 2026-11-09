"""Cashier/register summaries are available only within a Sales Auditor's portfolio."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from apps.cash.models import CashControl
from apps.security import authentication as auth
from apps.transactions.models import CanonicalTransaction, TransactionTender
from apps.transactions.register_summary import router
from apps.transactions.tender_summary import router as tender_router
from database import get_db
from fastapi import FastAPI
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_analyst_summary_groups_and_csv_obey_assigned_store_scope():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            stamp = datetime(2026, 10, 1, 10, tzinfo=UTC)
            async with sessions() as db:
                db.add_all(
                    [
                        CanonicalTransaction(
                            id="s1-t1",
                            business_date="2026-10-01",
                            transaction_date=stamp,
                            event_timestamp=stamp,
                            processing_timestamp=stamp,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="test-pos",
                            signed_amount=Decimal("12.00"),
                            currency="USD",
                            store_id="S1",
                            register_id="R1",
                            cashier_id="C1",
                            channel_id="Store",
                            reconciliation_status="Matched",
                            detail_status="Balanced",
                        ),
                        CanonicalTransaction(
                            id="s1-return",
                            business_date="2026-10-01",
                            transaction_date=stamp,
                            event_timestamp=stamp,
                            processing_timestamp=stamp,
                            settlement_date="2026-10-01",
                            transaction_type="Return",
                            source_lineage="test-pos",
                            signed_amount=Decimal("-2.00"),
                            currency="USD",
                            store_id="S1",
                            register_id="R1",
                            cashier_id="C1",
                            channel_id="Store",
                            reconciliation_status="Matched",
                            detail_status="Balanced",
                        ),
                        CanonicalTransaction(
                            id="s2-t1",
                            business_date="2026-10-01",
                            transaction_date=stamp,
                            event_timestamp=stamp,
                            processing_timestamp=stamp,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="test-pos",
                            signed_amount=Decimal("99.00"),
                            currency="USD",
                            store_id="S2",
                            register_id="R2",
                            cashier_id="C2",
                            channel_id="Store",
                            reconciliation_status="Matched",
                            detail_status="Balanced",
                        ),
                    ]
                )
                db.add_all(
                    [
                        CashControl(
                            id="cash-control-s1",
                            store_id="S1",
                            business_date="2026-10-01",
                            register_id="R1",
                            cashier_id="C1",
                            tender_type="Cash",
                            declared_by="finance.user",
                            expected_amount=Decimal("9.00"),
                            declared_cash=Decimal("12.00"),
                            variance_amount=Decimal("-3.00"),
                            status="Over/Short",
                        ),
                        TransactionTender(
                            id="tender-sale",
                            transaction_id="s1-t1",
                            tender_type="Cash",
                            amount=Decimal("12.00"),
                        ),
                        TransactionTender(
                            id="tender-return",
                            transaction_id="s1-return",
                            tender_type="Cash",
                            amount=Decimal("-2.00"),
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
            app.include_router(router)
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
                register = await client.get(
                    "/api/register-summary",
                    params={"store_id": "S1", "business_date": "2026-10-01"},
                )
                cashier = await client.get(
                    "/api/register-summary",
                    params={
                        "store_id": "S1",
                        "business_date": "2026-10-01",
                        "group_by": "cashier",
                    },
                )
                tender = await client.get(
                    "/api/tender-summary",
                    params={"store_id": "S1", "date_from": "2026-10-01", "date_to": "2026-10-01"},
                )
                export = await client.get(
                    "/api/register-summary",
                    params={"store_id": "S1", "business_date": "2026-10-01", "format": "csv"},
                )
                cross_store = await client.get(
                    "/api/register-summary",
                    params={"store_id": "S2", "business_date": "2026-10-01"},
                )

            assert register.status_code == cashier.status_code == export.status_code == 200
            assert register.json()["items"][0]["dimension"] == "R1"
            assert Decimal(str(register.json()["items"][0]["sales_amount"])) == Decimal("12.00")
            assert Decimal(str(register.json()["items"][0]["return_amount"])) == Decimal("2.00")
            assert Decimal(str(register.json()["items"][0]["over_amount"])) == Decimal("3.00")
            assert cashier.json()["items"][0]["dimension"] == "C1"
            assert tender.status_code == 200
            tender_item = tender.json()["items"][0]
            assert tender_item["tender_type"] == "Cash"
            assert Decimal(str(tender_item["refunded_amount"])) == Decimal("2.00")
            assert Decimal(str(tender_item["net_amount"])) == Decimal("10.00")
            assert "R1" in export.text and "R2" not in export.text
            assert cross_store.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())
