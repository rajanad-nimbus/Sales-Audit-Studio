"""Sales Auditors can inspect their assigned Store Day Error List."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from apps.cases.models import Case
from apps.cases.models import Exception as ExceptionRow
from apps.ingest.routes import router as ingest_router
from apps.security import authentication as auth
from apps.store_days.routes import router
from database import get_db
from fastapi import FastAPI
from models import Base, CanonicalTransaction, ExceptionTransaction, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_analyst_reads_only_assigned_store_day_errors_and_can_export_csv():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add_all(
                    [
                        StoreDay(
                            id=f"day-{store}",
                            store_id=store,
                            business_date="2026-10-01",
                            status="Closed",
                        )
                        for store in ("S1", "S2")
                    ]
                )
                db.add_all(
                    [
                        StoreDay(
                            id="day-S1-prior",
                            store_id="S1",
                            business_date="2026-09-30",
                            status="Open",
                        ),
                        StoreDay(
                            id="day-S1-outside-history",
                            store_id="S1",
                            business_date="2026-09-24",
                            status="Open",
                        ),
                    ]
                )
                for store in ("S1", "S2"):
                    case_id = f"case-{store}"
                    db.add(
                        Case(
                            id=case_id,
                            case_number=f"{store}-20261001-001",
                            case_type="Transaction Error",
                            business_date="2026-10-01",
                            store_id=store,
                            currency="USD",
                        )
                    )
                    db.add(
                        ExceptionRow(
                            id=f"error-{store}",
                            case_id=case_id,
                            exception_type="SKU_NOT_FOUND",
                            exception_family="Item",
                            source_system="POS",
                            detection_origin="Transaction Audit",
                            detection_rule_id="ITEM-001",
                            detection_rule_name="Unknown item",
                            exception_amount=Decimal("5.00"),
                            estimated_exposure=Decimal("5.00"),
                            severity="High",
                            confidence="High",
                            close_impact="Yes",
                            status="Open",
                            created_at=datetime(2026, 10, 1, tzinfo=UTC),
                        )
                    )
                event_time = datetime(2026, 10, 1, tzinfo=UTC)
                db.add(
                    CanonicalTransaction(
                        id="sale-S1",
                        source_lineage="pos-map-v1",
                        transaction_type="Sale",
                        signed_amount=Decimal("5.00"),
                        store_id="S1",
                        currency="USD",
                        business_date="2026-10-01",
                        channel_id="store",
                        transaction_date=event_time,
                        event_timestamp=event_time,
                        processing_timestamp=event_time,
                        settlement_date="2026-10-01",
                    )
                )
                db.add(ExceptionTransaction(exception_id="error-S1", transaction_id="sale-S1"))
                for transaction_id, transaction_type in (
                    ("sale-S2", "Sale"),
                    ("return-S2", "Return"),
                ):
                    db.add(
                        CanonicalTransaction(
                            id=transaction_id,
                            source_lineage="pos-map-v1",
                            transaction_type=transaction_type,
                            signed_amount=Decimal("5.00"),
                            store_id="S2",
                            currency="USD",
                            business_date="2026-10-01",
                            channel_id="store",
                            transaction_date=event_time,
                            event_timestamp=event_time,
                            processing_timestamp=event_time,
                            settlement_date="2026-10-01",
                        )
                    )
                    db.add(
                        ExceptionTransaction(exception_id="error-S2", transaction_id=transaction_id)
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
            app.include_router(ingest_router)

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
                listed = await client.get("/api/store-days/S1/2026-10-01/errors")
                error_history = await client.get(
                    "/api/store-days/S1/2026-10-01/error-history"
                )
                status_history = await client.get(
                    "/api/store-days/S1/2026-10-01/status-history"
                )
                cross_store = await client.get("/api/store-days/S2/2026-10-01/errors")
                cross_store_history = await client.get(
                    "/api/store-days/S2/2026-10-01/error-history"
                )
                cross_store_status_history = await client.get(
                    "/api/store-days/S2/2026-10-01/status-history"
                )
                export = await client.get(
                    "/api/store-days/S1/2026-10-01/errors", params={"format": "csv"}
                )
                reconciliation = await client.post(
                    "/api/reconcile/refresh-errors",
                    params={"business_date": "2026-10-01", "store_id": "S1"},
                )

                identity.update(role="analyst", store_scoped=False, stores=None)
                sales_auditor = await client.get("/api/store-days/S2/2026-10-01/errors")
                closed_day_reconciliation = await client.post(
                    "/api/reconcile/refresh-errors",
                    params={"business_date": "2026-10-01", "store_id": "S2"},
                )
                open_day_reconciliation = await client.post(
                    "/api/reconcile/refresh-errors",
                    params={"business_date": "2026-10-02", "store_id": "S1"},
                )

                identity.update(role="viewer")
                viewer = await client.get("/api/store-days/S1/2026-10-01/errors")

            async with sessions() as db:
                closed_status = await db.scalar(
                    select(StoreDay.status).where(StoreDay.id == "day-S2")
                )

            assert listed.status_code == 200
            assert error_history.status_code == 200
            assert error_history.json()["start_date"] == "2026-09-25"
            assert error_history.json()["items"] == [
                {"business_date": "2026-10-01", "code": "SKU_NOT_FOUND", "occurrences": 1}
            ]
            assert status_history.status_code == 200
            assert status_history.json()["start_date"] == "2026-09-25"
            assert [item["business_date"] for item in status_history.json()["items"]] == [
                "2026-09-30",
                "2026-10-01",
            ]
            assert status_history.json()["not_loaded_days"] == 1
            assert status_history.json()["partially_loaded_days"] == 0
            assert status_history.json()["items"][1]["data_status"] == "Fully Loaded"
            assert status_history.json()["not_audited_days"] == 2
            assert [item["id"] for item in listed.json()["items"]] == ["error-S1"]
            assert listed.json()["total"] == 1
            assert listed.json()["items"][0]["transaction_ids"] == ["sale-S1"]
            assert listed.json()["items"][0]["correctable_transaction_id"] == "sale-S1"
            assert cross_store.status_code == 403
            assert cross_store_history.status_code == 403
            assert cross_store_status_history.status_code == 403
            assert export.status_code == 200 and "SKU_NOT_FOUND" in export.text
            assert reconciliation.status_code == 200
            assert sales_auditor.status_code == 200
            assert [item["id"] for item in sales_auditor.json()["items"]] == ["error-S2"]
            assert sales_auditor.json()["items"][0]["transaction_ids"] == [
                "return-S2",
                "sale-S2",
            ]
            assert sales_auditor.json()["items"][0]["correctable_transaction_id"] is None
            assert closed_day_reconciliation.status_code == 200
            assert open_day_reconciliation.status_code == 409
            assert "after operational Store Day close" in open_day_reconciliation.json()["detail"]
            assert closed_status == "Closed"
            assert viewer.status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(run())
