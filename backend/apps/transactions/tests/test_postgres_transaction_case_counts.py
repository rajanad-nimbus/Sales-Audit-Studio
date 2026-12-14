"""The Transactions list counts a case only on the transaction it was raised from (PostgreSQL)."""

import asyncio
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.transactions import routes as rt
from models import AuditEvent, Base, CanonicalTransaction, Case
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")
USER = {"user": "x", "role": "finance"}


def stored_transaction(transaction_id: str) -> CanonicalTransaction:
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
        store_id="S1",
        channel_id="POS",
    )


def test_a_case_counts_only_on_the_transaction_that_raised_it():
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
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all([stored_transaction("linked"), stored_transaction("unrelated")])
                db.add(
                    Case(
                        id="case-1",
                        case_number="CASE-1",
                        case_type="Tax Does Not Match Rate",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                await db.flush()
                db.add(
                    AuditEvent(
                        id=str(uuid.uuid4()),
                        event_type="CASE_CREATED",
                        actor="sys",
                        object_type="Case",
                        object_id="case-1",
                        case_id="case-1",
                        action_description="raised from one transaction",
                        after_state={"transaction_ids": ["linked"]},
                    )
                )
                await db.commit()

                rows = await rt.list_transactions(db=db, _=USER)
                counts = {item["id"]: item["open_case_count"] for item in rows["items"]}
                assert counts == {"linked": 1, "unrelated": 0}
                with_open_cases = await rt.list_transactions(audit_case="open", db=db, _=USER)
                assert [item["id"] for item in with_open_cases["items"]] == ["linked"]
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
