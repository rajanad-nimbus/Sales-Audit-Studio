"""Tender evidence lookup against an isolated PostgreSQL schema."""

import asyncio
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.agents.agent_tools import EvidenceTools
from apps.controls.foundation.models import FoundationReference
from apps.ingest.models import SourceRecord
from apps.transactions.models import CanonicalTransaction, TransactionTender
from models import Base
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")


def test_tender_reference_lookup_is_scoped_and_citable_in_postgres():
    async def run():
        schema = "zetsa_tender_" + uuid.uuid4().hex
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
            now = datetime(2026, 10, 1, 10, tzinfo=UTC)
            case = SimpleNamespace(store_id="S1", business_date="2026-10-01")
            async with sessions() as db:
                db.add_all(
                    [
                        SourceRecord(
                            id="source-in-scope",
                            source_system="POS",
                            source_version="1",
                            source_record_id="receipt-1",
                            delivery_id="delivery-1",
                            payload=b"receipt",
                            payload_hash="a" * 64,
                            received_at=now,
                            source_event_time=now,
                        ),
                        SourceRecord(
                            id="source-out-of-scope",
                            source_system="POS",
                            source_version="1",
                            source_record_id="receipt-2",
                            delivery_id="delivery-2",
                            payload=b"other receipt",
                            payload_hash="b" * 64,
                            received_at=now,
                            source_event_time=now,
                        ),
                        CanonicalTransaction(
                            id="transaction-in-scope",
                            source_record_id="source-in-scope",
                            business_date="2026-10-01",
                            transaction_date=now,
                            event_timestamp=now,
                            processing_timestamp=now,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            signed_amount=Decimal("13.00"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Exception",
                        ),
                        CanonicalTransaction(
                            id="transaction-out-of-scope",
                            source_record_id="source-out-of-scope",
                            business_date="2026-10-01",
                            transaction_date=now,
                            event_timestamp=now,
                            processing_timestamp=now,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="pos-map-v1",
                            signed_amount=Decimal("99.00"),
                            store_id="S2",
                            channel_id="store",
                            reconciliation_status="Unmatched",
                        ),
                        FoundationReference(
                            id="tender-card",
                            category="Tender",
                            code="Card",
                            name="Card",
                            active=True,
                            attributes={
                                "tender_group": "Card",
                                "requires_reference": True,
                                "max_amount": "500.00",
                                "secret": "must not be returned",
                            },
                        ),
                        FoundationReference(
                            id="tender-voucher",
                            category="Tender",
                            code="Voucher",
                            name="Voucher",
                            active=False,
                            attributes={"tender_group": "Voucher"},
                        ),
                    ]
                )
                db.add_all(
                    [
                        TransactionTender(
                            id="tender-line-card",
                            transaction_id="transaction-in-scope",
                            tender_type="Card",
                            amount=Decimal("10.00"),
                            reference="private-payment-ref",
                            authorization="private-auth",
                        ),
                        TransactionTender(
                            id="tender-line-voucher",
                            transaction_id="transaction-in-scope",
                            tender_type="Voucher",
                            amount=Decimal("2.00"),
                        ),
                        TransactionTender(
                            id="tender-line-cash",
                            transaction_id="transaction-in-scope",
                            tender_type="Cash",
                            amount=Decimal("1.00"),
                        ),
                        TransactionTender(
                            id="tender-line-other-store",
                            transaction_id="transaction-out-of-scope",
                            tender_type="OtherOnly",
                            amount=Decimal("99.00"),
                        ),
                    ]
                )
                await db.flush()

                tools = EvidenceTools(db, case)
                listed = await tools.call("list_transactions", {})
                assert [row["transaction_id"] for row in listed["transactions"]] == [
                    "transaction-in-scope"
                ]
                assert (
                    "list_transaction_details first"
                    in (await tools.call("lookup_tender_references", {}))["error"]
                )
                details = await tools.call("list_transaction_details", {})
                assert {row["id"] for row in details["tenders"]} == {
                    "tender-line-card",
                    "tender-line-voucher",
                    "tender-line-cash",
                }
                result = await tools.call("lookup_tender_references", {})
                assert result["catalog_status"] == "references_present"
                assert {item["tender_type"]: item["status"] for item in result["tender_types"]} == {
                    "Card": "active",
                    "Cash": "not_found_in_available_references",
                    "Voucher": "inactive",
                }
                assert "tender-card" in tools.seen_ids
                assert "tender-voucher" in tools.seen_ids
                assert "private-payment-ref" not in str(result)
                assert "private-auth" not in str(result)
                assert "must not be returned" not in str(result)
                assert "error" in await tools.call(
                    "lookup_tender_references", {"tender_types": ["OtherOnly"]}
                )
                await db.rollback()
        finally:
            if engine:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())
