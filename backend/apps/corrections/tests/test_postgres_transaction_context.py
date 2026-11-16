"""Oracle Chain and Store/Banner transaction context persists correctly on PostgreSQL."""

import asyncio
import os
import uuid

import pytest
from model_base import utcnow
from models import Base, FoundationReference
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.corrections.models import TransactionAdjustment
from apps.corrections.routes import approve_adjustment
from apps.ingest.service import ingest
from apps.system.models import SystemOption
from apps.system.options import DEFAULT_CHAIN_KEY
from apps.transactions.models import CanonicalTransaction

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


def test_ingest_and_approved_manual_transaction_store_chain_and_banner_context():
    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(
                POSTGRES_URL,
                connect_args={"server_settings": {"search_path": schema}},
            )
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                db.add_all(
                    [
                        SystemOption(
                            key=DEFAULT_CHAIN_KEY,
                            value="PRIMARY",
                            updated_by="it",
                            updated_at=utcnow(),
                        ),
                        FoundationReference(
                            id="store-s1",
                            category="Store",
                            code="S1",
                            name="Store One",
                            active=True,
                            attributes={},
                        ),
                        FoundationReference(
                            id="banner-s1",
                            category="StoreBanner",
                            code="S1",
                            name="Store One Banner",
                            active=True,
                            attributes={"oracle_banner_id": "1001"},
                        ),
                        TransactionAdjustment(
                            id="manual-chain-banner",
                            transaction_id=None,
                            adjustment_type="MissingTransaction",
                            proposed_values={
                                "business_date": "2026-10-01",
                                "store_id": "S1",
                                "amount": "12.50",
                                "transaction_type": "Sale",
                                "source_system": "POS",
                            },
                            rationale="Verified transaction receipt",
                            status="Proposed",
                            proposed_by="auditor",
                        ),
                    ]
                )
                await db.flush()
                await ingest(
                    db,
                    "POS",
                    "context-delivery",
                    [
                        {
                            "source_record_id": "default-context",
                            "event_time": "2026-10-01T10:00:00Z",
                            "record_type": "Sale",
                            "amount": "10.00",
                            "store_id": "S1",
                        },
                        {
                            "source_record_id": "source-context",
                            "event_time": "2026-10-01T11:00:00Z",
                            "record_type": "Sale",
                            "amount": "11.00",
                            "store_id": "S1",
                            "chain_id": "OVERRIDE",
                            "banner_id": "2002",
                        },
                    ],
                )
                await db.commit()
                await approve_adjustment(
                    "manual-chain-banner", db, {"user": "finance", "role": "finance"}
                )
                rows = (
                    await db.execute(
                        select(CanonicalTransaction).order_by(CanonicalTransaction.signed_amount)
                    )
                ).scalars().all()
                observed = {
                    str(row.signed_amount): (row.chain_id, row.banner_id) for row in rows
                }
                assert observed == {
                    "10.00": ("PRIMARY", "1001"),
                    "11.00": ("OVERRIDE", "2002"),
                    "12.50": ("PRIMARY", "1001"),
                }
        finally:
            if engine:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
