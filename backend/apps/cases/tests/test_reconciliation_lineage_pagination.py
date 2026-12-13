"""Large case lineage remains queryable through bounded cursor pages."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from apps.cases.evidence import case_reconciliation
from apps.exports.eligibility import transaction_export_invalid
from apps.ingest.models import SourceRecord
from apps.totals.models import SalesAuditErrorDefinition
from apps.transactions.models import TransactionLine, TransactionTender
from models import AuditEvent, Base, CanonicalTransaction, Case
from models import Exception as AuditException
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_case_reconciliation_paginates_large_linked_id_sets_in_database():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case_id = "case-large-lineage"
                timestamp = datetime(2026, 10, 1, tzinfo=UTC)
                transaction_ids = [f"transaction-{index:04}" for index in range(1200)]
                db.add(
                    Case(
                        id=case_id,
                        case_number="CASE-LARGE-LINEAGE",
                        case_type="Amount mismatch",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                db.add_all(
                    [
                        CanonicalTransaction(
                            id=transaction_id,
                            business_date="2026-10-01",
                            transaction_date=timestamp,
                            event_timestamp=timestamp,
                            processing_timestamp=timestamp,
                            settlement_date="2026-10-01",
                            transaction_type="Capture",
                            source_lineage="processor-map-v1",
                            currency="USD",
                            signed_amount=Decimal("1.00"),
                            store_id="S1",
                            channel_id="store",
                            reconciliation_status="Exception",
                            disposition="Awaiting",
                        )
                        for transaction_id in transaction_ids
                    ]
                )
                db.add(
                    SourceRecord(
                        id="internal-source-1",
                        source_system="POS",
                        source_version="1",
                        source_record_id="external-payment-1",
                        delivery_id="delivery-1",
                        payload=b'{"store_id":"STORE-UNKNOWN","register_id":"R-14","cashier_id":"C-4"}',
                        payload_hash="hash",
                        received_at=timestamp,
                        source_event_time=timestamp,
                    )
                )
                await db.flush()
                first_transaction = await db.get(CanonicalTransaction, transaction_ids[0])
                first_transaction.source_record_id = "internal-source-1"
                first_transaction.register_id = "R-14"
                first_transaction.cashier_id = "C-4"
                first_transaction.transaction_number = "TX-42"
                first_transaction.transaction_type = "Return"
                first_transaction.original_reference = "SALE-REFERENCE-17"
                db.add_all(
                    [
                        TransactionLine(
                            id="line-0",
                            transaction_id=transaction_ids[0],
                            line_no=1,
                            item_code="SKU-UNKNOWN",
                            description="Unknown Product",
                            quantity=Decimal("1"),
                            unit_price=Decimal("1.00"),
                            gross_amount=Decimal("1.00"),
                            tax_rate=Decimal("0"),
                            tax_amount=Decimal("0"),
                        ),
                        TransactionTender(
                            id="tender-0",
                            transaction_id=transaction_ids[0],
                            tender_type="Cash",
                            amount=Decimal("1.00"),
                            reference="external-payment-1",
                        ),
                    ]
                )
                db.add(
                    AuditEvent(
                        id="event-large-lineage",
                        event_type="CASE_CREATED",
                        actor="reconciliation-engine",
                        object_type="Case",
                        object_id=case_id,
                        case_id=case_id,
                        action_description="Large linked reconciliation case",
                        after_state={"transaction_ids": transaction_ids[:600]},
                    )
                )
                db.add(
                    AuditEvent(
                        id="event-updated-lineage",
                        event_type="CASE_UPDATED",
                        actor="reconciliation-engine",
                        object_type="Case",
                        object_id=case_id,
                        case_id=case_id,
                        action_description="Additional affected transactions",
                        after_state={"transaction_ids": transaction_ids[599:]},
                    )
                )
                db.add(
                    AuditException(
                        id="error",
                        case_id=case_id,
                        exception_type="TEST_ERROR",
                        exception_family="Transaction Audit",
                        source_system="POS",
                        detection_origin="Reconciliation",
                        detection_rule_id="rule",
                        exception_amount=Decimal("1"),
                        estimated_exposure=Decimal("1"),
                        severity="High",
                        confidence="High",
                        close_impact="Yes",
                    )
                )
                db.add(
                    SalesAuditErrorDefinition(
                        code="TEST_ERROR",
                        description="Test",
                        short_description="Test",
                        recommended_solution="Review",
                        export_impact_configured=True,
                        export_block_destinations=["ERP"],
                    )
                )
                await db.flush()

                # This transaction occurs only in CASE_UPDATED, and the configured
                # error blocks ERP but explicitly permits another destination.
                updated_id = transaction_ids[900]
                for destination, expected in (("ERP", True), ("Other", False)):
                    invalid = await db.scalar(
                        select(
                            transaction_export_invalid(db, destination, CanonicalTransaction)
                        ).where(CanonicalTransaction.id == updated_id)
                    )
                    assert invalid is expected

                statements = []

                def capture_query(
                    _connection, _cursor, statement, _parameters, _context, _executemany
                ):
                    if "json_each" in statement.lower():
                        statements.append(statement)

                event.listen(engine.sync_engine, "before_cursor_execute", capture_query)
                try:
                    first = await case_reconciliation(
                        case_id, db, {"user": "finance", "role": "finance"}, limit=200
                    )
                    second = await case_reconciliation(
                        case_id,
                        db,
                        {"user": "finance", "role": "finance"},
                        limit=200,
                        cursor_timestamp=first["next_cursor"]["event_timestamp"],
                        cursor_id=first["next_cursor"]["transaction_id"],
                    )
                    later = await case_reconciliation(
                        case_id,
                        db,
                        {"user": "finance", "role": "finance"},
                        limit=200,
                        cursor_timestamp=timestamp,
                        cursor_id=transaction_ids[599],
                    )
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", capture_query)

                assert len(first["records"]) == len(second["records"]) == 200
                assert first["records"][0]["transaction_id"] == transaction_ids[0]
                assert first["records"][0]["source_record_key"] == "internal-source-1"
                assert first["records"][0]["source_record_id"] == "external-payment-1"
                assert first["records"][0]["original_reference"] == "SALE-REFERENCE-17"
                assert first["records"][0]["source_store_id"] == "STORE-UNKNOWN"
                assert first["records"][0]["source_register_id"] == "R-14"
                assert first["records"][0]["source_cashier_id"] == "C-4"
                assert first["records"][0]["register_id"] == "R-14"
                assert first["records"][0]["cashier_id"] == "C-4"
                assert first["records"][0]["transaction_number"] == "TX-42"
                assert first["records"][0]["lines"][0]["item_code"] == "SKU-UNKNOWN"
                assert first["records"][0]["tenders"][0]["tender_type"] == "Cash"
                assert first["records"][-1]["transaction_id"] == transaction_ids[199]
                assert second["records"][0]["transaction_id"] == transaction_ids[200]
                assert second["records"][-1]["transaction_id"] == transaction_ids[399]
                assert later["records"][0]["transaction_id"] == transaction_ids[600]
                assert later["records"][-1]["transaction_id"] == transaction_ids[799]
                assert first["has_more"] and second["has_more"]
                assert len(statements) == 3
                assert all(" IN (" not in statement.upper() for statement in statements)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_a_case_about_something_missing_does_not_list_the_whole_store_day():
    """A day with no orders has no causal transaction; its records are not evidence for it."""

    async def run(family):
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                timestamp = datetime(2026, 10, 1, tzinfo=UTC)
                db.add(
                    Case(
                        id="case-no-orders",
                        case_number="CASE-NO-ORDERS",
                        case_type="Store day with no orders",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                db.add_all(
                    CanonicalTransaction(
                        id=f"t-{index}",
                        business_date="2026-10-01",
                        transaction_date=timestamp,
                        event_timestamp=timestamp,
                        processing_timestamp=timestamp,
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("1.00"),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Matched",
                        disposition="Closed",
                    )
                    for index in range(5)
                )
                await db.flush()
                db.add(
                    AuditException(
                        id="exception-no-orders",
                        case_id="case-no-orders",
                        exception_type="NO_ORDERS_DAY",
                        exception_family=family,
                        source_system="Configured Rule",
                        detection_origin="Configured Rule",
                        detection_rule_id="NSA-TXN-DAY-NO-ORDERS",
                        exception_amount=0,
                        estimated_exposure=0,
                        severity="Medium",
                        confidence="High",
                        close_impact="No",
                    )
                )
                await db.commit()
                result = await case_reconciliation(
                    "case-no-orders", db, {"user": "finance", "role": "finance"}
                )
                return len(result["records"])
        finally:
            await engine.dispose()

    assert asyncio.run(run("Non Transactional")) == 0
    assert asyncio.run(run("Transactional")) == 5
