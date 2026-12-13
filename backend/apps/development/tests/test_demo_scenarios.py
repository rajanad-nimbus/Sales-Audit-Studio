import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.audit.models import AuditEvent
from apps.cases.models import Case, ExceptionTransaction, Recommendation
from apps.cases.models import Exception as AuditException
from apps.controls.foundation.models import FoundationReference
from apps.development.routes import demo_scenario_comparison, list_demo_scenarios
from apps.development.seed_audit_scenarios import (
    backfill_demo_store_days,
    demo_case_type,
    demo_scenario_currency,
    ensure_demo_case_transaction_lineage,
    ensure_demo_duplicate_resolution,
    ensure_demo_foundation_reference,
    ensure_demo_operator_references,
    ensure_demo_recommendation,
    ensure_demo_store_day,
    ensure_demo_store_trait,
    ensure_exchange_demo,
    ensure_existing_demo_operator_ids,
    ensure_existing_demo_shopify_revisions,
    ensure_existing_demo_tenders,
    ensure_successful_split_tender_demo,
)
from apps.ingest.models import SourceRecord
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.service import get_day
from apps.transactions.detail_routes import transaction_detail
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionLine,
    TransactionTender,
)
from fastapi import HTTPException
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_successful_split_tender_demo_is_standalone_balanced_and_idempotent(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": True})

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                assert await ensure_successful_split_tender_demo(db)
                assert not await ensure_successful_split_tender_demo(db)

                detail = await transaction_detail(
                    "DEMO-TX-SPLIT-001",
                    db=db,
                    _={"user": "auditor@example.com", "role": "analyst"},
                )
                assert detail["detail"]["status"] == "Balanced"
                assert detail["detail"]["totals"]["net"] == Decimal("20.00")
                assert detail["detail"]["totals"]["tendered"] == Decimal("20.00")
                assert [row["tender_type"] for row in detail["detail"]["tenders"]] == [
                    "Card",
                    "Cash",
                ]
                pos_transaction = await db.get(CanonicalTransaction, "DEMO-TX-SPLIT-001")
                processor_transaction = (
                    await db.execute(
                        select(CanonicalTransaction)
                        .join(
                            SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id
                        )
                        .where(
                            SourceRecord.source_system == "Processor",
                            SourceRecord.source_record_id == "DEMO-PRC-SPLIT-001",
                        )
                    )
                ).scalar_one()
                assert pos_transaction.reconciliation_status == "Matched"
                assert processor_transaction.reconciliation_status == "Matched"
                assert processor_transaction.signed_amount == Decimal("12.00")
                open_cases = (
                    (
                        await db.execute(
                            select(Case).where(
                                Case.store_id == "DEMO-SPLIT-TENDER",
                                Case.business_date == "2026-10-01",
                                Case.status == "Open",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert open_cases == [], [case.case_type for case in open_cases]
                assert detail["detail"]["totals"]["gross"] == Decimal("20.00")
                assert detail["errors"] == []
                assert detail["source"]["source_record_id"] == "POS-RECEIPT-DEMO-SPLIT-001"
                store_day = await db.get(StoreDay, "DEMO-DAY-SPLIT-001")
                assert store_day.audit_version >= 1
                assert store_day.status == "Closed"
                totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.store_day_id == store_day.id,
                                AuditTotal.audit_version == store_day.audit_version,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert any(
                    row.total_name == "POS Net" and row.calculated_amount == Decimal("20.00")
                    for row in totals
                )
                assert {
                    row.dimension_key: row.calculated_amount
                    for row in totals
                    if row.total_name == "POS Net" and row.level == "Tender"
                } == {"Card": Decimal("12.00"), "Cash": Decimal("8.00")}
                readiness_cases = (
                    (
                        await db.execute(
                            select(Case).where(
                                Case.store_id == store_day.store_id,
                                Case.business_date == store_day.business_date,
                                Case.case_type == "Store Day Not Ready",
                                Case.status != "Closed",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert readiness_cases == []
                completed_runs = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.event_type == "RECONCILIATION_RUN_COMPLETED"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert completed_runs
                close_events = (
                    (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.event_type == "STORE_DAY_CLOSED",
                                AuditEvent.object_id == store_day.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert any(event.actor == "store-day-agent" for event in close_events)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_exchange_demo_shows_grouped_sale_and_return_with_source_lineage():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                assert await ensure_exchange_demo(db)
                await db.commit()
                assert not await ensure_exchange_demo(db)

                returned = await transaction_detail(
                    "DEMO-TX-EXCHANGE-RETURN",
                    db=db,
                    _={"user": "auditor@example.com", "role": "analyst"},
                )
                group = returned["exchange_group"]
                assert group["source_transaction_group_id"] == "DEMO-POS-EXCHANGE-001"
                assert {row["transaction_type"] for row in group["components"]} == {
                    "Sale",
                    "Return",
                }
                assert returned["returns"]["original"]["id"] == "DEMO-TX-EXCHANGE-ORIGINAL"
                replacement_sale = await transaction_detail(
                    "DEMO-TX-EXCHANGE-SALE",
                    db=db,
                    _={"user": "auditor@example.com", "role": "analyst"},
                )
                assert replacement_sale["exchange_group"] == group
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_existing_split_tender_demo_is_idempotent_without_current_rule_release(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setattr(integration, "status", lambda: {"ready": True})

    async def fail_if_refreshed():
        raise AssertionError("an existing demo transaction must not refresh ontology")

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                assert await ensure_successful_split_tender_demo(db)
                monkeypatch.setattr(integration, "status", lambda: {"ready": False})
                monkeypatch.setattr(integration, "refresh", fail_if_refreshed)
                assert not await ensure_successful_split_tender_demo(db)
                assert await db.get(CanonicalTransaction, "DEMO-TX-SPLIT-001") is not None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_successful_split_tender_demo_refuses_to_write_without_approved_rules(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    async def no_release_loaded():
        return frozenset()

    monkeypatch.setattr(integration, "status", lambda: {"ready": False})
    monkeypatch.setattr(integration, "refresh", no_release_loaded)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                with pytest.raises(RuntimeError, match="approved Sales Audit rule release"):
                    await ensure_successful_split_tender_demo(db)
                assert await db.get(CanonicalTransaction, "DEMO-TX-SPLIT-001") is None
                assert await db.get(StoreDay, "DEMO-DAY-SPLIT-001") is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_finance_posting_scenarios_are_seeded_as_references_not_audit_work_items():
    assert (
        demo_case_type({"id": "gl-variance-demo", "exception_type": "GL_VARIANCE"})
        == "Finance posting reference"
    )
    assert (
        demo_case_type({"id": "missing-gl-demo", "exception_type": "MISSING_GL_POSTING"})
        == "Finance posting reference"
    )
    assert (
        demo_case_type(
            {
                "id": "configured-rule-demo",
                "exception_type": "CONFIGURED_RULE_VARIANCE",
                "configured_rules": [{"name": "Cash control variance"}],
            }
        )
        == "Rule breach: Cash control variance"
    )
    assert (
        demo_case_type({"id": "sku-demo", "exception_type": "SKU_NOT_FOUND"}) == "Product not found"
    )
    assert (
        demo_case_type({"id": "tender-demo", "exception_type": "TENDER_MISSING"})
        == "Missing Tender"
    )


def test_demo_case_currency_is_explicit_and_mixed_currency_stays_unset():
    assert demo_scenario_currency({"records": [{"currency": None}]}) == "USD"
    assert demo_scenario_currency({"records": [], "totals": []}) == "USD"
    assert demo_scenario_currency({"records": [{"currency": "USD"}, {"currency": "EUR"}]}) is None


def test_demo_exact_duplicate_resolution_is_idempotent_and_auditable():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="demo-duplicate-case",
                    case_number="DEMO-DUPLICATE",
                    case_type="Duplicate Sales",
                    business_date="2026-10-01",
                    store_id="DEMO-STORE",
                    status="Open",
                    investigation_status="Pending",
                )
                db.add(case)
                for transaction_id, reference, minute, disposition in (
                    ("original", "PAY-ORIGINAL", 0, "Open"),
                    ("copy", "PAY-COPY", 1, "Open"),
                ):
                    timestamp = datetime(2026, 10, 1, 10, minute, tzinfo=UTC)
                    db.add(
                        CanonicalTransaction(
                            id=transaction_id,
                            business_date="2026-10-01",
                            transaction_date=timestamp,
                            event_timestamp=timestamp,
                            processing_timestamp=timestamp,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="pos",
                            signed_amount=Decimal("25.00"),
                            store_id="DEMO-STORE",
                            channel_id="demo",
                            payment_reference=reference,
                            register_id="R1",
                            transaction_number="T9",
                            disposition=disposition,
                        )
                    )
                await db.flush()
                scenario = {
                    "demo_agent_resolution": {
                        "original_record_index": 0,
                        "copy_record_index": 1,
                    },
                    "records": [
                        {"ref": "PAY-ORIGINAL"},
                        {"ref": "PAY-COPY", "disposition": "Open"},
                    ],
                }

                assert await ensure_demo_duplicate_resolution(db, case, scenario)
                assert not await ensure_demo_duplicate_resolution(db, case, scenario)
                await db.refresh(case)
                assert case.status == "Closed"
                assert case.investigation_status == "Auto-Resolved"
                copy = await db.get(CanonicalTransaction, "copy")
                assert copy.disposition == "Duplicate"
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.case_id == case.id,
                            AuditEvent.event_type == "DUPLICATE_SALE_EXCLUDED",
                        )
                    )
                ).scalar_one()
                assert event.object_id == "copy"
                assert "Synthetic demo" not in event.action_description
                assert "9 fingerprint checks" in event.action_description
                assert event.after_state["original_transaction_id"] == "original"
                assert event.after_state["synthetic"] is True
                assert event.after_state["matched_fields"]

                case.status, case.investigation_status = "Open", "Pending"
                copy.disposition = "Open"
                await db.flush()
                assert not await ensure_demo_duplicate_resolution(db, case, scenario)
                await db.refresh(case)
                await db.refresh(copy)
                assert case.status == "Open"
                assert case.investigation_status == "Pending"
                assert copy.disposition == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_foundation_reference_seed_is_idempotent_for_shared_products():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                values = {
                    "category": "Item",
                    "code": "D335774F58F-SKU-KNOWN",
                    "name": "Demo known Product",
                    "active": True,
                    "attributes": {},
                    "updated_at": datetime(2026, 10, 1, tzinfo=UTC),
                }
                assert await ensure_demo_foundation_reference(db, **values)
                assert not await ensure_demo_foundation_reference(db, **values)
                await db.commit()
                references = (
                    (
                        await db.execute(
                            select(FoundationReference).where(
                                FoundationReference.category == "Item",
                                FoundationReference.code == values["code"],
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(references) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_operator_reference_seed_is_idempotent_and_uses_generic_categories():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                scenario = {
                    "register_references": [
                        {"code": "REG-1", "name": "Register 1", "active": True}
                    ],
                    "cashier_references": [
                        {"code": "CASHIER-1", "name": "Cashier 1", "active": True}
                    ],
                }
                seeded_at = datetime(2026, 10, 1, tzinfo=UTC)
                assert await ensure_demo_operator_references(
                    db, key="OPERATOR-CASE", scenario=scenario, updated_at=seeded_at
                )
                assert not await ensure_demo_operator_references(
                    db, key="OPERATOR-CASE", scenario=scenario, updated_at=seeded_at
                )
                await db.commit()
                references = (await db.execute(select(FoundationReference))).scalars().all()
                assert {(row.category, row.code) for row in references} == {
                    ("Register", "REG-1"),
                    ("Cashier", "CASHIER-1"),
                }
                assert all(row.name.startswith("Demo OPERATOR-CASE:") for row in references)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_existing_demo_transactions_backfill_register_and_cashier_ids():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                day = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="case-operators",
                    case_number="DEMO-SC-OPERATORS",
                    case_type="Register not found",
                    business_date="2026-10-01",
                    store_id="DEMO-OPERATORS",
                )
                exception = AuditException(
                    id="exception-operators",
                    case_id=case.id,
                    exception_type="REGISTER_NOT_FOUND",
                    exception_family="Transaction",
                    source_system="POS",
                    detection_origin="Demo scenario",
                    detection_rule_id="DEMO-REGISTER_NOT_FOUND",
                    exception_amount=Decimal("12.00"),
                    estimated_exposure=Decimal("12.00"),
                    severity="High",
                    confidence="High",
                    close_impact="No",
                )
                transaction = CanonicalTransaction(
                    id="transaction-operators",
                    business_date="2026-10-01",
                    transaction_date=day,
                    event_timestamp=day,
                    processing_timestamp=day,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    signed_amount=Decimal("12.00"),
                    store_id=case.store_id,
                    channel_id="demo",
                    payment_reference="receipt-register-unknown",
                )
                db.add_all([case, exception, transaction])
                await db.flush()
                db.add(
                    ExceptionTransaction(exception_id=exception.id, transaction_id=transaction.id)
                )
                await db.flush()
                scenario = {
                    "records": [
                        {
                            "ref": "receipt-register-unknown",
                            "amount": "12.00",
                            "register_id": "REG-UNKNOWN",
                            "cashier_id": "CASHIER-1",
                        }
                    ]
                }
                assert await ensure_existing_demo_operator_ids(db, case.id, scenario)
                await db.flush()
                await db.refresh(transaction)
                assert transaction.register_id == "REG-UNKNOWN"
                assert transaction.cashier_id == "CASHIER-1"
                assert not await ensure_existing_demo_operator_ids(db, case.id, scenario)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_store_trait_seed_is_idempotent():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                values = {"store_id": "DEMO-STORE", "location_trait": "DEMO-TRAIT"}
                assert await ensure_demo_store_trait(db, **values)
                assert not await ensure_demo_store_trait(db, **values)
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_store_timezone_reference_is_isolated_and_idempotent():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                scenario = {
                    "store_references": [
                        {
                            "case_store": True,
                            "name": "West Coast store",
                            "attributes": {"iana_timezone": "America/Los_Angeles"},
                        }
                    ]
                }
                assert await ensure_demo_operator_references(
                    db,
                    key="FUTUREDATE",
                    scenario=scenario,
                    updated_at=datetime(2026, 10, 1, tzinfo=UTC),
                    case_store_id="DEMO-FUTUREDATE",
                )
                await db.flush()
                reference = await db.scalar(
                    select(FoundationReference).where(
                        FoundationReference.category == "Store",
                        FoundationReference.code == "DEMO-FUTUREDATE",
                    )
                )
                assert reference.attributes["iana_timezone"] == "America/Los_Angeles"
                assert not await ensure_demo_operator_references(
                    db,
                    key="FUTUREDATE",
                    scenario=scenario,
                    updated_at=datetime(2026, 10, 1, tzinfo=UTC),
                    case_store_id="DEMO-FUTUREDATE",
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_case_store_day_is_created_without_fabricating_totals_and_is_idempotent():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                day, created = await ensure_demo_store_day(
                    db, store_id="DEMO-UNKNOWN-PRODUCT", business_date="2026-10-01"
                )
                assert created
                assert day.status == "Open"
                assert day.audit_version == 0
                assert day.totals_stale is True
                total_rows = (await db.execute(select(AuditTotal))).scalars().all()
                assert total_rows == []
                assert (await get_day(db, "DEMO-UNKNOWN-PRODUCT", "2026-10-01")).id == day.id

                same_day, created_again = await ensure_demo_store_day(
                    db, store_id="DEMO-UNKNOWN-PRODUCT", business_date="2026-10-01"
                )
                assert not created_again
                assert same_day.id == day.id

                configured_day, configured_created = await ensure_demo_store_day(
                    db,
                    store_id="DEMO-CONFIGURED-DAY",
                    business_date="2026-10-01",
                    day_config={"audit_version": 3, "status": "Auditing", "totals_stale": False},
                )
                assert configured_created
                assert configured_day.audit_version == 3
                assert configured_day.status == "Auditing"
                assert configured_day.totals_stale is False
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_store_day_backfill_only_updates_existing_scenario_cases():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                scenario_id = "sku_not_found-pos-code-absent-from-applied-catalog"
                key = hashlib.sha256(scenario_id.encode()).hexdigest()[:16].upper()
                case = Case(
                    id="existing-unknown-product-case",
                    case_number=f"DEMO-SC-{key}",
                    case_type="Product not found",
                    business_date="2026-10-01",
                    store_id="DEMO-UNKNOWN-PRODUCT",
                )
                db.add(case)
                await db.flush()
                scenarios = [
                    {"id": scenario_id},
                    {"id": "not-loaded-scenario"},
                ]

                assert await backfill_demo_store_days(db, scenarios) == 1
                day = await get_day(db, case.store_id, case.business_date)
                assert day.status == "Open"
                assert day.totals_stale is True
                assert await backfill_demo_store_days(db, scenarios) == 0
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_seeded_product_case_recommendation_keeps_resolution_human_gated():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="recommendation-case",
                    case_number="DEMO-SC-RECOMMENDATION",
                    case_type="Item Not Found",
                    business_date="2026-10-01",
                    store_id="DEMO-STORE",
                )
                db.add(case)
                await db.flush()
                scenario = {
                    "id": "sku_not_found-reference-updated-after-case-detection",
                    "exception_type": "SKU_NOT_FOUND",
                    "amount": "8.00",
                    "expected_recommendation_action": "Manual Review",
                    "expected_recommendation_workflow": (
                        "Correct to a confirmed Product or have the Product steward create it in ERP and sync it; then revalidate, recalculate totals, and re-audit."
                    ),
                }
                assert await ensure_demo_recommendation(db, case, scenario)
                assert not await ensure_demo_recommendation(db, case, scenario)
                recommendation = (
                    await db.execute(
                        select(Recommendation).where(Recommendation.case_id == case.id)
                    )
                ).scalar_one()
                assert recommendation.action_class == "Manual Review"
                assert recommendation.disposition_type == "Correction"
                assert recommendation.confidence == "Low"
                assert recommendation.financial_impact == Decimal("8.00")
                assert "confirmed Product" in recommendation.expected_workflow
                assert "Product steward" in recommendation.expected_workflow
                assert "ERP and sync" in recommendation.expected_workflow
                assert "revalidate" in recommendation.expected_workflow
                scenario["expected_recommendation_workflow"] = "Updated approved business guidance."
                assert await ensure_demo_recommendation(db, case, scenario)
                assert not await ensure_demo_recommendation(db, case, scenario)
                await db.refresh(recommendation)
                assert recommendation.expected_workflow == "Updated approved business guidance."
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_partial_capture_seed_refreshes_only_an_unacted_proposal():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="partial-capture-case",
                    case_number="DEMO-SC-PARTIAL-CAPTURE",
                    case_type="Amount Mismatch",
                    business_date="2026-10-01",
                    store_id="DEMO-STORE",
                )
                db.add(case)
                await db.flush()
                recommendation = Recommendation(
                    id="partial-capture-recommendation",
                    case_id=case.id,
                    investigation_id="demo-scenario-partial-capture",
                    disposition_type="Correction",
                    action_class="Governed Adjustment",
                    expected_workflow="Apply a governed adjustment to align the sale and capture.",
                    financial_impact=Decimal("4.50"),
                    confidence="High",
                    status="Proposed",
                )
                db.add(recommendation)
                await db.flush()
                scenario = {
                    "id": "amount-mismatch-processor-reports-partial-capture",
                    "exception_type": "AMOUNT_MISMATCH",
                    "amount": "4.50",
                    "expected_recommendation_action": "Manual Review",
                    "expected_recommendation_workflow": (
                        "Keep the POS sale unchanged and route the unresolved partial capture "
                        "to the payment settlement owner."
                    ),
                }

                assert await ensure_demo_recommendation(db, case, scenario)
                await db.refresh(recommendation)
                assert recommendation.action_class == "Manual Review"
                assert recommendation.disposition_type == "Escalation"
                assert recommendation.confidence == "Low"
                assert recommendation.expected_workflow == scenario["expected_recommendation_workflow"]
                assert recommendation.status == "Proposed"

                recommendation.status = "Approved"
                recommendation.action_class = "Approved Adjustment"
                await db.flush()
                assert not await ensure_demo_recommendation(db, case, scenario)
                await db.refresh(recommendation)
                assert recommendation.action_class == "Approved Adjustment"
                assert recommendation.status == "Approved"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_pos_sent_unknown_product_recommendation_explains_both_reviewed_paths():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="unknown-pos-product-case",
                    case_number="DEMO-SC-UNKNOWN-PRODUCT",
                    case_type="Item Not Found",
                    business_date="2026-10-01",
                    store_id="DEMO-STORE",
                )
                db.add(case)
                await db.flush()
                scenario = {
                    "id": "sku_not_found-pos-code-absent-from-applied-catalog",
                    "exception_type": "SKU_NOT_FOUND",
                    "amount": "8.00",
                    "expected_recommendation_action": "Manual Review",
                    "expected_recommendation_workflow": (
                        "Confirm the POS Product code against receipt/source evidence. If the POS code is wrong, "
                        "propose a governed correction to a confirmed active Product. If the code is valid but "
                        "missing, have the Product steward create it in ERP and sync it before revalidation. "
                        "Recalculate totals and rerun audit; keep the case open until every affected line passes. "
                        "Do not guess a replacement."
                    ),
                }

                assert await ensure_demo_recommendation(db, case, scenario)
                recommendation = (
                    await db.execute(
                        select(Recommendation).where(Recommendation.case_id == case.id)
                    )
                ).scalar_one()
                assert recommendation.action_class == "Manual Review"
                assert "receipt/source evidence" in recommendation.expected_workflow
                assert "governed correction" in recommendation.expected_workflow
                assert "confirmed active Product" in recommendation.expected_workflow
                assert "Product steward create it in ERP and sync it" in recommendation.expected_workflow
                assert "Recalculate totals and rerun audit" in recommendation.expected_workflow
                assert "Do not guess" in recommendation.expected_workflow
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_existing_unknown_product_demo_case_gets_balanced_tender_once():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="case-1",
                    case_number="DEMO-SC-335774F58FE11EF6",
                    case_type="Scenario demonstration",
                    business_date="2026-10-01",
                    store_id="DEMO-335774F58FE11EF6",
                )
                exception = AuditException(
                    id="exception-1",
                    case_id=case.id,
                    exception_type="SKU_NOT_FOUND",
                    exception_family="Item",
                    source_system="POS",
                    detection_origin="Demo scenario",
                    detection_rule_id="DEMO-SKU_NOT_FOUND",
                    exception_amount=Decimal("8.00"),
                    estimated_exposure=Decimal("8.00"),
                    severity="High",
                    confidence="High",
                    close_impact="No",
                )
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                payload = json.dumps(
                    {"receipt_id": "receipt-unknown-item", "item_code": "D335774F58F-SKU-NEW"}
                ).encode()
                source = SourceRecord(
                    id="source-1",
                    source_system="POS",
                    source_version="demo",
                    source_record_id="source-pos-1",
                    delivery_id="DEMO-335774F58FE11EF6",
                    payload=payload,
                    payload_hash=hashlib.sha256(payload).hexdigest(),
                    received_at=now,
                    source_event_time=now,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="transaction-1",
                    source_record_id=source.id,
                    business_date="2026-10-01",
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="demo",
                    signed_amount=Decimal("8.00"),
                    store_id=case.store_id,
                    currency="USD",
                    channel_id="demo",
                    payment_reference="receipt-unknown-item",
                )
                db.add_all([case, exception, source, transaction])
                await db.flush()
                db.add(
                    ExceptionTransaction(exception_id=exception.id, transaction_id=transaction.id)
                )
                await db.commit()

                scenario = {
                    "id": "sku_not_found-pos-code-absent-from-applied-catalog",
                    "records": [
                        {
                            "amount": "8.00",
                            "ref": "receipt-unknown-item",
                            "payload": {
                                "tenders": [
                                    {
                                        "type": "Cash",
                                        "amount": "8.00",
                                        "reference": "receipt-unknown-item",
                                    }
                                ]
                            },
                            "tenders": [
                                {
                                    "type": "Cash",
                                    "amount": "8.00",
                                    "reference": "receipt-unknown-item",
                                }
                            ],
                        }
                    ],
                }
                assert await ensure_existing_demo_tenders(db, case.id, scenario)
                assert not await ensure_existing_demo_tenders(db, case.id, scenario)
                assert await ensure_demo_case_transaction_lineage(db, case)
                assert not await ensure_demo_case_transaction_lineage(db, case)
                assert case.currency == "USD"
                detail = await transaction_detail(
                    transaction.id, db=db, _={"user": "auditor@example.com", "role": "finance"}
                )
                assert [error["code"] for error in detail["errors"]] == ["SKU_NOT_FOUND"]
                tender = (
                    await db.execute(
                        select(TransactionTender).where(
                            TransactionTender.transaction_id == transaction.id
                        )
                    )
                ).scalar_one()
                assert tender.tender_type == "Cash"
                assert tender.amount == Decimal("8.00")
                assert json.loads(source.payload)["tenders"] == scenario["records"][0]["tenders"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_late_product_case_preserves_complete_original_sale_evidence():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="late-product-case",
                    case_number="DEMO-SC-LATE-PRODUCT",
                    case_type="Scenario demonstration",
                    business_date="2026-10-01",
                    store_id="DEMO-LATE-PRODUCT",
                    currency="USD",
                )
                exception = AuditException(
                    id="late-product-exception",
                    case_id=case.id,
                    exception_type="SKU_NOT_FOUND",
                    exception_family="Product",
                    source_system="POS",
                    detection_origin="Demo scenario",
                    detection_rule_id="DEMO-SKU_NOT_FOUND",
                    exception_amount=Decimal("8.00"),
                    estimated_exposure=Decimal("8.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                source_payload = {"receipt_id": "receipt-late-product"}
                source = SourceRecord(
                    id="late-product-source",
                    source_system="POS",
                    source_version="demo",
                    source_record_id="late-product-source-record",
                    delivery_id="DEMO-LATE-PRODUCT",
                    payload=json.dumps(source_payload).encode(),
                    payload_hash=hashlib.sha256(json.dumps(source_payload).encode()).hexdigest(),
                    received_at=now,
                    source_event_time=now,
                    status="Processed",
                )
                transaction = CanonicalTransaction(
                    id="late-product-transaction",
                    source_record_id=source.id,
                    business_date="2026-10-01",
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="pos-map-v1",
                    signed_amount=Decimal("8.00"),
                    store_id=case.store_id,
                    currency="USD",
                    channel_id="demo",
                    payment_reference="receipt-late-product",
                )
                db.add_all([case, exception, source, transaction])
                await db.flush()
                db.add_all(
                    [
                        ExceptionTransaction(
                            exception_id=exception.id, transaction_id=transaction.id
                        ),
                        TransactionLine(
                            id="late-product-line",
                            transaction_id=transaction.id,
                            line_no=1,
                            item_code="D-LATE-SKU",
                            quantity=Decimal("1"),
                            unit_price=Decimal("8.00"),
                            gross_amount=Decimal("8.00"),
                            tax_rate=Decimal("0"),
                            tax_amount=Decimal("0"),
                        ),
                    ]
                )
                await db.flush()
                scenario = {
                    "id": "sku_not_found-reference-updated-after-case-detection",
                    "records": [
                        {
                            "amount": "8.00",
                            "ref": "receipt-late-product",
                            "payload": {
                                "receipt_id": "receipt-late-product",
                                "lines": [
                                    {
                                        "item_code": "D-LATE-SKU",
                                        "quantity": "1",
                                        "unit_price": "8.00",
                                        "gross_amount": "8.00",
                                    }
                                ],
                                "tenders": [
                                    {
                                        "tender_type": "Cash",
                                        "amount": "8.00",
                                        "reference": "receipt-late-product",
                                    }
                                ],
                            },
                            "tenders": [
                                {
                                    "type": "Cash",
                                    "amount": "8.00",
                                    "reference": "receipt-late-product",
                                }
                            ],
                        }
                    ],
                }

                assert await ensure_existing_demo_tenders(db, case.id, scenario)
                assert not await ensure_existing_demo_tenders(db, case.id, scenario)
                assert await ensure_demo_case_transaction_lineage(db, case)
                saved_payload = json.loads(source.payload)
                assert saved_payload["lines"][0]["item_code"] == "D-LATE-SKU"
                assert saved_payload["tenders"][0]["tender_type"] == "Cash"
                detail = await transaction_detail(
                    transaction.id, db=db, _={"user": "auditor@example.com", "role": "finance"}
                )
                assert [error["code"] for error in detail["errors"]] == ["SKU_NOT_FOUND"]
                assert detail["detail"]["tenders"][0]["amount"] == Decimal("8.00")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_existing_shopify_revision_demo_case_backfills_quarantined_source_once():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="revision-case",
                    case_number="DEMO-SC-REVISION",
                    case_type="Demo",
                    business_date="2026-10-01",
                    store_id="DEMO-REVISION",
                )
                exception = AuditException(
                    id="revision-exception",
                    case_id=case.id,
                    exception_type="SHOPIFY_ORDER_REVISION_REVIEW",
                    exception_family="Shopify",
                    source_system="Shopify",
                    detection_origin="Demo scenario",
                    detection_rule_id="demo-revision",
                    exception_amount=Decimal("10"),
                    estimated_exposure=Decimal("10"),
                    severity="High",
                    confidence="High",
                    close_impact="No",
                )
                source = SourceRecord(
                    id="revision-original",
                    source_system="Shopify",
                    source_version="demo",
                    source_record_id="order-1",
                    delivery_id="original",
                    payload=json.dumps({"source_record_id": "order-1"}).encode(),
                    payload_hash="original",
                    received_at=now,
                    source_event_time=now,
                )
                transaction = CanonicalTransaction(
                    id="revision-transaction",
                    source_record_id=source.id,
                    business_date="2026-10-01",
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date="2026-10-01",
                    transaction_type="Sale",
                    source_lineage="Shopify",
                    signed_amount=Decimal("10"),
                    store_id=case.store_id,
                    currency="USD",
                    channel_id="demo",
                    payment_reference="order-1",
                )
                db.add_all([case, exception, source, transaction])
                await db.flush()
                db.add(
                    ExceptionTransaction(exception_id=exception.id, transaction_id=transaction.id)
                )
                await db.commit()
                scenario = {
                    "id": "shopify-revision-demo",
                    "records": [{"ref": "order-1", "type": "Sale"}],
                    "shopify_order_revisions": [
                        {
                            "id": "revision-source",
                            "received_at": now.isoformat(),
                            "payload": {
                                "source_record_id": "order-1",
                                "event_time": now.isoformat(),
                                "amount": "12",
                            },
                        }
                    ],
                }
                assert await ensure_existing_demo_shopify_revisions(db, case.id, scenario)
                await db.commit()
                assert not await ensure_existing_demo_shopify_revisions(db, case.id, scenario)
                revision = await db.get(SourceRecord, "revision-source")
                assert revision.status == "Quarantined"
                assert revision.source_record_id == source.source_record_id == "order-1"
                assert (
                    revision.quarantine_reason
                    == "Conflicting resubmission: same record id, different payload"
                )
                links = (
                    (
                        await db.execute(
                            select(ExceptionTransaction).where(
                                ExceptionTransaction.exception_id == exception.id,
                                ExceptionTransaction.transaction_id == transaction.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(links) == 1
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_scenario_index_respects_store_scope_and_reports_actual_runs():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for number, store in [("one", "S1"), ("two", "S2")]:
                    db.add(
                        Case(
                            id=number,
                            case_number=f"DEMO-SC-{number}",
                            case_type="Rule breach: Demo"
                            if number == "one"
                            else "Scenario demonstration",
                            business_date="2026-10-01",
                            store_id=store,
                            investigation_status="Awaiting Evidence"
                            if number == "one"
                            else "Pending",
                        )
                    )
                    db.add(
                        AuditException(
                            id=f"e-{number}",
                            case_id=number,
                            exception_type="DUPLICATE_SALES",
                            exception_family="Audit",
                            source_system="POS",
                            detection_origin="Demo scenario",
                            detection_rule_id="demo",
                            exception_amount=Decimal("10"),
                            estimated_exposure=Decimal("10"),
                            severity="High",
                            confidence="High",
                            close_impact="No",
                        )
                    )
                    db.add(
                        AuditEvent(
                            id=f"create-{number}",
                            event_type="DEMO_SCENARIO_CREATED",
                            actor="demo.seed",
                            object_type="Case",
                            object_id=number,
                            case_id=number,
                            action_description="Demo loaded",
                            after_state={
                                "scenario_id": "tax-mismatch-current-code-without-historical-rate"
                                if number == "one"
                                else "duplicate-two"
                            },
                        )
                    )
                await db.flush()
                db.add(
                    AuditEvent(
                        id="run-one",
                        event_type="AGENT_RUN",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id="one",
                        case_id="one",
                        action_description="Agent run",
                        after_state={
                            "agent_run_id": "run-one",
                            "result": {
                                "summary": "Reviewed",
                                "hypotheses": [
                                    {"cause": "Tax amount edited", "verdict": "supported"}
                                ],
                            },
                        },
                    )
                )
                db.add(
                    Recommendation(
                        id="recommendation-one",
                        case_id="one",
                        investigation_id="investigation-one",
                        disposition_type="Awaiting Source Data",
                        action_class="Source Sync Recheck",
                        expected_workflow="Retrieve missing evidence",
                        financial_impact=Decimal("0"),
                        confidence="Low",
                        status="Proposed",
                    )
                )
                db.add(
                    Recommendation(
                        id="recommendation-newer-unlinked",
                        case_id="one",
                        investigation_id="investigation-unlinked",
                        disposition_type="Escalation",
                        action_class="Manual Review",
                        expected_workflow="Review another decision",
                        financial_impact=Decimal("0"),
                        confidence="Low",
                        status="Superseded",
                        created_at=datetime(2026, 10, 2, tzinfo=UTC),
                    )
                )
                db.add(
                    AuditEvent(
                        id="completed-one",
                        event_type="INVESTIGATION_COMPLETED",
                        actor="investigation-agent",
                        object_type="Case",
                        object_id="one",
                        case_id="one",
                        action_description="Recommendation linked to run",
                        after_state={
                            "agent_run_id": "run-one",
                            "investigation_id": "investigation-one",
                            "recommendation_id": "recommendation-one",
                            "recommendation_action": "Source Sync Recheck",
                        },
                    )
                )
                await db.commit()
                rows = await list_demo_scenarios(
                    db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )
                assert len(rows) == 1
                assert rows[0]["scenario"] == "tax-mismatch-current-code-without-historical-rate"
                assert rows[0]["agent_runs"] == 1
                assert rows[0]["specialist_runs"] == 0
                assert rows[0]["result_available"] is True
                assert rows[0]["actual_recommendation_action"] == "Source Sync Recheck"
                assert rows[0]["expectation_review"]["unsupported_claims"] == ["Tax amount edited"]
                assert rows[0]["expectation_review"]["state_mismatches"] == []
                comparison = await demo_scenario_comparison(
                    "one", db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )
                assert comparison["status"] == "review"
                assert comparison["state_mismatches"] == []

                rerouted_at = datetime.now(UTC)
                db.add_all(
                    [
                        AuditEvent(
                            id="specialist-routing-one",
                            event_type="SPECIALIST_ROUTING_PLAN",
                            actor="investigation-agent",
                            object_type="Case",
                            object_id="one",
                            case_id="one",
                            action_description="Routed current evidence to specialists",
                            after_state={"specialists": ["tax"]},
                            created_at=rerouted_at,
                        ),
                        AuditEvent(
                            id="specialist-result-one",
                            event_type="SPECIALIST_AGENT_RUN",
                            actor="tax-specialist",
                            object_type="Case",
                            object_id="one",
                            case_id="one",
                            action_description="Specialist returned a novel supported cause",
                            after_state={
                                "result": {
                                    "hypotheses": [
                                        {"cause": "Novel tax cause", "verdict": "supported"}
                                    ]
                                }
                            },
                            created_at=rerouted_at + timedelta(microseconds=1),
                        ),
                    ]
                )
                await db.commit()
                rerouted_rows = await list_demo_scenarios(
                    db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )
                assert rerouted_rows[0]["comparison_source"] == "specialist"
                assert rerouted_rows[0]["expectation_review"]["unlabeled_supported_claims"] == [
                    "Novel tax cause"
                ]
                specialist_comparison = await demo_scenario_comparison(
                    "one", db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )
                assert specialist_comparison["unlabeled_supported_claims"] == ["Novel tax cause"]

                case = await db.get(Case, "one")
                case.investigation_status = "Ready for Decision"
                recommendation = await db.get(Recommendation, "recommendation-one")
                recommendation.action_class = "Manual Review"
                await db.commit()
                mismatched = await demo_scenario_comparison(
                    "one", db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )
                assert mismatched["state_mismatches"] == [
                    "investigation status (expected Awaiting Evidence, got Ready for Decision)",
                    "recommendation action (expected Source Sync Recheck, got Manual Review)",
                ]
                with pytest.raises(HTTPException) as denied:
                    await demo_scenario_comparison(
                        "two", db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                    )
                assert denied.value.status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_demo_scenario_index_exposes_pos_status_suppression_expectations():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="status-suppressed",
                    case_number="DEMO-SC-STATUS-SUPPRESSED",
                    case_type="Item Not Found",
                    business_date="2026-10-01",
                    store_id="S1",
                    investigation_status="Awaiting Evidence",
                )
                db.add(case)
                db.add(
                    AuditException(
                        id="status-suppressed-exception",
                        case_id=case.id,
                        exception_type="SKU_NOT_FOUND",
                        exception_family="Transaction Audit",
                        source_system="POS",
                        detection_origin="Demo scenario",
                        detection_rule_id="demo-sku-not-found",
                        exception_amount=Decimal("8.00"),
                        estimated_exposure=Decimal("8.00"),
                        severity="High",
                        confidence="High",
                        close_impact="No",
                    )
                )
                db.add(
                    AuditEvent(
                        id="status-suppressed-created",
                        event_type="DEMO_SCENARIO_CREATED",
                        actor="demo.seed",
                        object_type="Case",
                        object_id=case.id,
                        case_id=case.id,
                        action_description="Demo loaded",
                        after_state={"scenario_id": "sku_not_found-pos-status-suppressed-code"},
                    )
                )
                db.add(
                    AuditEvent(
                        id="status-suppressed-agent-run",
                        event_type="AGENT_EVIDENCE_FALLBACK",
                        actor="evidence-validation-fallback",
                        object_type="Case",
                        object_id=case.id,
                        case_id=case.id,
                        action_description="POS status evidence fallback completed",
                        after_state={
                            "result": {
                                "summary": "The POS status suppressed the code; Product identity remains unknown.",
                                "hypotheses": [
                                    {
                                        "cause": "POS status or source mapping suppressed the Product code",
                                        "verdict": "supported",
                                        "cited_ids": ["pos-source-1"],
                                    },
                                    {
                                        "cause": "Item keyed with no SKU",
                                        "verdict": "contradicted",
                                        "cited_ids": ["pos-source-1"],
                                    },
                                    {
                                        "cause": "Product missing from the Product table",
                                        "verdict": "inconclusive",
                                        "cited_ids": ["pos-source-1"],
                                    },
                                ],
                            }
                        },
                    )
                )
                db.add(
                    Recommendation(
                        id="status-suppressed-recommendation",
                        case_id=case.id,
                        investigation_id="status-suppressed-investigation",
                        disposition_type="Correction",
                        action_class="Source Sync Recheck",
                        expected_workflow="Review the source status and Product code before correction.",
                        financial_impact=Decimal("8.00"),
                        confidence="Low",
                        status="Proposed",
                    )
                )
                await db.commit()

                rows = await list_demo_scenarios(
                    db, {"role": "analyst", "store_scoped": True, "stores": ["S1"]}
                )

                assert len(rows) == 1
                row = rows[0]
                assert row["scenario"] == "sku_not_found-pos-status-suppressed-code"
                assert row["expected"]["supported"] == [
                    "POS status or source mapping suppressed the Product code"
                ]
                assert row["expected"]["inconclusive"] == ["Product missing from the Product table"]
                assert row["expected"]["contradicted"] == ["Item keyed with no SKU"]
                assert row["expected"]["recommendation_action"] == "Source Sync Recheck"
                assert row["actual_recommendation_action"] == "Source Sync Recheck"
                assert row["agent_runs"] == 0
                assert row["evidence_fallback_runs"] == 1
                assert row["comparison_source"] == "evidence_fallback"
                assert row["result_available"] is True
                assert row["expectation_review"]["status"] == "no_disagreement_found"
        finally:
            await engine.dispose()

    asyncio.run(run())
