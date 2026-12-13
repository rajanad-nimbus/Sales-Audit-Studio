"""Error override authority is controlled by the catalog and remains maker-checker."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.audit.error_routes import (
    ErrorDefinitionBody,
    ErrorDefinitionPackageBody,
    ExceptionOverrideRejection,
    error_definition_state,
    override_exception_record,
    prepare_error_definition_package,
    reject_exception_override,
)
from apps.audit.models import AuditEvent
from apps.cases.models import Case, Recommendation
from apps.cases.models import Exception as ExceptionRow
from apps.cases.routes_lifecycle import get_case_detail
from apps.exports.models import ExportDestination
from apps.exports.selection import build as build_export
from apps.ingest.models import SourceRecord
from apps.security.authentication import role_allowed
from apps.store_days.routes import store_day_errors
from apps.system.models import SystemOption
from apps.system.options import EXPORT_UNIT_KEY
from apps.totals.models import SalesAuditErrorDefinition
from apps.transactions.models import CanonicalTransaction

DAY = "2026-10-01"


def case_fixture(authority="HQ"):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        Case(
                            id="case",
                            case_number="C-1",
                            case_type="Audit",
                            status="Open",
                            business_date=DAY,
                            store_id="S1",
                            currency="USD",
                            total_exception_amount=Decimal("12.00"),
                            total_exposure=Decimal("12.00"),
                        ),
                        ExceptionRow(
                            id="error",
                            case_id="case",
                            exception_type="TEST_ERROR",
                            exception_family="Audit",
                            source_system="POS",
                            detection_origin="rule",
                            detection_rule_id="rule-1",
                            exception_amount=Decimal("12.00"),
                            estimated_exposure=Decimal("12.00"),
                            severity="Low",
                            confidence="High",
                            close_impact="Yes",
                            status="Open",
                        ),
                        SalesAuditErrorDefinition(
                            code="TEST_ERROR",
                            description="Test error",
                            short_description="Test error",
                            recommended_solution="Review the source evidence.",
                            override_authority=authority,
                        ),
                    ]
                )
                await db.commit()
                yield db
        finally:
            await engine.dispose()

    return run


def analyst(stores=("S1",)):
    return {
        "user": "store.auditor",
        "role": "analyst",
        "store_scoped": True,
        "stores": list(stores),
    }


def manager():
    return {"user": "hq.audit.manager", "role": "analyst"}


@pytest.mark.parametrize(
    ("authority", "requester", "allowed"),
    [
        ("Store", "analyst", True),
        ("HQ", "analyst", True),
        ("Both", "analyst", True),
        ("Store", "finance", False),
        ("HQ", "finance", False),
    ],
)
def test_error_authority_controls_who_can_request_override(authority, requester, allowed):
    async def run():
        async for db in case_fixture(authority)():
            user = analyst() if requester == "analyst" else {"user": "finance.approver", "role": "finance"}
            if allowed:
                result = await override_exception_record(
                    db,
                    "TEST_ERROR",
                    "error",
                    user,
                    approve=False,
                    reason="Evidence confirms this is acceptable.",
                )
                assert result["override_requested_by"] == user["user"]
                assert result["status"] == "Open"
            else:
                with pytest.raises(HTTPException) as denied:
                    await override_exception_record(
                        db,
                        "TEST_ERROR",
                        "error",
                        user,
                        approve=False,
                        reason="Evidence confirms this is acceptable.",
                    )
                assert denied.value.status_code == 403

    asyncio.run(run())


def test_store_authority_still_requires_assigned_store_scope():
    async def run():
        async for db in case_fixture("Store")():
            with pytest.raises(HTTPException) as denied:
                await override_exception_record(
                    db,
                    "TEST_ERROR",
                    "error",
                    analyst(("S2",)),
                    approve=False,
                    reason="Evidence confirms this is acceptable.",
                )
            assert denied.value.status_code == 403

    asyncio.run(run())


def test_permitted_request_still_needs_a_different_finance_approver():
    async def run():
        async for db in case_fixture("HQ")():
            requested = await override_exception_record(
                db,
                "TEST_ERROR",
                "error",
                manager(),
                approve=False,
                reason="The source cannot be repaired.",
            )
            assert requested["case_status"] == "Open"
            with pytest.raises(HTTPException) as same_person:
                await override_exception_record(
                    db,
                    "TEST_ERROR",
                    "error",
                    {"user": "hq.audit.manager", "role": "finance"},
                    approve=True,
                )
            assert same_person.value.status_code == 409
            approved = await override_exception_record(
                db,
                "TEST_ERROR",
                "error",
                {"user": "finance.approver", "role": "finance"},
                approve=True,
            )
            assert approved["status"] == "Overridden"
            assert approved["case_status"] == "Closed"

    asyncio.run(run())


def test_source_data_wait_blocks_new_exception_override_requests():
    async def run():
        async for db in case_fixture("HQ")():
            db.add(
                Recommendation(
                    id="source-wait",
                    case_id="case",
                    investigation_id="investigation",
                    disposition_type="Awaiting Source Data",
                    action_class="Source Sync Recheck",
                    expected_workflow="Wait for a matching source record and recheck.",
                    financial_impact=Decimal("12.00"),
                    confidence="Low",
                    status="Proposed",
                )
            )
            await db.flush()
            with pytest.raises(HTTPException) as blocked:
                await override_exception_record(
                    db,
                    "TEST_ERROR",
                    "error",
                    manager(),
                    approve=False,
                    reason="Override despite missing source data.",
                )
            assert blocked.value.status_code == 409
            assert "source data" in blocked.value.detail.lower()
            exception = await db.get(ExceptionRow, "error")
            assert exception.status == "Open"
            assert exception.override_requested_by is None

    asyncio.run(run())


def test_source_data_wait_blocks_finance_approval_of_pending_exception_override():
    async def run():
        async for db in case_fixture("HQ")():
            exception = await db.get(ExceptionRow, "error")
            exception.override_requested_by = "hq.audit.manager"
            exception.override_reason = "Prior override request before source data wait."
            db.add(
                Recommendation(
                    id="source-wait",
                    case_id="case",
                    investigation_id="investigation",
                    disposition_type="Awaiting Source Data",
                    action_class="Source Sync Recheck",
                    expected_workflow="Wait for a matching source record and recheck.",
                    financial_impact=Decimal("12.00"),
                    confidence="Low",
                    status="Proposed",
                )
            )
            await db.flush()
            with pytest.raises(HTTPException) as blocked:
                await override_exception_record(
                    db,
                    "TEST_ERROR",
                    "error",
                    {"user": "finance.approver", "role": "finance"},
                    approve=True,
                )
            assert blocked.value.status_code == 409
            assert "source data" in blocked.value.detail.lower()
            assert exception.status == "Open"
            assert exception.override_approved_at is None
            assert (await db.get(Case, "case")).status == "Open"

    asyncio.run(run())


def test_finance_can_reject_a_pending_override_while_source_data_is_awaited():
    async def run():
        async for db in case_fixture("HQ")():
            exception = await db.get(ExceptionRow, "error")
            exception.override_requested_by = "hq.audit.manager"
            exception.override_reason = "Prior override request before source data wait."
            db.add(
                Recommendation(
                    id="source-wait",
                    case_id="case",
                    investigation_id="investigation",
                    disposition_type="Awaiting Source Data",
                    action_class="Source Sync Recheck",
                    expected_workflow="Wait for a matching source record and recheck.",
                    financial_impact=Decimal("12.00"),
                    confidence="Low",
                    status="Proposed",
                )
            )
            await db.flush()
            result = await reject_exception_override(
                "TEST_ERROR",
                "error",
                ExceptionOverrideRejection(reason="Keep the case open until source data arrive."),
                db,
                {"user": "finance.approver", "role": "finance"},
            )
            assert result["status"] == "Open"
            assert result["override_requested_by"] is None
            assert (await db.get(Case, "case")).status == "Open"

    asyncio.run(run())


def test_approved_error_override_releases_linked_transaction_from_export_hold():
    async def run():
        async for db in case_fixture("HQ")():
            now = datetime.now(UTC)
            db.add_all(
                [
                    SystemOption(
                        key=EXPORT_UNIT_KEY,
                        value="Transaction",
                        updated_at=now,
                    ),
                    ExportDestination(
                        id="erp",
                        name="ERP",
                        kind="file",
                        format="json",
                        config={},
                    ),
                    CanonicalTransaction(
                        id="transaction",
                        business_date=DAY,
                        transaction_date=now.date(),
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=DAY,
                        transaction_type="Sale",
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal("12.00"),
                        store_id="S1",
                        channel_id="Store",
                        reconciliation_status="Exception",
                        disposition="Awaiting",
                    ),
                    AuditEvent(
                        id="created",
                        event_type="CASE_CREATED",
                        actor="transaction-audit-engine",
                        object_type="Case",
                        object_id="case",
                        case_id="case",
                        action_description="Transaction audit error created",
                        after_state={"transaction_ids": ["transaction"]},
                    ),
                ]
            )
            source = SourceRecord(
                id="source",
                source_system="POS",
                source_version="1",
                source_record_id="source-record",
                delivery_id="delivery",
                payload=b"{}",
                payload_hash="source-hash",
                received_at=now,
                source_event_time=now,
                status="Processed",
            )
            db.add(source)
            transaction = await db.get(CanonicalTransaction, "transaction")
            transaction.source_record_id = source.id
            definition = await db.get(SalesAuditErrorDefinition, "TEST_ERROR")
            definition.export_block_destinations = ["ERP"]
            await db.flush()
            destination = await db.get(ExportDestination, "erp")

            _, items, _, _ = await build_export(db, destination, "audited_transactions")
            assert "transaction" not in {item[0] for item in items}

            await override_exception_record(
                db,
                "TEST_ERROR",
                "error",
                manager(),
                approve=False,
                reason="Source evidence confirms the accepted variance.",
            )
            _, items, _, _ = await build_export(db, destination, "audited_transactions")
            assert "transaction" not in {item[0] for item in items}

            await override_exception_record(
                db,
                "TEST_ERROR",
                "error",
                {"user": "finance.approver", "role": "finance"},
                approve=True,
            )
            _, items, _, _ = await build_export(db, destination, "audited_transactions")
            assert "transaction" in {item[0] for item in items}

    asyncio.run(run())


def test_legacy_catalog_defaults_to_hq_and_packages_preserve_authority():
    async def run():
        body = ErrorDefinitionBody.model_validate(
            {
                "code": "LEGACY_ERROR",
                "description": "Legacy",
                "short_description": "Legacy",
                "recommended_solution": "Review it.",
            }
        )
        assert body.override_authority == "HQ"

        package = ErrorDefinitionPackageBody(
            format="zetsa.sales-audit-error-catalog",
            version=1,
            definitions=[
                {
                    "code": code,
                    "description": code,
                    "short_description": code,
                    "recommended_solution": "Review it.",
                    "override_authority": authority,
                }
                for code, authority in (
                    ("STORE_ERROR", "Store"),
                    ("HQ_ERROR", "HQ"),
                    ("BOTH_ERROR", "Both"),
                )
            ],
        )
        async for db in case_fixture()():
            prepared, errors, _ = await prepare_error_definition_package(db, package)
            assert errors == []
            assert [entry["body"].override_authority for entry in prepared] == [
                "Store",
                "HQ",
                "Both",
            ]
            assert (
                error_definition_state(
                    SalesAuditErrorDefinition(
                        code="STORE_ERROR",
                        description="Store",
                        short_description="Store",
                        recommended_solution="Review it.",
                        override_authority="Store",
                    )
                )["override_authority"]
                == "Store"
            )

    asyncio.run(run())


def test_case_and_store_day_error_responses_expose_override_authority():
    async def run():
        async for db in case_fixture("Store")():
            detail = await get_case_detail("case", db, analyst())
            assert detail.exceptions[0].override_authority == "Store"
            day_errors = await store_day_errors(
                "S1", DAY, "open", None, 1, 50, "json", db, {"role": "finance"}
            )
            assert day_errors["items"][0]["override_authority"] == "Store"

    asyncio.run(run())


def test_sales_auditor_can_use_head_office_override_route():
    assert role_allowed(
        "analyst",
        ("analyst",),
        "POST",
        "/api/audit-errors/TEST_ERROR/exceptions/error/override",
    )
