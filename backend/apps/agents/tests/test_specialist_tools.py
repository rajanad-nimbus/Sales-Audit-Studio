"""Read-only specialist tools expose scoped transaction detail and POS controls."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from apps.agents.agent_tools import EvidenceTools, safe_tool_input_summary
from apps.agents.evidence_sources import (
    MAX_CONTROL_MANIFESTS_PER_CASE,
    MAX_SHOPIFY_DAY_TOTALS_PER_CASE,
)
from apps.agents.investigation_service import case_source_rows, evidence_for_requirement
from apps.audit.models import AuditEvent
from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as DBException
from apps.controls.foundation.models import FoundationReference
from apps.controls.rules.models import ConfiguredAuditRule
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.models import RegisterEvent, ShopifyReferenceSyncState, SourceRecord
from apps.store_days.models import AuditTotal
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from models import Base, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
STAMP = datetime(2026, 10, 1, 12, tzinfo=UTC)


def test_transaction_evidence_compares_explicit_source_line_count_with_canonical_lines():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                source = SourceRecord(
                    id="source-count-check",
                    source_system="POS",
                    source_version="1",
                    source_record_id="pos-transaction-1",
                    delivery_id="delivery-1",
                    payload=json.dumps({"expected_line_count": 3}).encode(),
                    payload_hash="hash-source-count-check",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="transaction-count-check",
                    source_record_id=source.id,
                    business_date=DAY,
                    transaction_date=STAMP,
                    event_timestamp=STAMP,
                    processing_timestamp=STAMP,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="POS",
                    currency="USD",
                    signed_amount=Decimal("20.00"),
                    store_id="S1",
                    channel_id="Store",
                    reconciliation_status="Unmatched",
                    disposition="Open",
                )
                db.add_all(
                    [
                        source,
                        transaction,
                        TransactionLine(
                            id="count-check-line-1",
                            transaction_id=transaction.id,
                            line_no=1,
                            item_code="SKU-1",
                            quantity=Decimal("1"),
                            unit_price=Decimal("10.00"),
                            gross_amount=Decimal("10.00"),
                            tax_rate=Decimal("0"),
                            tax_amount=Decimal("0"),
                        ),
                        TransactionLine(
                            id="count-check-line-2",
                            transaction_id=transaction.id,
                            line_no=2,
                            item_code="SKU-2",
                            quantity=Decimal("1"),
                            unit_price=Decimal("10.00"),
                            gross_amount=Decimal("10.00"),
                            tax_rate=Decimal("0"),
                            tax_amount=Decimal("0"),
                        ),
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                tools = EvidenceTools(db, case)
                listed = await tools.list_transactions(source_system="POS")
                transaction_id = listed["transactions"][0]["transaction_id"]
                details = await tools.list_transaction_details([transaction_id])

                assert details["line_count_checks"] == [
                    {
                        "transaction_id": transaction.id,
                        "source_record_id": source.id,
                        "source_system": "POS",
                        "expected_line_count": 3,
                        "canonical_line_count": 2,
                        "comparison": "Fewer canonical item lines than source-declared count",
                    }
                ]
                assert (await tools.get_source_record(source.id))["expected_line_count"] == 3

                source.payload = json.dumps({"expected_line_count": 2}).encode()
                await db.commit()
                matching = await tools.list_transaction_details([transaction_id])
                assert matching["line_count_checks"][0]["comparison"] == (
                    "Source-declared and canonical line counts match; line content not verified by count"
                )

                source.payload = json.dumps({}).encode()
                await db.commit()
                unverified = await tools.list_transaction_details([transaction_id])
                assert unverified["line_count_checks"][0] == {
                    "transaction_id": transaction.id,
                    "source_record_id": source.id,
                    "source_system": "POS",
                    "expected_line_count": None,
                    "canonical_line_count": 2,
                    "comparison": "Unverified; source expected line count not supplied",
                }
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_safe_tool_input_summary_keeps_case_scope_and_hides_sensitive_filters():
    summary = safe_tool_input_summary(
        "list_transactions",
        {
            "source_system": "POS",
            "transaction_type": "Sale",
            "payment_reference": "private-payment-token",
        },
    )

    assert summary == ("Case store and business date; Source system: POS · Transaction type: Sale")
    assert "private-payment-token" not in summary


def test_safe_tool_input_summary_reports_identifier_counts_without_values():
    summary = safe_tool_input_summary("lookup_item_catalog", {"item_codes": ["SKU-17", "SKU-18"]})

    assert summary == "Case store and business date; 2 item codes selected"
    assert "SKU-17" not in summary
    sources = safe_tool_input_summary(
        "get_source_record", {"source_record_ids": ["source-secret-1", "source-secret-2"]}
    )
    assert sources == "Case store and business date; 2 source records selected"
    assert "source-secret" not in sources


def test_finance_handoff_can_cite_current_audit_and_outbound_export_without_claiming_gl_posting():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                day = StoreDay(
                    id="day-finance-handoff",
                    store_id="S1",
                    business_date=DAY,
                    status="Closed",
                    audit_version=3,
                    totals_stale=False,
                )
                total = AuditTotal(
                    id="total-finance-handoff",
                    store_day_id=day.id,
                    audit_version=3,
                    total_name="Net Sales",
                    calculated_amount=Decimal("125.00"),
                    declared_amount=Decimal("125.00"),
                    variance_amount=Decimal("0.00"),
                    comparison_status="Matched",
                    currency="USD",
                )
                destination = ExportDestination(
                    id="finance-destination",
                    name="Finance export",
                    kind="file",
                    config={},
                    format="csv",
                )
                batch = ExportBatch(
                    id="audited-total-batch",
                    destination_id=destination.id,
                    dataset="audited_totals",
                    status="Acknowledged",
                    idempotency_key="handoff-test-key",
                    created_by="export-service",
                    created_at=STAMP,
                    sent_at=STAMP,
                    acked_at=STAMP,
                    response_ref="receiver-ack-42",
                )
                item = ExportItem(
                    id="audited-total-export-item",
                    batch_id=batch.id,
                    destination_id=destination.id,
                    dataset="audited_totals",
                    object_id=total.id,
                    object_version="v3",
                    state="Delivered",
                    store_id="S1",
                    business_date=DAY,
                )
                db.add_all([day, total, destination, batch, item])
                await db.commit()

                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                tools = EvidenceTools(
                    db, case, {"get_store_day_totals", "list_audited_totals_exports"}
                )
                audit = await tools.call("get_store_day_totals", {})
                delivery = await tools.call("list_audited_totals_exports", {})

                assert audit["audit_version"] == 3
                assert audit["audited"] is False
                assert audit["totals_stale"] is False
                assert audit["totals"][0]["calculated"] == "125.00"
                assert delivery == {
                    "exports": [
                        {
                            "batch_id": "audited-total-batch",
                            "destination": "Finance export",
                            "status": "Acknowledged",
                            "created_at": STAMP.isoformat(),
                            "sent_at": STAMP.isoformat(),
                            "acknowledged_at": STAMP.isoformat(),
                            "receiver_reference": "receiver-ack-42",
                            "store_day_records": 1,
                            "total_version": "v3",
                            "retry_count": 0,
                        }
                    ],
                    "receipt_scope": "outbound export delivery only; not ledger posting or reconciliation",
                }
                assert batch.id in tools.seen_ids
                assert total.id in tools.seen_ids
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_linked_duplicate_candidates_are_returned_before_the_transaction_sample_limit():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                case = Case(
                    id="duplicate-case",
                    case_number="CASE-DUPLICATE-LATE",
                    case_type="Duplicate sale",
                    business_date=DAY,
                    store_id="S1",
                )
                exception = DBException(
                    id="duplicate-exception",
                    case_id=case.id,
                    exception_type="DUPLICATE_SALES",
                    exception_family="Transaction integrity",
                    source_system="POS",
                    detection_origin="reconciliation",
                    detection_rule_id="DUPLICATE_SALES",
                    exception_amount=Decimal("20.00"),
                    estimated_exposure=Decimal("20.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                records = []
                for index in range(30):
                    source_id = f"source-{index}"
                    transaction_id = f"transaction-{index}"
                    event_time = STAMP + timedelta(minutes=index)
                    records.extend(
                        [
                            SourceRecord(
                                id=source_id,
                                source_system="POS",
                                source_version="1",
                                source_record_id=source_id,
                                delivery_id="delivery-1",
                                payload=b"{}",
                                payload_hash=f"hash-{index}",
                                received_at=event_time,
                                source_event_time=event_time,
                                status="Processed",
                            ),
                            CanonicalTransaction(
                                id=transaction_id,
                                source_record_id=source_id,
                                business_date=DAY,
                                transaction_date=event_time,
                                event_timestamp=event_time,
                                processing_timestamp=event_time,
                                settlement_date=DAY,
                                transaction_type="Sale",
                                source_lineage="POS",
                                signed_amount=Decimal("10.00"),
                                store_id="S1",
                                register_id="R1",
                                transaction_number=str(index),
                                channel_id="Store",
                                currency="USD",
                            ),
                        ]
                    )
                db.add_all([case, exception, *records])
                db.add_all(
                    [
                        ExceptionTransaction(
                            exception_id=exception.id,
                            transaction_id="transaction-28",
                        ),
                        ExceptionTransaction(
                            exception_id=exception.id,
                            transaction_id="transaction-29",
                        ),
                    ]
                )
                await db.commit()

                listed = await EvidenceTools(db, case).list_transactions()
                transaction_ids = {row["transaction_id"] for row in listed["transactions"]}

                assert len(transaction_ids) == 25
                assert {"transaction-28", "transaction-29"}.issubset(transaction_ids)
                assert all(row["currency"] == "USD" for row in listed["transactions"])
                assert listed["truncated"] is True
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_register_cashier_lookup_is_case_scoped_and_distinguishes_active_inactive_and_missing():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="reference-case",
                    case_number="CASE-REFERENCE",
                    case_type="Register Audit",
                    business_date=DAY,
                    store_id="S1",
                )
                references = [
                    FoundationReference(
                        id="register-r1",
                        category="Register",
                        code="R1",
                        name="Register 1",
                        active=True,
                    ),
                    FoundationReference(
                        id="cashier-c1",
                        category="Cashier",
                        code="C1",
                        name="Cashier 1",
                        active=True,
                        attributes={"effective_from": "2026-10-02"},
                    ),
                    FoundationReference(
                        id="cashier-c9",
                        category="Cashier",
                        code="C9",
                        name="Cashier 9",
                        active=False,
                    ),
                ]
                transactions = []
                sources = []
                for index, (register_id, cashier_id) in enumerate(
                    [("R1", "C1"), ("R9", "C9")], start=1
                ):
                    source = SourceRecord(
                        id=f"source-{index}",
                        source_system="POS",
                        source_version="1",
                        source_record_id=f"pos-{index}",
                        delivery_id="delivery-1",
                        payload=b"{}",
                        payload_hash=f"hash-{index}",
                        received_at=STAMP,
                        source_event_time=STAMP,
                        status="Processed",
                    )
                    transaction = CanonicalTransaction(
                        id=f"transaction-{index}",
                        source_record_id=source.id,
                        business_date=DAY,
                        transaction_date=STAMP,
                        event_timestamp=STAMP,
                        processing_timestamp=STAMP,
                        settlement_date=DAY,
                        transaction_type="Sale",
                        source_lineage="POS",
                        signed_amount=Decimal("10.00"),
                        store_id="S1",
                        register_id=register_id,
                        cashier_id=cashier_id,
                        transaction_number=str(index),
                        channel_id="Store",
                        currency="USD",
                    )
                    sources.append(source)
                    transactions.append(transaction)
                db.add_all([case, *references, *sources, *transactions])
                await db.flush()

                tools = EvidenceTools(
                    db, case, allowed={"list_transactions", "lookup_register_cashier_references"}
                )
                listed = await tools.call("list_transactions", {})
                result = await tools.call("lookup_register_cashier_references", {})

                assert listed["truncated"] is False
                assert result["truncated"] is False
                assert result["reference_scope"].startswith(
                    "current Register and Cashier references"
                )
                by_transaction = {row["transaction_id"]: row for row in result["transactions"]}
                assert by_transaction["transaction-1"]["register"]["status"] == "active"
                assert by_transaction["transaction-1"]["cashier"]["status"] == "active"
                assert (
                    by_transaction["transaction-1"]["cashier"]["effective_on_transaction_date"]
                    is False
                )
                assert (
                    by_transaction["transaction-1"]["cashier"]["effective_date_state"] == "recorded"
                )
                assert (
                    by_transaction["transaction-1"]["register"]["effective_date_state"]
                    == "not_recorded"
                )
                assert by_transaction["transaction-2"]["register"]["status"] == "not_found"
                assert by_transaction["transaction-2"]["cashier"]["status"] == "inactive"
                assert await tools.call(
                    "lookup_register_cashier_references", {"transaction_ids": ["outside-case"]}
                ) == {"error": "transaction_ids must come from list_transactions for this case"}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_store_reference_lookup_distinguishes_catalog_and_effective_date_states():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="store-reference-case",
                    case_number="CASE-STORE-REFERENCE",
                    case_type="Store not found",
                    business_date=DAY,
                    store_id="S1",
                )
                source = SourceRecord(
                    id="store-reference-source",
                    source_system="POS",
                    source_version="1",
                    source_record_id="pos-store-reference",
                    delivery_id="delivery-store-reference",
                    payload=b'{"store_id":"POS-UNKNOWN"}',
                    payload_hash="store-reference-hash",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="transaction-store-reference",
                    source_record_id=source.id,
                    business_date=DAY,
                    transaction_date=STAMP,
                    event_timestamp=STAMP,
                    processing_timestamp=STAMP,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    signed_amount=Decimal("10.00"),
                    store_id="S1",
                    transaction_number="42",
                    channel_id="Store",
                    currency="USD",
                )
                db.add_all(
                    [
                        case,
                        source,
                        transaction,
                        FoundationReference(
                            id="store-reference-pos-unknown",
                            category="Store",
                            code="POS-UNKNOWN",
                            name="Unknown POS Store",
                            active=True,
                            attributes={
                                "effective_from": "2026-10-02",
                                "iana_timezone": "America/Los_Angeles",
                            },
                        ),
                    ]
                )
                await db.flush()
                tools = EvidenceTools(
                    db,
                    case,
                    allowed={"list_transactions", "lookup_store_references"},
                )
                listed = await tools.call("list_transactions", {})
                result = await tools.call("lookup_store_references", {})
                assert listed["truncated"] is False
                assert listed["transactions"][0]["business_date"] == DAY
                assert listed["transactions"][0]["processing_timestamp"] == STAMP.isoformat()
                assert result["transactions"][0]["status"] == "active"
                assert result["transactions"][0]["store_id"] == "S1"
                assert result["transactions"][0]["source_store_id"] == "POS-UNKNOWN"
                assert result["transactions"][0]["source_record_id"] == "store-reference-source"
                assert result["transactions"][0]["effective_on_transaction_date"] is False
                assert result["transactions"][0]["effective_date_state"] == "recorded"
                assert result["transactions"][0]["iana_timezone"] == "America/Los_Angeles"
                assert result["transactions"][0]["timezone_state"] == "valid"
                assert result["transactions"][0]["business_date"] == DAY
                assert result["transactions"][0]["store_local_intake_date"] == DAY
                assert await tools.call(
                    "lookup_store_references", {"transaction_ids": ["outside-case"]}
                ) == {"error": "transaction_ids must come from list_transactions for this case"}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_specialist_tools_return_scoped_transaction_components_and_control_manifests():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                source = SourceRecord(
                    id="source-1",
                    source_system="POS",
                    source_version="1",
                    source_record_id="pos-1",
                    delivery_id="delivery-1",
                    payload=b'{"store_id":"S1","lines":[{"item_code":"POS-SKU-1"}]}',
                    payload_hash="hash-1",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="transaction-1",
                    source_record_id=source.id,
                    business_date=DAY,
                    transaction_date=STAMP,
                    event_timestamp=STAMP,
                    processing_timestamp=STAMP,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="POS",
                    signed_amount=Decimal("10.00"),
                    store_id="S1",
                    register_id="001",
                    transaction_number="42",
                    channel_id="Store",
                    currency="USD",
                    tender_type="Card",
                    payment_reference="pay-1",
                )
                control = SourceRecord(
                    id="control-1",
                    source_system="POSControl",
                    source_version="1",
                    source_record_id="control-1",
                    delivery_id="delivery-1",
                    payload=json.dumps(
                        {
                            "store_id": "S1",
                            "business_date": DAY,
                            "register_id": "001",
                            "expected_count": 1,
                            "received_count": 1,
                        }
                    ).encode(),
                    payload_hash="hash-control",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Archived",
                )
                shopify_total = SourceRecord(
                    id="shopify-day-total-1",
                    source_system="Shopify",
                    source_version="1",
                    source_record_id="SHO-EOD-1",
                    delivery_id="shopify-delivery-1",
                    payload=json.dumps(
                        {
                            "record_type": "DayTotal",
                            "store_id": "S1",
                            "business_date": DAY,
                            "currency": "USD",
                            "order_count": 3,
                            "order_total": "42.00",
                            "refund_count": 1,
                            "refund_total": "7.00",
                        }
                    ).encode(),
                    payload_hash="hash-shopify-total",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                other_shopify_total = SourceRecord(
                    id="shopify-day-total-other-store",
                    source_system="Shopify",
                    source_version="1",
                    source_record_id="SHO-EOD-S2",
                    delivery_id="shopify-delivery-other",
                    payload=json.dumps(
                        {
                            "record_type": "DayTotal",
                            "store_id": "S2",
                            "business_date": DAY,
                            "currency": "USD",
                            "order_count": 999,
                            "order_total": "999.00",
                        }
                    ).encode(),
                    payload_hash="hash-shopify-other",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                db.add_all(
                    [
                        source,
                        transaction,
                        control,
                        shopify_total,
                        other_shopify_total,
                        TransactionLine(
                            id="line-1",
                            transaction_id=transaction.id,
                            line_no=1,
                            item_code="SKU-1",
                            quantity=Decimal("1"),
                            unit_price=Decimal("10"),
                            gross_amount=Decimal("10"),
                            tax_code="TX",
                            tax_rate=Decimal("0.05"),
                            tax_amount=Decimal("0.50"),
                        ),
                        TransactionLine(
                            id="line-2",
                            transaction_id=transaction.id,
                            line_no=2,
                            item_code="SKU-MISSING",
                            quantity=Decimal("1"),
                            unit_price=Decimal("1"),
                            gross_amount=Decimal("1"),
                            tax_code="TX-UNKNOWN",
                        ),
                        TransactionTax(
                            id="tax-1",
                            transaction_id=transaction.id,
                            tax_code="TX",
                            tax_name="Sales tax",
                            rate=Decimal("0.05"),
                            taxable_amount=Decimal("10"),
                            tax_amount=Decimal("0.50"),
                        ),
                        TransactionTax(
                            id="tax-2",
                            transaction_id=transaction.id,
                            tax_code="TX-INACTIVE",
                            tax_name="Retired tax",
                            rate=Decimal("0.04"),
                            taxable_amount=Decimal("0"),
                            tax_amount=Decimal("0"),
                        ),
                        TransactionDiscount(
                            id="discount-1",
                            transaction_id=transaction.id,
                            line_no=1,
                            kind="Manual",
                            code="MGR",
                            description="Manager discount",
                            amount=Decimal("1.00"),
                        ),
                        TransactionTender(
                            id="tender-1",
                            transaction_id=transaction.id,
                            tender_type="Card",
                            client_tender_code="VISA",
                            amount=Decimal("10"),
                            reference="secret-ref",
                            authorization="secret-auth",
                        ),
                        TransactionTender(
                            id="tender-2",
                            transaction_id=transaction.id,
                            tender_type="Voucher",
                            client_tender_code="VIRTGC",
                            amount=Decimal("2"),
                        ),
                        TransactionTender(
                            id="tender-3",
                            transaction_id=transaction.id,
                            tender_type="Cash",
                            client_tender_code="CASH",
                            amount=Decimal("1"),
                        ),
                        FoundationReference(
                            id="item-reference-1",
                            category="Product",
                            code="SKU-1",
                            name="Approved item",
                            active=True,
                            attributes={"source": "Shopify", "effective_from": DAY},
                            updated_at=STAMP,
                        ),
                        FoundationReference(
                            id="tax-reference-1",
                            category="TaxCode",
                            code="TX",
                            name="Sales tax",
                            active=True,
                            attributes={
                                "source": "retailer",
                                "rate": "0.05",
                                "effective_from": "2026-01-01",
                                "effective_to": "2026-10-01",
                                "api_key": "hidden",
                            },
                        ),
                        FoundationReference(
                            id="tax-reference-inactive",
                            category="TaxCode",
                            code="TX-INACTIVE",
                            name="Retired tax",
                            active=False,
                            attributes={"rate": "0.04"},
                        ),
                        FoundationReference(
                            id="tender-reference-card",
                            category="Tender",
                            code="Card",
                            name="Card",
                            active=True,
                            attributes={
                                "tender_group": "Card",
                                "requires_reference": True,
                                "max_amount": "500.00",
                                "secret": "must not be exposed",
                            },
                        ),
                        FoundationReference(
                            id="tender-reference-voucher",
                            category="Tender",
                            code="Voucher",
                            name="Voucher",
                            active=False,
                            attributes={"tender_group": "Voucher"},
                        ),
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                tools = EvidenceTools(db, case)
                listed = await tools.list_transactions(source_system="POS")
                transaction_id = listed["transactions"][0]["transaction_id"]
                assert listed["transactions"][0]["register_id"] == "001"
                assert listed["transactions"][0]["transaction_number"] == "42"
                assert (
                    "list_transaction_details first"
                    in (await tools.lookup_tender_references())["error"]
                )
                details = await tools.list_transaction_details([transaction_id])
                assert details["balance_checks"] == [
                    {
                        "transaction_id": "transaction-1",
                        "status": "Unbalanced",
                        "header_amount": "10.00",
                        "gross": "11.00",
                        "discounts": "1.00",
                        "tax": "0.50",
                        "expected_total": "10.50",
                        "tendered": "13.00",
                        "total_variance": "0.50",
                        "tender_variance": "3.00",
                    }
                ]
                assert details["lines"][0]["item_code"] == "SKU-1"
                assert details["taxes"][0]["tax_code"] == "TX"
                assert details["discounts"][0]["kind"] == "Manual"
                assert "reference" not in details["tenders"][0]
                assert "authorization" not in details["tenders"][0]
                assert [tender["reference_present"] for tender in details["tenders"]] == [
                    True,
                    False,
                    False,
                ]
                assert "secret-ref" not in str(details)
                assert "secret-auth" not in str(details)
                assert "error" in await tools.list_transaction_details(["outside-scope-id"])
                catalog = await tools.lookup_item_catalog()
                assert catalog["catalog_status"] == "references_present_snapshot_unverified"
                assert catalog["catalog_revision"] is None
                assert catalog["catalog_snapshot_id"] is None
                assert catalog["effective_date_support"] == "partial"
                assert catalog["items"][0] == {
                    "item_code": "SKU-1",
                    "status": "active",
                    "transaction_line_ids": ["line-1"],
                    "transaction_ids": ["transaction-1"],
                    "source_record_ids": ["source-1"],
                    "catalog_reference_id": "item-reference-1",
                    "name": "Approved item",
                    "catalog_snapshot_id": None,
                    "source": "Shopify",
                    "updated_at": STAMP.replace(tzinfo=None).isoformat(),
                    "effective_from": DAY,
                    "effective_to": None,
                    "effective_date_support": "recorded",
                    "valid_on_business_date": True,
                }
                assert catalog["items"][1:] == [
                    {
                        "item_code": "SKU-MISSING",
                        "status": "not_found_in_unverified_references",
                        "transaction_line_ids": ["line-2"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["source-1"],
                        "catalog_reference_id": None,
                        "name": None,
                        "source": None,
                        "catalog_snapshot_id": None,
                        "updated_at": None,
                        "effective_from": None,
                        "effective_to": None,
                        "effective_date_support": "not_recorded",
                        "valid_on_business_date": None,
                    },
                ]
                assert "item-reference-1" in tools.seen_ids
                assert "error" in await tools.lookup_item_catalog(["SKU-OUTSIDE-CASE"])
                tax_codes = await tools.lookup_tax_code_references()
                assert tax_codes["reference_scope"].startswith(
                    "current governed TaxCode references"
                )
                assert tax_codes["tax_codes"] == [
                    {
                        "tax_code": "TX",
                        "status": "active",
                        "reference_id": "tax-reference-1",
                        "name": "Sales tax",
                        "source": "retailer",
                        "configuration": {
                            "rate": "0.05",
                            "effective_from": "2026-01-01",
                            "effective_to": "2026-10-01",
                        },
                        "rate_status": "present",
                        "effective_date_status": "applicable",
                    },
                    {
                        "tax_code": "TX-INACTIVE",
                        "status": "inactive",
                        "reference_id": "tax-reference-inactive",
                        "name": "Retired tax",
                        "source": "manual",
                        "configuration": {"rate": "0.04"},
                        "rate_status": "present",
                        "effective_date_status": "not_recorded",
                    },
                    {
                        "tax_code": "TX-UNKNOWN",
                        "status": "not_found_in_available_references",
                        "reference_id": None,
                        "name": None,
                        "source": None,
                        "configuration": {},
                        "rate_status": "not_recorded",
                        "effective_date_status": "not_recorded",
                    },
                ]
                assert "tax-reference-1" in tools.seen_ids
                assert "api_key" not in str(tax_codes)
                tender_references = await tools.lookup_tender_references()
                assert tender_references["catalog_status"] == "references_present"
                assert tender_references["tender_types"] == [
                    {
                        "tender_type": "Card",
                        "status": "active",
                        "transaction_tender_ids": ["tender-1"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["source-1"],
                        "reference_id": "tender-reference-card",
                        "name": "Card",
                        "configuration": {
                            "tender_group": "Card",
                            "requires_reference": True,
                            "max_amount": "500.00",
                        },
                    },
                    {
                        "tender_type": "Cash",
                        "status": "not_found_in_available_references",
                        "transaction_tender_ids": ["tender-3"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["source-1"],
                        "reference_id": None,
                        "name": None,
                        "configuration": {},
                    },
                    {
                        "tender_type": "Voucher",
                        "status": "inactive",
                        "transaction_tender_ids": ["tender-2"],
                        "transaction_ids": ["transaction-1"],
                        "source_record_ids": ["source-1"],
                        "reference_id": "tender-reference-voucher",
                        "name": "Voucher",
                        "configuration": {"tender_group": "Voucher"},
                    },
                ]
                assert "tender-reference-card" in tools.seen_ids
                assert "secret-ref" not in str(tender_references)
                assert "secret-auth" not in str(tender_references)
                assert "must not be exposed" not in str(tender_references)
                assert "error" in await tools.lookup_tender_references(["outside-case"])
                db.add(ShopifyReferenceSyncState(key="Shopify", generation=7, applied_generation=7))
                await db.commit()
                applied_catalog = await tools.lookup_item_catalog()
                assert applied_catalog["catalog_status"] == "applied_snapshot"
                assert applied_catalog["catalog_revision"] == 7
                assert applied_catalog["catalog_snapshot_id"] == "item-catalog:Shopify:generation:7"
                assert applied_catalog["catalog_snapshot_id"] in tools.seen_ids
                assert (
                    applied_catalog["items"][1]["catalog_snapshot_id"]
                    == applied_catalog["catalog_snapshot_id"]
                )
                assert applied_catalog["items"][1]["status"] == "not_found_in_applied_snapshot"
                source_record = await tools.call(
                    "get_source_record", {"source_record_id": "source-1"}
                )
                assert source_record["source_system"] == "POS"
                assert {
                    item["item_code"] for item in source_record["catalog_recheck"]["items"]
                } == {"POS-SKU-1", "SKU-1", "SKU-MISSING"}
                await tools.list_control_manifests()
                source_record_batch = await tools.call(
                    "get_source_record",
                    {"source_record_ids": ["source-1", "control-1"]},
                )
                assert source_record_batch["complete"] is True
                assert source_record_batch["truncated"] is False
                assert [row["source_record_id"] for row in source_record_batch["records"]] == [
                    "source-1",
                    "control-1",
                ]
                assert (
                    source_record_batch["records"][0]["expected_line_count"]
                    == source_record["expected_line_count"]
                )
                assert source_record_batch["records"][1]["source_system"] == "POSControl"
                assert "error" in await tools.call(
                    "get_source_record",
                    {"source_record_ids": ["source-1", "outside-scope"]},
                )
                source_code_lookup = await tools.lookup_item_catalog(["POS-SKU-1"])
                source_codes_checked = {
                    item["item_code"]: item for item in source_code_lookup["items"]
                }
                assert set(source_codes_checked) == {"POS-SKU-1", "SKU-1", "SKU-MISSING"}
                assert source_code_lookup["related_codes_included"] == ["SKU-1", "SKU-MISSING"]
                assert "same linked transaction" in source_code_lookup["related_codes_note"]
                assert (
                    source_codes_checked["POS-SKU-1"]["status"] == "not_found_in_applied_snapshot"
                )
                assert source_codes_checked["POS-SKU-1"]["source_record_ids"] == ["source-1"]
                assert source_codes_checked["SKU-MISSING"]["transaction_line_ids"] == ["line-2"]
                assert all(
                    item["catalog_snapshot_id"] == "item-catalog:Shopify:generation:7"
                    for item in source_codes_checked.values()
                )

                controls = await tools.list_control_manifests()
                assert controls["manifests"] == [
                    {
                        "source_record_id": "control-1",
                        "delivery_id": "delivery-1",
                        "status": "Archived",
                        "received_at": STAMP.isoformat(),
                        "store_id": "S1",
                        "business_date": DAY,
                        "register_id": "001",
                        "declared_count": None,
                        "declared_total": None,
                        "expected_count": 1,
                        "received_count": 1,
                        "record_count": None,
                        "currency": "USD",
                    }
                ]
                assert "control-1" in tools.seen_ids
                day_totals = await tools.list_shopify_day_totals()
                assert day_totals["day_totals"] == [
                    {
                        "source_record_id": "shopify-day-total-1",
                        "status": "Processed",
                        "store_id": "S1",
                        "business_date": DAY,
                        "currency": "USD",
                        "order_count": 3,
                        "order_total": "42.00",
                        "refund_count": 1,
                        "refund_total": "7.00",
                        "received_at": STAMP.isoformat(),
                        "quarantine_reason": None,
                    }
                ]
                assert "shopify-day-total-other-store" not in tools.seen_ids
                assert "shopify-day-total-1" in tools.seen_ids
                raw_total = await tools.get_source_record("shopify-day-total-1")
                assert json.loads(raw_total["payload"])["order_total"] == "42.00"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_transaction_balance_check_does_not_claim_totals_from_truncated_details():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                source = SourceRecord(
                    id="truncated-source",
                    source_system="POS",
                    source_version="1",
                    source_record_id="truncated-pos",
                    delivery_id="truncated-delivery",
                    payload=b"{}",
                    payload_hash="truncated-hash",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="truncated-transaction",
                    source_record_id=source.id,
                    business_date=DAY,
                    transaction_date=STAMP,
                    event_timestamp=STAMP,
                    processing_timestamp=STAMP,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="POS",
                    signed_amount=Decimal("101.00"),
                    store_id="S1",
                    channel_id="Store",
                    currency="USD",
                )
                db.add_all(
                    [
                        source,
                        transaction,
                        *[
                            TransactionLine(
                                id=f"truncated-line-{index}",
                                transaction_id=transaction.id,
                                line_no=index + 1,
                                item_code=f"SKU-{index}",
                                quantity=Decimal("1"),
                                unit_price=Decimal("1.00"),
                                gross_amount=Decimal("1.00"),
                                tax_rate=Decimal("0"),
                                tax_amount=Decimal("0"),
                            )
                            for index in range(101)
                        ],
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                tools = EvidenceTools(db, case)
                listed = await tools.list_transactions(source_system="POS")
                details = await tools.list_transaction_details(
                    [listed["transactions"][0]["transaction_id"]]
                )
                assert details["lines_truncated"] is True
                assert details["balance_checks"] == [
                    {
                        "transaction_id": "truncated-transaction",
                        "status": "Incomplete detail",
                        "header_amount": "101.00",
                        "truncated_components": ["lines"],
                    }
                ]
                assert all("variance" not in key for key in details["balance_checks"][0])
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_register_event_evidence_reports_per_register_no_sale_thresholds():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                counts = {"R1": 5, "R2": 6, "R3": 3}
                events = [
                    RegisterEvent(
                        id=f"nosale-{register}-{index}",
                        source_record_id=f"source-nosale-{register}-{index}",
                        source_format="RTLOG",
                        store_id="S1",
                        business_date=DAY,
                        register_id=register,
                        event_time=STAMP + timedelta(minutes=index),
                        event_type="no_sale",
                        transaction_number=str(index),
                        reason_code=None,
                    )
                    for register, count in counts.items()
                    for index in range(count)
                ]
                db.add_all(events)
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                result = await EvidenceTools(db, case).list_register_events()
                assert result["no_sale_policy_status"] == "active"
                assert result["no_sale_counts"] == [
                    {
                        "rule_id": "test-no-sale-threshold",
                        "rule_name": "No Sale count threshold",
                        "balance_level": "Register",
                        "dimension_value": "R1",
                        "count": 5,
                        "comparison": "GT",
                        "limit": 5,
                        "over_limit": False,
                    },
                    {
                        "rule_id": "test-no-sale-threshold",
                        "rule_name": "No Sale count threshold",
                        "balance_level": "Register",
                        "dimension_value": "R2",
                        "count": 6,
                        "comparison": "GT",
                        "limit": 5,
                        "over_limit": True,
                    },
                    {
                        "rule_id": "test-no-sale-threshold",
                        "rule_name": "No Sale count threshold",
                        "balance_level": "Register",
                        "dimension_value": "R3",
                        "count": 3,
                        "comparison": "GT",
                        "limit": 5,
                        "over_limit": False,
                    },
                ]
                assert len(result["events"]) == sum(counts.values())
                assert result["truncated"] is False
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_register_event_evidence_uses_the_active_rule_and_does_not_infer_a_missing_limit(
    install_controls,
):
    from integrations.ontology.audit_controls import RegisterEventRule

    install_controls(
        register_event_rules=[
            RegisterEventRule(
                id="no-sale-custom-threshold",
                name="Custom No Sale threshold",
                event_type="no_sale",
                error_code="NOSALE_EXCESS",
                balance_level="Register",
                comparison="GTE",
                threshold=7,
            ),
            RegisterEventRule(
                id="void-cashier-threshold",
                name="Cashier post-void threshold",
                event_type="post_void",
                error_code="EXCESSIVE_VOIDS",
                balance_level="Cashier",
                comparison="GTE",
                threshold=2,
            ),
        ]
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                events = [
                    RegisterEvent(
                        id=f"custom-nosale-{index}",
                        source_record_id=f"custom-source-nosale-{index}",
                        source_format="RTLOG",
                        store_id="S1",
                        business_date=DAY,
                        register_id="R1",
                        event_time=STAMP + timedelta(minutes=index),
                        event_type="no_sale",
                        transaction_number=str(index),
                        audit_code="NOSALE_EXCESS" if index == 6 else None,
                        audit_rule_id="no-sale-custom-threshold" if index == 6 else None,
                        audit_rule_name="Custom No Sale threshold" if index == 6 else None,
                    )
                    for index in range(7)
                ]
                events.extend(
                    RegisterEvent(
                        id=f"custom-void-{index}",
                        source_record_id=f"custom-source-void-{index}",
                        source_format="RTLOG",
                        store_id="S1",
                        business_date=DAY,
                        register_id="R1",
                        cashier_id="C1",
                        event_time=STAMP + timedelta(minutes=20 + index),
                        event_type="post_void",
                        transaction_number=f"V{index}",
                    )
                    for index in range(2)
                )
                db.add_all(events)
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                tools = EvidenceTools(db, case)
                configured = await tools.list_register_events()
                assert configured["no_sale_policy_status"] == "active"
                assert configured["no_sale_counts"] == [
                    {
                        "rule_id": "no-sale-custom-threshold",
                        "rule_name": "Custom No Sale threshold",
                        "balance_level": "Register",
                        "dimension_value": "R1",
                        "count": 7,
                        "comparison": "GTE",
                        "limit": 7,
                        "over_limit": True,
                    }
                ]
                assert configured["post_void_policy_status"] == "active"
                assert configured["post_void_counts"] == [
                    {
                        "rule_id": "void-cashier-threshold",
                        "rule_name": "Cashier post-void threshold",
                        "balance_level": "Cashier",
                        "dimension_value": "C1",
                        "count": 2,
                        "comparison": "GTE",
                        "limit": 2,
                        "over_limit": True,
                    }
                ]
                applied = next(
                    event
                    for event in configured["events"]
                    if event["audit_code"] == "NOSALE_EXCESS"
                )
                assert applied["audit_rule_id"] == "no-sale-custom-threshold"
                assert applied["audit_rule_name"] == "Custom No Sale threshold"
                post_void = next(
                    event for event in configured["events"] if event["event_type"] == "post_void"
                )
                assert post_void["cashier_id"] == "C1"

                install_controls(register_event_rules=[])
                unconfigured = await tools.list_register_events()
                assert unconfigured["no_sale_policy_status"] == "no_active_rule"
                assert unconfigured["no_sale_counts"][0]["limit"] is None
                assert unconfigured["no_sale_counts"][0]["over_limit"] is None
                assert unconfigured["post_void_policy_status"] == "no_active_rule"
                assert unconfigured["post_void_counts"][0]["limit"] is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_transaction_evidence_reports_refund_count_rule_and_full_store_day_scope(
    install_controls,
):
    from integrations.ontology.audit_controls import TransactionCountRule

    install_controls(
        transaction_count_rules=[
            TransactionCountRule(
                id="refund-cashier-count",
                name="Cashier refund count",
                transaction_types=("Return", "Refund"),
                error_code="EXCESSIVE_REFUNDS",
                balance_level="Cashier",
                comparison="GTE",
                threshold=3,
            )
        ]
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                records = [
                    SourceRecord(
                        id=f"refund-source-{index}",
                        source_system="POS",
                        source_version="1",
                        source_record_id=f"return-{index}",
                        delivery_id="refund-delivery",
                        payload=b"{}",
                        payload_hash=f"refund-hash-{index}",
                        received_at=STAMP,
                        source_event_time=STAMP,
                        status="Processed",
                    )
                    for index in range(4)
                ]
                transactions = [
                    CanonicalTransaction(
                        id=f"refund-tx-{index}",
                        source_record_id=records[index].id,
                        business_date=DAY,
                        transaction_date=STAMP,
                        event_timestamp=STAMP + timedelta(minutes=index),
                        processing_timestamp=STAMP,
                        settlement_date=DAY,
                        transaction_type="Return" if index < 3 else "Refund",
                        source_lineage="POS",
                        currency="CAD" if index == 2 else "USD",
                        signed_amount=Decimal("-10.00"),
                        store_id="S1",
                        register_id="R1",
                        cashier_id="C1" if index < 3 else "C2",
                        channel_id="Store",
                        reconciliation_status="Reconciled",
                        disposition="Kept",
                    )
                    for index in range(4)
                ]
                db.add_all(records + transactions)
                await db.flush()
                case = type(
                    "CaseScope",
                    (),
                    {
                        "store_id": "S1",
                        "business_date": DAY,
                        "exception_types": ["EXCESSIVE_REFUNDS"],
                    },
                )()
                result = await EvidenceTools(db, case).list_transactions()

                assert result["refund_count_policy_status"] == "active"
                assert result["refund_count_policy_release_id"] == 1
                assert result["refund_activity_scope"].startswith(
                    "canonical Return/Refund transactions"
                )
                assert result["refund_activity_counts"] == [
                    {
                        "rule_id": "refund-cashier-count",
                        "rule_name": "Cashier refund count",
                        "transaction_types": ["Return", "Refund"],
                        "balance_level": "Cashier",
                        "dimension_value": "C1",
                        "currency": None,
                        "count": 3,
                        "comparison": "GTE",
                        "limit": 3,
                        "over_limit": True,
                        "effective_start_date": None,
                        "effective_end_date": None,
                    },
                    {
                        "rule_id": "refund-cashier-count",
                        "rule_name": "Cashier refund count",
                        "transaction_types": ["Return", "Refund"],
                        "balance_level": "Cashier",
                        "dimension_value": "C2",
                        "currency": None,
                        "count": 1,
                        "comparison": "GTE",
                        "limit": 3,
                        "over_limit": False,
                        "effective_start_date": None,
                        "effective_end_date": None,
                    },
                ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_register_event_evidence_distinguishes_explicit_reason_prompt_state():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        RegisterEvent(
                            id=f"paidout-{index}",
                            source_record_id=f"paidout-source-{index}",
                            source_format="evaluation",
                            store_id="S1",
                            business_date=DAY,
                            register_id="R1",
                            event_time=STAMP + timedelta(minutes=index),
                            event_type="PAIDOUT",
                            transaction_number=str(index),
                            reason_code=None,
                            details=details,
                        )
                        for index, details in enumerate(
                            ({"reason_prompt_skipped": True}, {"reason_prompt_skipped": False}, {})
                        )
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                result = await EvidenceTools(db, case).list_register_events(event_type="PAIDOUT")
                assert [event["reason_prompt_status"] for event in result["events"]] == [
                    "explicitly_skipped",
                    "not_skipped",
                    "not_recorded",
                ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_shopify_day_total_evidence_is_bounded_and_marks_truncation():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        SourceRecord(
                            id=f"shopify-total-{index:03d}",
                            source_system="Shopify",
                            source_version="1",
                            source_record_id=f"raw-{index}",
                            delivery_id=f"delivery-{index}",
                            payload=json.dumps(
                                {
                                    "record_type": "DayTotal",
                                    "store_id": "S1",
                                    "business_date": DAY,
                                    "order_count": index,
                                    "order_total": f"{index}.00",
                                }
                            ).encode(),
                            payload_hash=f"hash-{index}",
                            received_at=STAMP + timedelta(minutes=index),
                            source_event_time=STAMP,
                            status="Processed",
                        )
                        for index in range(MAX_SHOPIFY_DAY_TOTALS_PER_CASE + 1)
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                result = await EvidenceTools(db, case).list_shopify_day_totals()
                assert len(result["day_totals"]) == MAX_SHOPIFY_DAY_TOTALS_PER_CASE
                assert result["truncated"] is True
                assert result["day_totals"][0]["order_count"] == MAX_SHOPIFY_DAY_TOTALS_PER_CASE
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_bank_specialist_reads_processor_and_deposit_records_by_settlement_date():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                prior_day = "2026-09-30"
                records = []
                transactions = []
                for source, lineage, kind, status, amount in (
                    ("Processor", "processor-map-v1", "Capture", "Matched", "70.00"),
                    ("Bank", "bank-map-v1", "Deposit", "Exception", "68.00"),
                ):
                    source_record = SourceRecord(
                        id=f"source-{source.lower()}",
                        source_system=source,
                        source_version="1",
                        source_record_id=f"raw-{source.lower()}",
                        delivery_id=f"delivery-{source.lower()}",
                        payload=json.dumps({"source": source}).encode(),
                        payload_hash=f"hash-{source.lower()}",
                        received_at=STAMP,
                        source_event_time=STAMP,
                        status="Processed",
                    )
                    transaction = CanonicalTransaction(
                        id=f"transaction-{source.lower()}",
                        source_record_id=source_record.id,
                        business_date=prior_day,
                        transaction_date=STAMP.date(),
                        event_timestamp=STAMP,
                        processing_timestamp=STAMP,
                        settlement_date=DAY,
                        settlement_reference="batch-1",
                        transaction_type=kind,
                        source_lineage=lineage,
                        signed_amount=Decimal(amount),
                        store_id="S1",
                        currency="USD",
                        channel_id="evaluation",
                        reconciliation_status=status,
                        disposition="Closed" if status == "Matched" else "Awaiting",
                    )
                    records.append(source_record)
                    transactions.append(transaction)
                other_source = SourceRecord(
                    id="source-other-bank",
                    source_system="Bank",
                    source_version="1",
                    source_record_id="raw-other-bank",
                    delivery_id="other-bank",
                    payload=b'{"store_id":"S2"}',
                    payload_hash="hash-other-bank",
                    received_at=STAMP,
                    source_event_time=STAMP,
                    status="Processed",
                )
                other_transaction = CanonicalTransaction(
                    id="transaction-other-bank",
                    source_record_id=other_source.id,
                    business_date=prior_day,
                    transaction_date=STAMP.date(),
                    event_timestamp=STAMP,
                    processing_timestamp=STAMP,
                    settlement_date=DAY,
                    transaction_type="Deposit",
                    source_lineage="bank-map-v1",
                    signed_amount=Decimal("999"),
                    store_id="S2",
                    currency="USD",
                    channel_id="evaluation",
                )
                db.add_all([*records, *transactions, other_source, other_transaction])
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()

                tools = EvidenceTools(db, case)
                result = await tools.list_bank_settlement_records()
                assert {
                    (row["source_system"], row["transaction_id"]) for row in result["records"]
                } == {
                    ("Processor", "transaction-processor"),
                    ("Bank", "transaction-bank"),
                }
                assert all(row["business_date"] == prior_day for row in result["records"])
                assert all(row["settlement_date"] == DAY for row in result["records"])
                assert "transaction-other-bank" not in tools.seen_ids

                rows = await case_source_rows(
                    db, case, ["Bank deposit detail", "Processor settlement batch"]
                )
                assert {
                    row["source_record_id"]
                    for row in evidence_for_requirement("Bank deposit detail", rows)
                } == {"source-bank"}
                assert {
                    row["source_record_id"]
                    for row in evidence_for_requirement("Processor settlement batch", rows)
                } == {"source-processor"}
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_control_manifest_evidence_is_bounded_and_marks_truncation():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        SourceRecord(
                            id=f"control-{index:03d}",
                            source_system="POSControl",
                            source_version="1",
                            source_record_id=f"raw-{index}",
                            delivery_id=f"delivery-{index}",
                            payload=json.dumps(
                                {"store_id": "S1", "business_date": DAY, "declared_count": index}
                            ).encode(),
                            payload_hash=f"hash-{index}",
                            received_at=STAMP,
                            source_event_time=STAMP,
                            status="Processed",
                        )
                        for index in range(MAX_CONTROL_MANIFESTS_PER_CASE + 1)
                    ]
                )
                await db.commit()
                case = type("CaseScope", (), {"store_id": "S1", "business_date": DAY})()
                result = await EvidenceTools(db, case).list_control_manifests()
                assert len(result["manifests"]) == MAX_CONTROL_MANIFESTS_PER_CASE
                assert result["truncated"] is True
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_configured_rule_evidence_is_exactly_linked_to_case_exception():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="rule-case",
                    case_number="CASE-RULE-EVIDENCE",
                    case_type="Configured Control",
                    business_date=DAY,
                    store_id="S1",
                )
                other_case = Case(
                    id="other-rule-case",
                    case_number="CASE-OTHER-RULE-EVIDENCE",
                    case_type="Configured Control",
                    business_date=DAY,
                    store_id="S2",
                )
                rule = ConfiguredAuditRule(
                    id="rule-active",
                    name="Cash over threshold",
                    total_name="CASH",
                    start_date=DAY,
                    execution_order=12,
                    stop_processing=True,
                    balance_level="Store",
                    comparison="ABS_GT",
                    threshold=Decimal("5.00"),
                    threshold_currency="USD",
                    revision=4,
                    severity="High",
                    enabled=True,
                    status="Active",
                    approved_by="finance@example.test",
                    approved_at=STAMP,
                    updated_at=STAMP,
                )
                unrelated = ConfiguredAuditRule(
                    id="rule-other-store",
                    name="Other store rule",
                    total_name="CARD",
                    comparison="ABS_GT",
                    threshold=Decimal("1.00"),
                )
                store_day = StoreDay(
                    id="store-day-rule-eval",
                    store_id="S1",
                    business_date=DAY,
                    status="Closed",
                    audit_version=3,
                    totals_stale=False,
                )
                rule_evaluation = AuditEvent(
                    id="rule-evaluation-current",
                    event_type="STORE_DAY_RULE_EVALUATION",
                    actor="store-day-rules",
                    object_type="StoreDay",
                    object_id=store_day.id,
                    action_description="Configured total rules evaluated",
                    after_state={
                        "store_id": "S1",
                        "business_date": DAY,
                        "audit_version": 3,
                        "rule_results": [
                            {
                                "rule_id": "rule-active",
                                "name": "Cash over threshold",
                                "execution_order": 12,
                                "stop_processing": True,
                                "status": "Breach",
                                "dimensions": [
                                    {"dimension": None, "observed": "12.00", "breached": True}
                                ],
                            },
                            {
                                "rule_id": "rule-later",
                                "name": "Later rule",
                                "execution_order": 20,
                                "status": "Skipped",
                                "stopped_by_rule_id": "rule-active",
                                "reason": "An earlier total rule breached and stopped processing.",
                            },
                        ],
                    },
                    created_at=STAMP,
                )

                def exception_row(case_id, exception_id, exception_type, rule_id):
                    return DBException(
                        id=exception_id,
                        case_id=case_id,
                        exception_type=exception_type,
                        exception_family="Configured Control",
                        source_system="Rules",
                        detection_origin="rule",
                        detection_rule_id=rule_id,
                        exception_amount=Decimal("12.00"),
                        estimated_exposure=Decimal("12.00"),
                        severity="Medium",
                        confidence="High",
                        close_impact="No",
                    )

                db.add_all(
                    [
                        case,
                        other_case,
                        exception_row(
                            "rule-case", "exception-rule", "CONFIGURED_RULE_VARIANCE", rule.id
                        ),
                        exception_row(
                            "rule-case", "exception-other-type", "AMOUNT_MISMATCH", unrelated.id
                        ),
                        exception_row(
                            "other-rule-case",
                            "exception-other-case",
                            "CONFIGURED_RULE_VARIANCE",
                            unrelated.id,
                        ),
                        rule,
                        unrelated,
                        store_day,
                        rule_evaluation,
                    ]
                )
                await db.flush()

                tools = EvidenceTools(db, case)
                result = await tools.list_configured_rule_definitions()
                assert result["matched_case_rule_count"] == 1
                assert result["evaluation_scope"] == (
                    "Per-rule outcomes are included only when their snapshot matches the current, "
                    "non-stale Store Day audit version; otherwise treat outcomes as unavailable."
                )
                assert result["evaluation"] == {
                    "status": "current",
                    "audit_version": 3,
                    "rule_results": rule_evaluation.after_state["rule_results"],
                }
                assert "rule-later" in tools.seen_ids
                assert result["rules"][0] == {
                    "rule_id": "rule-active",
                    "name": "Cash over threshold",
                    "total_name": "CASH",
                    "start_date": DAY,
                    "end_date": None,
                    "location_traits": [],
                    "execution_order": 12,
                    "stop_processing": True,
                    "balance_level": "Store",
                    "comparison": "ABS_GT",
                    "threshold": "5.00",
                    "threshold_currency": "USD",
                    "revision": 4,
                    "severity": "High",
                    "enabled": True,
                    "status": "Active",
                    "approved_by": "finance@example.test",
                    "approved_at": STAMP.isoformat(),
                    "updated_at": STAMP.isoformat(),
                }
                assert "rule-active" in tools.seen_ids
                assert "rule-other-store" not in tools.seen_ids

                store_day.totals_stale = True
                await db.flush()
                stale_result = await tools.list_configured_rule_definitions()
                assert stale_result["evaluation"]["status"] == "stale"
                store_day.totals_stale = False
                store_day.audit_version = 4
                await db.flush()
                unmatched_result = await tools.list_configured_rule_definitions()
                assert unmatched_result["evaluation"]["status"] == "unavailable"
                store_day.audit_version = 3
                rule_evaluation.after_state["store_id"] = "S2"
                await db.flush()
                wrong_scope_result = await tools.list_configured_rule_definitions()
                assert wrong_scope_result["evaluation"]["status"] == "unavailable"
                rule_evaluation.after_state["store_id"] = "S1"
                rule_evaluation.after_state["rule_results"][0]["status"] = "UnknownState"
                await db.flush()
                malformed_result = await tools.list_configured_rule_definitions()
                assert malformed_result["evaluation"]["status"] == "unavailable"
                rule_evaluation.after_state["rule_results"][0]["status"] = "Breach"
                rule_evaluation.after_state["rule_results"][1]["stopped_by_rule_id"] = (
                    "missing-rule"
                )
                await db.flush()
                missing_stop_result = await tools.list_configured_rule_definitions()
                assert missing_stop_result["evaluation"]["status"] == "unavailable"
                rule_evaluation.after_state["rule_results"][1]["stopped_by_rule_id"] = "rule-active"
                rule_evaluation.after_state["rule_results"][0]["stop_processing"] = False
                await db.flush()
                nonstopping_rule_result = await tools.list_configured_rule_definitions()
                assert nonstopping_rule_result["evaluation"]["status"] == "unavailable"

                rows = await case_source_rows(db, case, ["Rule definition"])
                assert evidence_for_requirement("Rule definition", rows) == [
                    {"source_record_id": "rule-active", "source_system": "Configured audit rule"}
                ]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_transaction_rule_context_separates_detection_from_current_release(monkeypatch):
    from types import SimpleNamespace as NS

    from integrations.ontology.audit_controls import AuditRulesUnavailable
    from integrations.ontology.ontology_integration import integration

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="case-high-value",
                    case_number="CASE-HIGH-VALUE",
                    case_type="High-value sale",
                    business_date=DAY,
                    store_id="S1",
                )
                exception = DBException(
                    id="exception-high-value",
                    case_id=case.id,
                    exception_type="HIGH_VALUE_ORDER",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="rule",
                    detection_rule_id="NSA-TXN-HIGH-VALUE",
                    detection_rule_name="High-value sale review",
                    exception_amount=Decimal("5001.00"),
                    estimated_exposure=Decimal("5001.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                negative_price_exception = DBException(
                    id="exception-negative-price",
                    case_id=case.id,
                    exception_type="NEGATIVE_SELLING_PRICE",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="rule",
                    detection_rule_id="NSA-POS-NEGATIVE-PRICE",
                    detection_rule_name="Negative Sale price review",
                    exception_amount=Decimal("7.00"),
                    estimated_exposure=Decimal("7.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                db.add_all([case, exception, negative_price_exception])
                await db.flush()
                current_rule = NS(
                    id="NSA-TXN-HIGH-VALUE",
                    name="High-value sale review",
                    error_code="HIGH_VALUE_ORDER",
                    record_type="Sale",
                    conditions=({"field": "signed_amount", "operator": "gt", "value": "5000"},),
                    match_mode="Match",
                    evaluation_scope="Transaction",
                    start_date=None,
                    end_date=None,
                    location_traits=(),
                    execution_order=140,
                    stop_processing=False,
                    owner="Sales Audit",
                    revision=3,
                    enabled=True,
                    status="Active",
                )
                negative_price_rule = NS(
                    id="NSA-POS-NEGATIVE-PRICE",
                    name="Negative Sale price review",
                    error_code="NEGATIVE_SELLING_PRICE",
                    record_type="Sale",
                    conditions=(
                        {"field": "unit_price", "operator": "lt", "value": "0"},
                    ),
                    match_mode="Match",
                    evaluation_scope="TransactionLine",
                    start_date=None,
                    end_date=None,
                    location_traits=(),
                    execution_order=150,
                    stop_processing=False,
                    owner="Sales Audit",
                    revision=1,
                    enabled=True,
                    status="Active",
                )
                monkeypatch.setattr(
                    integration,
                    "audit_controls",
                    lambda: NS(
                        release_id=21,
                        transaction_rules=(current_rule, negative_price_rule),
                    ),
                )

                tools = EvidenceTools(db, case)
                result = await tools.list_configured_transaction_rule_context()
                assert result["status"] == "current_release_available"
                assert result["case_scope"] == {
                    "store_id": "S1",
                    "business_date": DAY,
                }
                finding = result["findings"][0]
                assert finding["exception_source_record_id"] == exception.id
                assert finding["detected_rule_id"] == "NSA-TXN-HIGH-VALUE"
                assert finding["current_rule_status"] == "matching_rule_id_and_error_code"
                assert finding["current_rules"][0]["conditions"] == [
                    {"field": "signed_amount", "operator": "gt", "value": "5000"}
                ]
                negative_finding = next(
                    row
                    for row in result["findings"]
                    if row["exception_type"] == "NEGATIVE_SELLING_PRICE"
                )
                assert (
                    negative_finding["current_rule_status"]
                    == "matching_rule_id_and_error_code"
                )
                assert negative_finding["current_rules"][0]["record_type"] == "Sale"
                assert (
                    negative_finding["current_rules"][0]["source_record_id"] in tools.seen_ids
                )
                source_rows = await case_source_rows(db, case, ["Approved rule"])
                assert {row["error_code"] for row in source_rows.configured_transaction_rules} == {
                    "HIGH_VALUE_ORDER",
                    "NEGATIVE_SELLING_PRICE",
                }
                approved_rule_evidence = evidence_for_requirement(
                    "Approved rule", source_rows, exception_type="NEGATIVE_SELLING_PRICE"
                )
                assert approved_rule_evidence[0]["source_record_id"] == (
                    "ontology-transaction-rule:21:NSA-POS-NEGATIVE-PRICE"
                )
                assert approved_rule_evidence[0]["historical_application"].endswith(
                    "historical application is unverified."
                )
                assert (
                    "does not establish the historical rule revision"
                    in result["historical_revision_warning"]
                )
                assert exception.id in tools.seen_ids
                assert finding["current_rules"][0]["source_record_id"] in tools.seen_ids

                current_rule.id = "NSA-TXN-HIGH-VALUE-REVISION-2"
                replaced = await tools.list_configured_transaction_rule_context()
                assert (
                    replaced["findings"][0]["current_rule_status"]
                    == "same_error_code_different_rule_id"
                )
                current_rule.error_code = "OTHER_CODE"
                missing = await tools.list_configured_transaction_rule_context()
                assert (
                    missing["findings"][0]["current_rule_status"]
                    == "no_current_rule_for_error_code"
                )

                monkeypatch.setattr(
                    integration,
                    "audit_controls",
                    lambda: (_ for _ in ()).throw(AuditRulesUnavailable("no release")),
                )
                unavailable = await tools.list_configured_transaction_rule_context()
                assert unavailable["status"] == "current_release_unavailable"
                assert unavailable["findings"][0]["detected_rule_id"] == "NSA-TXN-HIGH-VALUE"
                assert unavailable["findings"][0]["current_rules"] == []
        finally:
            await engine.dispose()

    asyncio.run(run())
