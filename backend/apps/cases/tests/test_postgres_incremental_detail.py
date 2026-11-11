"""Concurrent Finance review and incremental findings against PostgreSQL."""

import asyncio
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.cases.corrected_detail_review import create_incremental_detail_cases
from apps.cases.models import Case
from models import Base, CanonicalTransaction
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


def stored_transaction(transaction_id: str, store_id: str = "S1"):
    timestamp = datetime(2026, 10, 1, 10, tzinfo=UTC)
    return CanonicalTransaction(
        id=transaction_id,
        business_date="2026-10-01",
        transaction_date=timestamp,
        event_timestamp=timestamp,
        processing_timestamp=timestamp,
        settlement_date="2026-10-01",
        transaction_type="Sale",
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10"),
        store_id=store_id,
        channel_id="POS",
    )


def test_incremental_finding_waits_for_finance_case_review():
    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(
                POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}}
            )
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            first = ("TRAN_OUT_BAL", "S1", "2026-10-01", Decimal("10"), ["first"], "USD")
            second = ("TRAN_OUT_BAL", "S1", "2026-10-01", Decimal("20"), ["second"], "USD")
            async with sessions() as db:
                db.add_all([stored_transaction("first"), stored_transaction("second")])
                await db.flush()
                await create_incremental_detail_cases(db, [first])
                await db.commit()
                case_id = (await db.execute(select(Case.id))).scalar_one()
            async with sessions() as finance, sessions() as audit:
                case = (await finance.execute(select(Case).where(Case.id == case_id).with_for_update())).scalar_one()
                case.total_exception_amount = Decimal("15")
                await finance.flush()
                task = asyncio.create_task(create_incremental_detail_cases(audit, [second]))
                await asyncio.sleep(0.2)
                assert not task.done(), "audit update should wait for Finance's case lock"
                await finance.commit()
                await asyncio.wait_for(task, timeout=5)
                await audit.commit()
            async with sessions() as db:
                cases = (await db.execute(select(Case))).scalars().all()
                assert sum(case.total_exception_amount for case in cases) == Decimal("35")
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())


def test_postgres_override_applies_only_to_linked_receipts_before_approval():
    from datetime import UTC, datetime

    from apps.cases.corrected_detail_review import raise_new_detail_findings
    from apps.cases.models import Exception as AuditException
    from apps.ingest import service
    from integrations.ontology.nimbus import audit
    from models import CanonicalTransaction, FoundationReference

    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(FoundationReference(id="item", category="Item", code="KNOWN", name="Known", active=True))
                await service.ingest(db, "POS", "pos", [{
                    "source_record_id": "later", "record_type": "Sale", "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1", "amount": "10", "currency": "USD",
                    "lines": [{"item_code": "UNKNOWN", "quantity": "1", "unit_price": "10", "gross_amount": "10"}],
                    "tenders": [{"tender_type": "Cash", "amount": "10"}],
                }])
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                db.add(stored_transaction("earlier"))
                await db.flush()
                await create_incremental_detail_cases(db, [
                    ("SKU_NOT_FOUND", "S1", "2026-10-01", Decimal("10"), ["earlier"], "USD")
                ])
                exception = (await db.execute(select(AuditException))).scalar_one()
                exception.status = "Overridden"
                exception.override_approved_at = datetime.now(UTC)
                await db.flush()
                audit(db, "CASE_UPDATED", exception.case_id, "Case", exception.case_id,
                      "A later receipt was linked", actor="reconciliation-engine",
                      after={"transaction_ids": [transaction.id]})
                await db.flush()
                findings, _ = await raise_new_detail_findings(db, [transaction])
                assert findings["SKU_NOT_FOUND"] == 1
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())


def test_postgres_detail_recheck_batches_large_discount_scope(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from apps.cases import corrected_detail_review

    monkeypatch.setattr(corrected_detail_review, "run_detail_rules", AsyncMock())
    monkeypatch.setattr(corrected_detail_review, "run_configured_transaction_rules", AsyncMock())

    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            transactions = [SimpleNamespace(id=str(index), detail_status="Balanced", store_id="S1",
                                            business_date="2026-10-01") for index in range(33000)]
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                assert await corrected_detail_review.raise_new_detail_findings(db, transactions) == ({}, 0)
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())


def test_postgres_rechecks_large_group_with_real_findings_idempotently():
    from apps.cases.corrected_detail_review import raise_new_detail_findings
    from apps.cases.models import Exception as AuditException
    from apps.ingest import service
    from models import CanonicalTransaction, FoundationReference
    from sqlalchemy import event

    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(FoundationReference(id="item", category="Item", code="KNOWN", name="Known", active=True))
                sales = [{
                    "source_record_id": f"sale-{index}", "record_type": "Sale",
                    "event_time": "2026-10-01T10:00:00Z", "store_id": "S1", "amount": "10", "currency": "USD",
                    "lines": [{"item_code": "UNKNOWN", "quantity": "1", "unit_price": "10", "gross_amount": "10"}],
                    "tenders": [{"tender_type": "Cash", "amount": "10"}],
                } for index in range(401)]
                await service.ingest(db, "POS", "pos", sales)
                transactions = (await db.execute(select(CanonicalTransaction))).scalars().all()
                statements = []
                def record(_conn, _cursor, statement, _params, _context, _many):
                    if statement.lstrip().upper().startswith("SELECT"):
                        statements.append(statement)
                event.listen(engine.sync_engine, "before_cursor_execute", record)
                try:
                    first, _ = await raise_new_detail_findings(db, transactions)
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", record)
                assert first["SKU_NOT_FOUND"] == 401
                assert len(statements) < 80
                await db.flush()
                statements.clear()
                event.listen(engine.sync_engine, "before_cursor_execute", record)
                try:
                    second, _ = await raise_new_detail_findings(db, transactions)
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", record)
                assert second == {}
                assert len(statements) < 80
                assert len((await db.execute(select(AuditException).where(
                    AuditException.exception_type == "SKU_NOT_FOUND"
                ))).scalars().all()) == 1
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())


def test_postgres_refresh_distinguishes_overridden_open_and_new_findings():
    from datetime import UTC, datetime, timedelta

    from apps.cases.corrected_detail_review import raise_new_detail_findings
    from apps.cases.models import Exception as AuditException
    from apps.corrections.models import TransactionAdjustment
    from apps.ingest import service
    from models import CanonicalTransaction, FoundationReference

    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(FoundationReference(id="item", category="Item", code="KNOWN", name="Known", active=True))
                sales = [{
                    "source_record_id": f"sale-{index}", "record_type": "Sale",
                    "event_time": "2026-10-01T10:00:00Z", "store_id": "S1", "amount": "10", "currency": "USD",
                    "lines": [{"item_code": "UNKNOWN", "quantity": "1", "unit_price": "10", "gross_amount": "10"}],
                    "tenders": [{"tender_type": "Cash", "amount": "10"}],
                } for index in range(3)]
                await service.ingest(db, "POS", "pos", sales)
                transactions = (await db.execute(select(CanonicalTransaction).order_by(CanonicalTransaction.id))).scalars().all()
                overridden, already_open, newly_found = transactions
                def finding(transaction):
                    return ("SKU_NOT_FOUND", "S1", "2026-10-01", Decimal("10"), [transaction.id], "USD")
                await create_incremental_detail_cases(db, [finding(overridden)])
                await db.flush()
                exception = (await db.execute(select(AuditException))).scalar_one()
                exception.status = "Overridden"
                exception.override_approved_at = datetime.now(UTC)
                (await db.get(Case, exception.case_id)).status = "Closed"
                await db.flush()
                await create_incremental_detail_cases(db, [finding(already_open)])
                await db.flush()
                result, _ = await raise_new_detail_findings(db, transactions)
                assert result == {"SKU_NOT_FOUND": 1}
                assert overridden.reconciliation_status != "Exception"
                assert already_open.reconciliation_status == "Exception"
                assert newly_found.reconciliation_status == "Exception"
                await db.flush()
                assert len((await db.execute(select(AuditException).where(
                    AuditException.exception_type == "SKU_NOT_FOUND"
                ))).scalars().all()) == 3
                result, _ = await raise_new_detail_findings(db, transactions)
                assert result == {}
                db.add(TransactionAdjustment(
                    id=str(uuid.uuid4()), transaction_id=overridden.id,
                    adjustment_type="ItemLine", proposed_values={}, rationale="Rejected correction",
                    status="Rejected", proposed_by="preparer", reviewed_by="reviewer",
                    reviewed_at=exception.override_approved_at + timedelta(seconds=1),
                ))
                await db.flush()
                result, _ = await raise_new_detail_findings(db, transactions)
                assert result == {}
                assert overridden.reconciliation_status != "Exception"
                db.add(TransactionAdjustment(
                    id=str(uuid.uuid4()), transaction_id=overridden.id,
                    adjustment_type="ItemLine", proposed_values={}, rationale="Later correction",
                    status="Approved", proposed_by="preparer", reviewed_by="reviewer",
                    reviewed_at=exception.override_approved_at + timedelta(seconds=1),
                ))
                await db.flush()
                result, _ = await raise_new_detail_findings(db, transactions)
                assert result == {"SKU_NOT_FOUND": 1}
                assert overridden.reconciliation_status == "Exception"
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
