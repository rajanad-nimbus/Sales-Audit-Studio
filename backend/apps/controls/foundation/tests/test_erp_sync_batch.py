"""Foundation master records are changed through the reviewed ERP sync batch."""

import asyncio

import httpx
from apps.controls.foundation.routes import router as foundation_router
from apps.jobs.models import AuditJob
from apps.security.authentication import current_user
from apps.system.models import SystemOption
from apps.system.options import AUDIT_PIPELINE_KEY
from database import get_db
from fastapi import FastAPI
from model_base import utcnow
from models import Base, CanonicalTransaction, FoundationReference, StoreDay, TransactionLine
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_product_and_store_rows_apply_as_one_reviewed_erp_batch_and_invalidate_days(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        now = utcnow()
        async with Session() as db:
            db.add_all(
                [
                    SystemOption(
                        key=AUDIT_PIPELINE_KEY, value="jobs", updated_by="test", updated_at=now
                    ),
                    StoreDay(
                        id="product-day", store_id="S1", business_date="2026-10-01", audit_version=1
                    ),
                    StoreDay(
                        id="closed-product-day",
                        store_id="S2",
                        business_date="2026-10-01",
                        status="Closed",
                        audit_version=1,
                    ),
                    StoreDay(
                        id="store-day", store_id="S9", business_date="2026-10-01", audit_version=1
                    ),
                    CanonicalTransaction(
                        id="transaction",
                        business_date="2026-10-01",
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="POS",
                        signed_amount=12,
                        store_id="S1",
                        channel_id="Store",
                    ),
                    TransactionLine(
                        id="line",
                        transaction_id="transaction",
                        line_no=1,
                        item_code="SKU-NEW",
                        quantity=1,
                        unit_price=12,
                        gross_amount=12,
                    ),
                    CanonicalTransaction(
                        id="closed-transaction",
                        business_date="2026-10-01",
                        transaction_date=now,
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="POS",
                        signed_amount=12,
                        store_id="S2",
                        channel_id="Store",
                    ),
                    TransactionLine(
                        id="closed-line",
                        transaction_id="closed-transaction",
                        line_no=1,
                        item_code="SKU-NEW",
                        quantity=1,
                        unit_price=12,
                        gross_amount=12,
                    ),
                ]
            )
            await db.commit()

        app = FastAPI()
        app.include_router(foundation_router)

        async def database():
            async with Session() as db:
                yield db

        async def identity():
            return {"user": "finance.user", "role": "finance"}

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[current_user] = identity
        csv_text = (
            "category,code,name,active,attr_effective_from,attributes_json\r\n"
            "Product,SKU-NEW,New product,true,2026-10-01,{}\r\n"
            'Store,S9,North store,true,,{"location_traits":["North"]}\r\n'
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            direct_create = await client.post(
                "/api/foundation",
                json={"category": "Product", "code": "SKU-DIRECT", "name": "Direct write"},
            )
            direct_update = await client.put(
                "/api/foundation/product-ref",
                json={"category": "Product", "code": "SKU-NEW", "name": "Direct edit"},
            )
            assert direct_create.status_code == 405
            assert direct_update.status_code == 405
            assert "ERP-owned" in direct_create.json()["detail"]
            assert "reviewed sync batch" in direct_update.json()["detail"]
            preview_response = await client.post(
                "/api/foundation/import/preview",
                json={
                    "csv_text": csv_text,
                    "categories": ["Product", "Store"],
                    "file_name": "erp-foundation.csv",
                    "process_name": "Nightly ERP sync",
                },
            )
            assert preview_response.status_code == 200, preview_response.text
            preview = preview_response.json()
            assert preview["valid"] is True
            product_row = next(row for row in preview["rows"] if row["category"] == "Product")
            assert product_row["attributes"] == {
                "effective_from": "2026-10-01",
                "source": "ERP",
            }
            applied = await client.post(
                "/api/foundation/import",
                json={
                    "csv_text": csv_text,
                    "categories": ["Product", "Store"],
                    "file_name": "erp-foundation.csv",
                    "process_name": "Nightly ERP sync",
                    "preview_token": preview["preview_token"],
                    "run_id": preview["run_id"],
                },
            )
            assert applied.status_code == 200, applied.text
            result = applied.json()
            assert {
                key: result[key]
                for key in ("created", "updated", "unchanged", "affected_store_days")
            } == {
                "created": 2,
                "updated": 0,
                "unchanged": 0,
                "affected_store_days": 2,
            }
            assert result["audit_handoff"]["enabled"] is True
            assert result["audit_handoff"]["pipeline"] == "jobs"
            assert result["audit_handoff"]["settle_jobs_enqueued"] == 1
            assert result["audit_handoff"]["audit_jobs_enqueued"] == 1

        async with Session() as db:
            references = (await db.execute(select(FoundationReference))).scalars().all()
            assert {(row.category, row.code, row.name) for row in references} == {
                ("Product", "SKU-NEW", "New product"),
                ("Store", "S9", "North store"),
            }
            product_day = await db.get(StoreDay, "product-day")
            closed_product_day = await db.get(StoreDay, "closed-product-day")
            store_day = await db.get(StoreDay, "store-day")
            assert product_day.totals_stale is True
            assert closed_product_day.totals_stale is True
            assert store_day.totals_stale is True
            jobs = (await db.execute(select(AuditJob).order_by(AuditJob.store_id))).scalars().all()
            assert [(job.kind, job.store_id, job.status) for job in jobs] == [
                ("settle", "S1", "Pending"),
                ("audit", "S2", "Pending"),
            ]

        from apps.ingest import auto_audit

        async def fail_handoff(*_args, **_kwargs):
            raise RuntimeError("queue unavailable")

        monkeypatch.setattr(auto_audit, "reconcile_after_import", fail_handoff)
        revised_csv = (
            "category,code,name,active,attr_effective_from,attributes_json\r\n"
            "Product,SKU-NEW,Updated product,true,2026-10-01,{}\r\n"
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            revised_preview_response = await client.post(
                "/api/foundation/import/preview",
                json={
                    "csv_text": revised_csv,
                    "categories": ["Product"],
                    "file_name": "erp-foundation-update.csv",
                    "process_name": "Product correction sync",
                },
            )
            revised_preview = revised_preview_response.json()
            revised_apply = await client.post(
                "/api/foundation/import",
                json={
                    "csv_text": revised_csv,
                    "categories": ["Product"],
                    "file_name": "erp-foundation-update.csv",
                    "process_name": "Product correction sync",
                    "preview_token": revised_preview["preview_token"],
                    "run_id": revised_preview["run_id"],
                },
            )
            assert revised_apply.status_code == 200
            assert revised_apply.json()["audit_handoff"]["error"] == (
                "Audit follow-up could not be scheduled. Review affected Store Days manually."
            )

        async with Session() as db:
            product = await db.scalar(
                select(FoundationReference).where(
                    FoundationReference.category == "Product",
                    FoundationReference.code == "SKU-NEW",
                )
            )
            assert product is not None and product.name == "Updated product"
        await engine.dispose()

    asyncio.run(run())
