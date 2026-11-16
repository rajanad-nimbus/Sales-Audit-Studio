"""Competing receipt additions serialize and reject stale proposals on PostgreSQL."""

import asyncio
import os
import uuid

import pytest
from fastapi import HTTPException
from models import Base, CanonicalTransaction, TransactionLine, TransactionTender
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from apps.ingest.service import ingest

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


@pytest.mark.parametrize("kind,values,model", [
    ("ItemAddition", {"item_code": "SKU", "quantity": "1", "unit_price": "10"}, TransactionLine),
    (
        "TenderAddition",
        {
            "tender_type": "Card",
            "amount": "10",
            "authorization": "AUTH-7",
            "source_attributes": {
                "authorization_source": "Electronic",
                "verification_type": "PIN Entered",
                "mode_of_entry": "Magnetic Stripe One Read",
                "special_condition": "Electronic-secured",
            },
        },
        TransactionTender,
    ),
])
def test_competing_additions_approve_once(kind, values, model):
    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as conn:
                await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}})
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                await ingest(db, "POS", "d", [{"source_record_id": "sale", "record_type": "Sale",
                    "event_time": "2026-10-01T10:00:00Z", "store_id": "S1", "amount": "10"}])
                await db.commit()
                tx = (await db.execute(select(CanonicalTransaction))).scalar_one()
                ids = []
                for user in ("maker1", "maker2"):
                    proposal = await propose_adjustment(AdjustmentBody(transaction_id=tx.id,
                        adjustment_type=kind, proposed_values=values, rationale="Receipt reviewed"),
                        db, {"user": user, "role": "finance"})
                    ids.append(proposal["id"])
            async with sessions() as first, sessions() as second:
                results = await asyncio.gather(
                    approve_adjustment(ids[0], first, {"user": "reviewer1"}),
                    approve_adjustment(ids[1], second, {"user": "reviewer2"}),
                    return_exceptions=True,
                )
                assert sum(isinstance(result, dict) for result in results) == 1
                assert sum(isinstance(result, HTTPException) and result.status_code == 409 for result in results) == 1
            async with sessions() as db:
                rows = (await db.execute(select(model))).scalars().all()
                assert len(rows) == 1
                if kind == "TenderAddition":
                    assert rows[0].authorization == "AUTH-7"
                    assert rows[0].source_attributes == values["source_attributes"]
        finally:
            if engine:
                await engine.dispose()
            async with admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()
    asyncio.run(run())
