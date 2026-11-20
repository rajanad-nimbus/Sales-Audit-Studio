"""Route-level safety and idempotency checks for manual CSV delivery."""

import asyncio
from datetime import UTC, datetime

import httpx
from apps.ingest import routes
from apps.security.authentication import current_user
from apps.system.models import SystemOption
from apps.system.options import BACKDATED_TRANSACTION_DAYS_KEY
from database import get_db
from fastapi import FastAPI
from models import Base, CanonicalTransaction, SourceRecord, SourceSetting
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

CSV = (
    "source_record_id,event_time,record_type,amount,store_id\n"
    "POS-100,2026-10-01T10:00:00Z,Sale,12.00,S1\n"
    "POS-101,2026-10-01T10:05:00Z,Sale,not-money,S1\n"
)


def test_manual_csv_preview_is_read_only_and_ingest_replay_is_idempotent(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(routes.router)

            async def get_test_db():
                async with Session() as db:
                    yield db

            async def test_identity():
                return {"user": "it-user", "role": "it"}

            app.dependency_overrides[get_db] = get_test_db
            app.dependency_overrides[current_user] = test_identity

            async def no_auto_audit(*_args, **_kwargs):
                return {"enabled": False, "runs": []}

            monkeypatch.setattr(routes.auto_audit, "reconcile_after_import", no_auto_audit)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                async with Session() as db:
                    db.add(
                        SourceSetting(
                            source_system="POS",
                            enabled=True,
                            manual_sync=True,
                            in_daily_batch=True,
                            require_day_close=False,
                        )
                    )
                    await db.commit()

                payload = {"source_system": "POS", "delivery_id": "manual-100", "csv_data": CSV}
                preview = await client.post("/api/ingest/csv/preview", json=payload)
                assert preview.status_code == 200, preview.text
                preview_body = preview.json()
                assert (preview_body["records_received"], preview_body["valid"], preview_body["quarantined"]) == (
                    2,
                    1,
                    1,
                )
                assert preview_body["errors"][0]["row"] == 3
                assert preview_body["stores"] == ["S1"]
                assert preview_body["business_dates"] == ["2026-10-01"]
                async with Session() as db:
                    assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 0
                    assert await db.scalar(select(func.count()).select_from(CanonicalTransaction)) == 0

                first = await client.post("/api/ingest/csv", json=payload)
                assert first.status_code == 200, first.text
                assert first.json()["received"] == 2
                assert first.json()["archived"] == 1
                assert first.json()["quarantined"] == 1
                assert first.json()["canonical_created"] == 1

                replay = await client.post("/api/ingest/csv", json=payload)
                assert replay.status_code == 200, replay.text
                assert replay.json()["received"] == 2
                assert replay.json()["archived"] == 0
                assert replay.json()["duplicates_skipped"] == 2
                assert replay.json()["canonical_created"] == 0
                async with Session() as db:
                    assert await db.scalar(select(func.count()).select_from(SourceRecord)) == 2
                    assert await db.scalar(select(func.count()).select_from(CanonicalTransaction)) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_csv_preview_and_ingest_enforce_role_and_source_manual_switch(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(routes.router)

            async def get_test_db():
                async with Session() as db:
                    yield db

            identity = {"user": "finance-user", "role": "finance"}

            async def test_identity():
                return identity

            app.dependency_overrides[get_db] = get_test_db
            app.dependency_overrides[current_user] = test_identity
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                payload = {
                    "source_system": "POS",
                    "delivery_id": "manual-denied",
                    "csv_data": "source_record_id,event_time,record_type,amount,store_id\n"
                    "POS-100,2026-10-01T10:00:00Z,Sale,12.00,S1",
                }
                denied_preview = await client.post("/api/ingest/csv/preview", json=payload)
                denied_ingest = await client.post("/api/ingest/csv", json=payload)
                assert denied_preview.status_code == denied_ingest.status_code == 403

                identity["role"] = "it"
                async with Session() as db:
                    db.add(
                        SourceSetting(
                            source_system="POS",
                            enabled=True,
                            manual_sync=False,
                            in_daily_batch=True,
                            require_day_close=False,
                        )
                    )
                    await db.commit()
                disabled_preview = await client.post("/api/ingest/csv/preview", json=payload)
                disabled_ingest = await client.post("/api/ingest/csv", json=payload)
                assert disabled_preview.status_code == disabled_ingest.status_code == 409
                assert "Manual sync is switched off" in disabled_preview.json()["detail"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_pos_csv_backdated_age_limit_accepts_boundary_and_quarantines_older_records(monkeypatch):
    from apps.ingest import service
    fixed_now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    monkeypatch.setattr(routes, "utcnow", lambda: fixed_now)
    monkeypatch.setattr(service, "utcnow", lambda: fixed_now)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            app = FastAPI()
            app.include_router(routes.router)

            async def get_test_db():
                async with Session() as db:
                    yield db

            async def test_identity():
                return {"user": "it-user", "role": "it"}

            app.dependency_overrides[get_db] = get_test_db
            app.dependency_overrides[current_user] = test_identity

            async def no_auto_audit(*_args, **_kwargs):
                return {"enabled": False, "runs": []}

            monkeypatch.setattr(routes.auto_audit, "reconcile_after_import", no_auto_audit)

            async with Session() as db:
                db.add(
                    SourceSetting(
                        source_system="POS",
                        enabled=True,
                        manual_sync=True,
                        in_daily_batch=True,
                        require_day_close=False,
                    )
                )
                db.add(
                    SystemOption(
                        key=BACKDATED_TRANSACTION_DAYS_KEY,
                        value="1",
                        updated_at=datetime.now(UTC),
                    )
                )
                await db.commit()

            payload = {
                "source_system": "POS",
                "delivery_id": "backdated-boundary",
                "csv_data": (
                    "source_record_id,event_time,record_type,amount,store_id\n"
                    "POS-TODAY,2026-11-29T10:00:00Z,Sale,12.00,S1\n"
                    "POS-YESTERDAY,2026-11-28T10:00:00Z,Sale,13.00,S1\n"
                    "POS-TOO-OLD,2026-11-27T10:00:00Z,Sale,14.00,S1\n"
                ),
            }

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                preview = await client.post("/api/ingest/csv/preview", json=payload)
                assert preview.status_code == 200, preview.text
                assert (preview.json()["valid"], preview.json()["quarantined"]) == (2, 1)
                assert "configured maximum backdated age is 1 days" in preview.json()["errors"][0]["reason"]

                result = await client.post("/api/ingest/csv", json=payload)
                assert result.status_code == 200, result.text
                assert result.json()["archived"] == 2
                assert result.json()["quarantined"] == 1
                assert result.json()["canonical_created"] == 2

            async with Session() as db:
                records = (await db.execute(select(SourceRecord))).scalars().all()
                assert len(records) == 3
                too_old = next(row for row in records if row.source_record_id == "POS-TOO-OLD")
                assert "configured maximum backdated age is 1 days" in too_old.quarantine_reason
                transaction_rows = (
                    await db.execute(
                        select(CanonicalTransaction, SourceRecord.source_record_id)
                        .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                    )
                ).all()
                assert {source_record_id for _, source_record_id in transaction_rows} == {
                    "POS-TODAY", "POS-YESTERDAY"
                }
        finally:
            await engine.dispose()

    asyncio.run(run())
