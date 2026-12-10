import asyncio
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from apps.cases import workflows
from apps.cases.schemas import ValidationWaiveRequest
from apps.cases.workflows import (
    CORRECTED_DETAIL_REVIEW_TYPES,
    FINANCE_WAIVER_TYPES,
    GENERIC_VALIDATION_TYPES,
    SHOPIFY_REVISION_REVIEW_TYPES,
    list_validations,
    require_linked_validation_evidence,
    require_return_link_recheck,
    require_return_reference_recheck,
    run_validation,
    validation_candidates,
    validation_guidance,
    validation_route,
    waive_validation,
)
from apps.ingest import service as ingest_service
from apps.ingest.common import LINEAGE
from apps.ingest.models import ReconciliationPolicy, RegisterEvent
from fastapi import HTTPException
from integrations.ontology import ontology
from integrations.ontology.audit_controls import AuditControls, TransactionRule
from integrations.ontology.ontology_integration import integration
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    ExceptionTransaction,
    Recommendation,
    SourceRecord,
    ValidationObligation,
    Workflow,
    utcnow,
)
from models import (
    Exception as DBException,
)
from pydantic import ValidationError
from schemas import ValidationRunRequest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def transaction(record_id: str, store_id: str, received_at, transaction_id: str):
    event_at = received_at - timedelta(minutes=1)
    source = SourceRecord(
        id=record_id,
        source_system="POS",
        source_version="test-v1",
        source_record_id=f"raw-{record_id}",
        delivery_id=f"delivery-{record_id}",
        payload=b"{}",
        payload_hash="0" * 64,
        received_at=received_at,
        source_event_time=event_at,
    )
    canonical = CanonicalTransaction(
        id=transaction_id,
        business_date="2026-10-01",
        transaction_date=event_at,
        event_timestamp=event_at,
        processing_timestamp=received_at,
        settlement_date="2026-10-01",
        transaction_type="Sale",
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10.00"),
        store_id=store_id,
        channel_id="Store",
        source_record_id=record_id,
    )
    return source, canonical


def test_validation_requires_fresh_in_scope_evidence_and_a_linked_verifier():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                executed_at = utcnow() - timedelta(minutes=30)
                old_source, old_transaction = transaction(
                    "old-source", "S1", executed_at - timedelta(minutes=1), "old-transaction"
                )
                new_source, new_transaction = transaction(
                    "new-source", "S1", utcnow(), "new-transaction"
                )
                new_transaction.register_id = "R1"
                new_transaction.transaction_number = "3"
                foreign_source, foreign_transaction = transaction(
                    "foreign-source", "S2", utcnow(), "foreign-transaction"
                )
                case = Case(
                    id="case-1",
                    case_number="CASE-1",
                    case_type="Test",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="In Progress",
                )
                workflow = Workflow(
                    id="workflow-1",
                    case_id=case.id,
                    recommendation_id="recommendation-1",
                    workflow_type="Correction",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="validation-1",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Correction visible downstream",
                    due_window_hours=24,
                    verification_rule="Fresh evidence matches promised result",
                    created_at=executed_at,
                )
                exception = DBException(
                    id="exception-1",
                    case_id=case.id,
                    exception_type="SKU_NOT_FOUND",
                    exception_family="Test",
                    source_system="POS",
                    detection_origin="Test",
                    detection_rule_id="TEST",
                    exception_amount=Decimal("10"),
                    estimated_exposure=Decimal("10"),
                    severity="Low",
                    confidence="High",
                    close_impact="No",
                )
                db.add_all(
                    [
                        case,
                        workflow,
                        obligation,
                        exception,
                        old_source,
                        old_transaction,
                        new_source,
                        new_transaction,
                        foreign_source,
                        foreign_transaction,
                    ]
                )
                await db.commit()

                page = await validation_candidates("validation-1", db, {"user": "finance"})
                assert [row["source_record_id"] for row in page["items"]] == ["new-source"]
                assert page["items"][0]["register_id"] == "R1"
                assert page["items"][0]["transaction_number"] == "3"
                assert not page["has_more"]

                stale_request = ValidationRunRequest(
                    source_record_ids=["old-source"], rationale="This is a reviewed outcome"
                )
                with pytest.raises(HTTPException) as stale_error:
                    await run_validation("validation-1", db, stale_request, {"user": "finance"})
                assert stale_error.value.status_code == 422
                assert case.status == "Pending Validation"

                foreign_request = ValidationRunRequest(
                    source_record_ids=["foreign-source"], rationale="This is a reviewed outcome"
                )
                with pytest.raises(HTTPException) as foreign_error:
                    await run_validation("validation-1", db, foreign_request, {"user": "finance"})
                assert foreign_error.value.status_code == 422
                assert case.status == "Pending Validation"

                valid_request = ValidationRunRequest(
                    source_record_ids=["new-source"],
                    rationale="The new POS record confirms the approved correction was applied.",
                )
                with pytest.raises(HTTPException) as unsupported_error:
                    await run_validation("validation-1", db, valid_request, {"user": "finance"})
                assert unsupported_error.value.status_code == 422
                assert "No generic linked validation rule is defined for SKU_NOT_FOUND" in str(
                    unsupported_error.value.detail
                )
                assert "Finance corrected-detail review" in str(unsupported_error.value.detail)
                assert "audited Finance waiver" not in str(unsupported_error.value.detail)
                assert case.status == "Pending Validation"
                assert (
                    await db.scalar(
                        select(EvidenceSnapshot.id).where(
                            EvidenceSnapshot.evidence_type == "Validation observation"
                        )
                    )
                    is None
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    (
        "candidate_register",
        "candidate_number",
        "duplicate_count",
        "include_void_event",
        "should_pass",
    ),
    [
        ("R1", "17", 1, True, True),
        ("R2", "17", 1, True, False),
        ("R1", "18", 1, True, False),
        ("R1", "17", 2, True, False),
        ("R1", "17", 1, False, False),
    ],
    ids=[
        "exact-original",
        "wrong-register",
        "wrong-number",
        "ambiguous-original",
        "missing-post-void-event",
    ],
)
def test_void_without_original_requires_one_fresh_exact_pos_original(
    candidate_register, candidate_number, duplicate_count, include_void_event, should_pass
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                case = Case(
                    id="void-case",
                    case_number="CASE-VOID-ORIGINAL",
                    case_type="Void Without Original Transaction",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="void-exception",
                    case_id=case.id,
                    exception_type="VOID_NO_ORIG",
                    exception_family="Register Audit",
                    source_system="Reconciliation",
                    detection_origin="Reconciliation",
                    detection_rule_id="RECON-VOID_NO_ORIG",
                    exception_amount=Decimal("0.00"),
                    estimated_exposure=Decimal("0.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                event = RegisterEvent(
                    id="void-event",
                    source_record_id="void-source",
                    source_format="RTLOG",
                    store_id=case.store_id,
                    business_date=case.business_date,
                    register_id="R1",
                    event_time=action_at - timedelta(minutes=1),
                    event_type="post_void",
                    transaction_number="20",
                    original_transaction_number="17",
                    original_register_id="R1",
                    audited=True,
                    audit_code="VOID_NO_ORIG",
                    created_at=action_at - timedelta(minutes=1),
                )
                workflow = Workflow(
                    id="void-workflow",
                    case_id=case.id,
                    recommendation_id="void-recommendation",
                    workflow_type="Recover original POS transaction",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="void-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="The original POS transaction is now present",
                    due_window_hours=24,
                    verification_rule="Fresh original matches the post-void register and number",
                    created_at=action_at,
                )
                records = []
                for index in range(duplicate_count):
                    source, candidate = transaction(
                        f"void-original-source-{index}",
                        case.store_id,
                        utcnow() + timedelta(seconds=index),
                        f"void-original-{index}",
                    )
                    candidate.register_id = candidate_register
                    candidate.transaction_number = candidate_number
                    records.extend([source, candidate])
                db.add_all(
                    [case, exception, workflow, obligation, *records]
                    + ([event] if include_void_event else [])
                )
                await db.commit()

                page = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                source_ids = [row.id for row in records if isinstance(row, SourceRecord)]
                assert {row["source_record_id"] for row in page["items"]} == set(source_ids)
                request = ValidationRunRequest(
                    source_record_ids=source_ids,
                    rationale="The recovered POS record was checked against the post-void reference.",
                )
                if should_pass:
                    result = await run_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                    await db.refresh(event)
                    assert event.audit_code is None
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id, db, request, {"user": "finance", "role": "finance"}
                        )
                    assert refused.value.status_code == 422
                    assert case.status == "Pending Validation"
                    if include_void_event:
                        assert event.audit_code == "VOID_NO_ORIG"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_type", "declared_count", "declared_total", "should_pass", "control_source"),
    [
        ("BALANCING_VARIANCE", 1, "100.00", True, "POSControl"),
        ("BALANCING_VARIANCE", 1, "90.00", False, "POSControl"),
        ("INCOMPLETE_FEED", 1, "100.00", True, "POSControl"),
        ("INCOMPLETE_FEED", 2, "100.00", False, "POSControl"),
        ("MISSING_TRAN_BIG_GAP", 1, "100.00", True, "POSControl"),
        ("MISSING_TRAN_BIG_GAP", 11, "100.00", False, "POSControl"),
        ("BALANCING_VARIANCE", 1, "100.00", True, "OMSControl"),
        ("BALANCING_VARIANCE", 1, "90.00", False, "OMSControl"),
    ],
    ids=[
        "balanced-control",
        "control-still-varies",
        "complete-feed",
        "feed-still-incomplete",
        "large-gap-cleared",
        "large-gap-remains",
        "oms-control-balanced",
        "oms-control-still-varies",
    ],
)
def test_source_control_validation_recalculates_a_fresh_control_manifest(
    exception_type, declared_count, declared_total, should_pass, control_source
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                pos_source, pos = transaction(
                    "control-pos-source", "S1", action_at - timedelta(minutes=1), "control-pos"
                )
                transaction_source = "POS" if control_source == "POSControl" else "OMS"
                pos_source.source_system = transaction_source
                pos.source_lineage = LINEAGE[transaction_source]
                pos.signed_amount = Decimal("100.00")
                pos.reconciliation_status = "Matched"
                await ingest_service.ingest(
                    db,
                    control_source,
                    "control-replay",
                    [
                        {
                            "source_record_id": "control-replay-S1-2026-10-01",
                            "store_id": "S1",
                            "business_date": "2026-10-01",
                            "declared_count": declared_count,
                            "declared_total": declared_total,
                        }
                    ],
                )
                case = Case(
                    id="control-case",
                    case_number="CASE-CONTROL-VARIANCE",
                    case_type="Source Control Variance",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="control-exception",
                    case_id=case.id,
                    exception_type=exception_type,
                    exception_family="Source Control",
                    source_system=control_source,
                    detection_origin="Reconciliation",
                    detection_rule_id=exception_type,
                    exception_amount=Decimal("10.00"),
                    estimated_exposure=Decimal("10.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="control-workflow",
                    case_id=case.id,
                    recommendation_id="control-recommendation",
                    workflow_type="Replay source control",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="control-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="The POS control manifest balances to the source transactions",
                    due_window_hours=24,
                    verification_rule="Fresh POS control manifest and complete matching source scope",
                    created_at=action_at,
                )
                db.add_all([pos_source, pos, case, exception, workflow, obligation])
                await db.flush()
                manifest = (
                    await db.execute(
                        select(SourceRecord).where(
                            SourceRecord.source_system == control_source,
                            SourceRecord.source_record_id == "control-replay-S1-2026-10-01",
                        )
                    )
                ).scalar_one()
                await db.commit()
                candidates = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                assert [candidate["source_record_id"] for candidate in candidates["items"]] == [
                    manifest.id
                ]
                request = ValidationRunRequest(
                    source_record_ids=[manifest.id],
                    rationale="The replayed control manifest was recalculated against the POS source.",
                )
                if should_pass:
                    result = await run_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id, db, request, {"user": "finance", "role": "finance"}
                        )
                    assert refused.value.status_code == 422
                    assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_every_ontology_exception_has_an_explicit_generic_validation_route():
    async def run():
        catalog = set(ontology.EXCEPTION_TYPES)
        configured_total_types = {"CONFIGURED_RULE_VARIANCE"}
        assert GENERIC_VALIDATION_TYPES <= catalog
        assert CORRECTED_DETAIL_REVIEW_TYPES <= catalog
        assert configured_total_types <= catalog
        assert FINANCE_WAIVER_TYPES <= catalog
        assert catalog == (
            GENERIC_VALIDATION_TYPES
            | CORRECTED_DETAIL_REVIEW_TYPES
            | configured_total_types
            | {
                "PAIDOUT_REASON_REQ",
                "SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                "SHOPIFY_ORDER_REVISION_REVIEW",
                "GL_VARIANCE",
                "MISSING_GL_POSTING",
            }
            | FINANCE_WAIVER_TYPES
        )
        for exception_type in catalog:
            expected_route = (
                "generic"
                if exception_type in GENERIC_VALIDATION_TYPES
                else "corrected_detail"
                if exception_type in CORRECTED_DETAIL_REVIEW_TYPES
                else "configured_total"
                if exception_type in configured_total_types
                else "register_event_correction"
                if exception_type == "PAIDOUT_REASON_REQ"
                else "shopify_duplicate_review"
                if exception_type == "SHOPIFY_POSSIBLE_DUPLICATE_ORDER"
                else "shopify_revision_review"
                if exception_type == "SHOPIFY_ORDER_REVISION_REVIEW"
                else "finance_waiver"
                if exception_type in FINANCE_WAIVER_TYPES
                else "unmapped"
            )
            assert validation_route({exception_type}) == expected_route
        assert validation_route({"GL_VARIANCE"}) == "unmapped"
        assert validation_route({"MISSING_GL_POSTING"}) == "unmapped"
        assert validation_route({"SKU_NOT_FOUND", "GL_VARIANCE"}) == "unmapped"
        assert validation_route({"CONFIGURED_RULE_VARIANCE", "MISSING_REFUND"}) == (
            "finance_review"
        )
        assert validation_route(set()) == "unmapped"
        assert validation_route({"ROUTE_FUTURE_UNMAPPED"}) == "unmapped"
        assert validation_route({"ROUTE_FUTURE_UNMAPPED", "MISSING_REFUND"}) == "unmapped"
        assert validation_route({"PAIDOUT_REASON_REQ", "MISSING_REFUND"}) == "finance_review"
        assert (
            validation_route({"SHOPIFY_POSSIBLE_DUPLICATE_ORDER", "MISSING_REFUND"})
            == "finance_review"
        )
        assert set(validation_guidance(set())) == set()
        for exception_type in GENERIC_VALIDATION_TYPES:
            assert validation_guidance({exception_type})
        return_reference_guidance = validation_guidance({"RETURN_REF_REQ"})
        assert any(
            "same register and transaction number" in item for item in return_reference_guidance
        )
        assert any("do not infer or substitute" in item for item in return_reference_guidance)
        unresolved_link_guidance = validation_guidance({"RETURN_LINK_UNRESOLVED"})
        assert any("newly received POS or OMS Sale" in item for item in unresolved_link_guidance)
        assert any("same source system" in item for item in unresolved_link_guidance)
        assert any("current approved policy" in item for item in unresolved_link_guidance)
        assert any(
            "after the connector retry" in instruction
            for instruction in validation_guidance({"CONNECTOR_TIMEOUT"})
        )
        combined_guidance = validation_guidance({"MISSING_TRAN", "MISSING_REFUND"})
        assert any("register and sequence number" in item for item in combined_guidance)
        assert any("Processor refund and Bank deposit" in item for item in combined_guidance)
        bank_guidance = validation_guidance({"MISSING_TRAN", "BANK_VARIANCE"})
        assert any("newly received Bank deposit" in item for item in bank_guidance)
        assert any("register and sequence number" in item for item in bank_guidance)

        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for index, exception_type in enumerate(
                    sorted(catalog - GENERIC_VALIDATION_TYPES - configured_total_types)
                ):
                    case = Case(
                        id=f"route-case-{index}",
                        case_number=f"CASE-ROUTE-{index}",
                        case_type="Scenario coverage",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Pending Validation",
                        investigation_status="In Progress",
                    )
                    exception = DBException(
                        id=f"route-exception-{index}",
                        case_id=case.id,
                        exception_type=exception_type,
                        exception_family="Scenario coverage",
                        source_system="POS",
                        detection_origin="Test",
                        detection_rule_id="TEST",
                        exception_amount=Decimal("0"),
                        estimated_exposure=Decimal("0"),
                        severity="Low",
                        confidence="High",
                        close_impact="No",
                    )
                    db.add_all([case, exception])
                    await db.flush()

                    with pytest.raises(HTTPException) as route_error:
                        await require_linked_validation_evidence(db, case, None, [])

                    detail = str(route_error.value.detail)
                    assert exception_type in detail
                    if exception_type in CORRECTED_DETAIL_REVIEW_TYPES:
                        assert "Finance corrected-detail review" in detail
                        assert "audited Finance waiver" not in detail
                    elif exception_type == "PAIDOUT_REASON_REQ":
                        assert "audited maker-checker correction" in detail
                        assert "audited Finance waiver" not in detail
                    elif exception_type == "SHOPIFY_POSSIBLE_DUPLICATE_ORDER":
                        assert "customer-confirmed duplicate review" in detail
                        assert "audited Finance waiver" not in detail
                    elif exception_type in SHOPIFY_REVISION_REVIEW_TYPES:
                        assert "governed transaction correction and re-audit" in detail
                        assert "audited Finance waiver" not in detail
                    else:
                        assert "audited Finance waiver" in detail
                        assert "Finance corrected-detail review" not in detail
                    await db.rollback()

                waiver_type = next(
                    iter(
                        sorted(
                            catalog
                            - GENERIC_VALIDATION_TYPES
                            - CORRECTED_DETAIL_REVIEW_TYPES
                            - {"PAIDOUT_REASON_REQ"}
                            - {"SHOPIFY_POSSIBLE_DUPLICATE_ORDER"}
                            - SHOPIFY_REVISION_REVIEW_TYPES
                            - configured_total_types
                        )
                    )
                )
                case = Case(
                    id="route-mixed-case",
                    case_number="CASE-ROUTE-MIXED",
                    case_type="Scenario coverage",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="In Progress",
                )
                db.add_all(
                    [
                        case,
                        DBException(
                            id="route-mixed-detail",
                            case_id=case.id,
                            exception_type="SKU_NOT_FOUND",
                            exception_family="Scenario coverage",
                            source_system="POS",
                            detection_origin="Test",
                            detection_rule_id="TEST",
                            exception_amount=Decimal("0"),
                            estimated_exposure=Decimal("0"),
                            severity="Low",
                            confidence="High",
                            close_impact="No",
                        ),
                        DBException(
                            id="route-mixed-waiver",
                            case_id=case.id,
                            exception_type=waiver_type,
                            exception_family="Scenario coverage",
                            source_system="POS",
                            detection_origin="Test",
                            detection_rule_id="TEST",
                            exception_amount=Decimal("0"),
                            estimated_exposure=Decimal("0"),
                            severity="Low",
                            confidence="High",
                            close_impact="No",
                        ),
                    ]
                )
                await db.flush()
                with pytest.raises(HTTPException) as mixed_route_error:
                    await require_linked_validation_evidence(db, case, None, [])
                mixed_detail = str(mixed_route_error.value.detail)
                assert "corrected transaction-detail findings (SKU_NOT_FOUND)" in mixed_detail
                assert f"other findings ({waiver_type})" in mixed_detail
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_unresolved_return_link_requires_fresh_exact_same_source_link_and_policy(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                original = NS(
                    id="return-old",
                    register_id="R1",
                    transaction_number="44",
                    source_lineage=LINEAGE["POS"],
                    transaction_type="Return",
                    original_reference="SALE-44",
                    original_transaction_id="sale-1",
                    store_id="S1",
                )
                original_source = NS(source_system="POS")
                monkeypatch.setattr(
                    workflows,
                    "_exception_linked_transactions",
                    lambda _db, _case, _obligation, codes, source, _types: asyncio.sleep(
                        0, result=[(original, original_source)] if source == "POS" else []
                    ),
                )
                sale_source, linked_sale = transaction("sale-source-1", "S2", utcnow(), "sale-1")
                linked_sale.payment_reference = "SALE-44"
                db.add_all(
                    [
                        sale_source,
                        linked_sale,
                        ReconciliationPolicy(
                            id="policy-1",
                            name="Return policy",
                            allow_cross_store_returns=True,
                        ),
                    ]
                )
                await db.flush()

                # A newly received Sale can resolve the old pending Return after ingestion links it.
                await require_return_link_recheck(
                    db,
                    NS(store_id="S1"),
                    NS(),
                    [(linked_sale, sale_source)],
                )

                duplicate_source, duplicate_sale = transaction(
                    "sale-source-2", "S3", utcnow(), "sale-2"
                )
                duplicate_sale.payment_reference = "SALE-44"
                db.add_all([duplicate_source, duplicate_sale])
                await db.flush()
                with pytest.raises(HTTPException, match="multiple exact cross-Store sales"):
                    await require_return_link_recheck(
                        db,
                        NS(store_id="S1"),
                        NS(),
                        [(linked_sale, sale_source)],
                    )

                await db.delete(duplicate_sale)
                await db.flush()
                await db.delete(duplicate_source)
                policy = await db.get(ReconciliationPolicy, "policy-1")
                policy.allow_cross_store_returns = False
                await db.flush()
                with pytest.raises(
                    HTTPException, match="Cross-Store return linkage is not allowed"
                ):
                    await require_return_link_recheck(
                        db,
                        NS(store_id="S1"),
                        NS(),
                        [(linked_sale, sale_source)],
                    )

                original.original_transaction_id = None
                with pytest.raises(HTTPException, match="not linked to a sale"):
                    await require_return_link_recheck(
                        db, NS(store_id="S1"), NS(), [(linked_sale, sale_source)]
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_late_original_sale_validates_persisted_unresolved_return_case():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                obligation_time = utcnow()
                return_source, returned = transaction(
                    "return-source", "S1", obligation_time - timedelta(minutes=1), "return-1"
                )
                returned.transaction_type = "Return"
                returned.signed_amount = Decimal("-10.00")
                returned.original_reference = "SALE-44"
                returned.register_id = "R1"
                returned.transaction_number = "44"

                case = Case(
                    id="return-link-case",
                    case_number="CASE-RETURN-LINK",
                    status="Pending Validation",
                    case_type="Return sale link unresolved",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    total_exception_amount=Decimal("10.00"),
                    total_exposure=Decimal("10.00"),
                )
                finding = DBException(
                    id="return-link-exception",
                    case_id=case.id,
                    exception_type="RETURN_LINK_UNRESOLVED",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="Reconciliation",
                    detection_rule_id="RETURN_LINK_UNRESOLVED",
                    exception_amount=Decimal("10.00"),
                    estimated_exposure=Decimal("10.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                recommendation = Recommendation(
                    id="return-link-recommendation",
                    case_id=case.id,
                    investigation_id="return-link-investigation",
                    disposition_type="ManualReview",
                    action_class="Investigation",
                    expected_workflow="Review exact source link",
                    financial_impact=Decimal("0.00"),
                    confidence="Medium",
                )
                workflow = Workflow(
                    id="return-link-workflow",
                    case_id=case.id,
                    recommendation_id=recommendation.id,
                    workflow_type="Review return link",
                    state="Reported",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="return-link-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="The exact referenced Sale is present and linked",
                    due_window_hours=24,
                    verification_rule="Exact reference and same-source Sale link",
                    created_at=obligation_time,
                )
                db.add_all(
                    [
                        return_source,
                        returned,
                        case,
                        finding,
                        ExceptionTransaction(
                            exception_id=finding.id,
                            transaction_id=returned.id,
                        ),
                        recommendation,
                        workflow,
                        obligation,
                    ]
                )
                await db.flush()

                sale_source, sale = transaction(
                    "sale-source", "S1", obligation_time + timedelta(minutes=1), "sale-1"
                )
                sale.payment_reference = "SALE-44"
                db.add_all([sale_source, sale])
                await db.flush()

                linked = await ingest_service.link_returns(db, {("S1", "SALE-44", sale.business_date)})
                assert linked == 1
                assert returned.original_transaction_id == sale.id

                result = await run_validation(
                    obligation.id,
                    db,
                    ValidationRunRequest(
                        source_record_ids=[sale_source.id],
                        rationale="The received POS Sale exactly matches the Return reference.",
                    ),
                    {"user": "finance-reviewer", "role": "finance"},
                )
                assert result == {
                    "status": "Complete",
                    "verification_result": "Verified",
                    "case_status": "Closed",
                }
                snapshot = (
                    await db.execute(
                        select(EvidenceSnapshot).where(
                            EvidenceSnapshot.evidence_type == "Validation observation"
                        )
                    )
                ).scalar_one()
                assert snapshot.evidence_data["source_record_ids"] == [sale_source.id]
                assert snapshot.evidence_data["validation_id"] == obligation.id
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_return_reference_recheck_needs_exact_fresh_return_and_clear_approved_rule(monkeypatch):
    original = NS(register_id="R1", transaction_number="0042")
    corrected = NS(
        register_id="R1",
        transaction_number="0042",
        transaction_type="Return",
        original_reference="SALE-001",
    )
    source = NS(source_system="POS")
    rule = NS(
        error_code="RETURN_REF_REQ",
        record_type="Return",
        match_mode="Match",
        conditions=({"field": "original_reference", "operator": "is_empty"},),
    )
    monkeypatch.setattr(
        workflows,
        "_exception_linked_transactions",
        lambda *_args, **_kwargs: asyncio.sleep(0, result=[(original, NS())]),
    )
    monkeypatch.setattr(
        "integrations.ontology.ontology_integration.integration.audit_controls",
        lambda: NS(transaction_rules=(rule,)),
    )
    findings = []

    async def clear_rule(_db, transactions, flag):
        findings.append([row.id for row in transactions])

    corrected.id = "return-new"
    monkeypatch.setattr("apps.ingest.audit_rules.run_configured_transaction_rules", clear_rule)
    asyncio.run(
        require_return_reference_recheck(
            object(),
            NS(store_id="S1", business_date="2026-10-01"),
            NS(created_at=utcnow()),
            [(corrected, source)],
        )
    )
    assert findings == [["return-new"]]

    corrected.register_id = "R2"
    with pytest.raises(HTTPException, match="matched by register and transaction number"):
        asyncio.run(
            require_return_reference_recheck(
                object(),
                NS(store_id="S1", business_date="2026-10-01"),
                NS(created_at=utcnow()),
                [(corrected, source)],
            )
        )
    corrected.register_id = "R1"

    corrected.original_reference = "  "
    with pytest.raises(HTTPException, match="exact original-sale reference"):
        asyncio.run(
            require_return_reference_recheck(
                object(),
                NS(store_id="S1", business_date="2026-10-01"),
                NS(created_at=utcnow()),
                [(corrected, source)],
            )
        )

    corrected.original_reference = "SALE-001"
    monkeypatch.setattr(
        "integrations.ontology.ontology_integration.integration.audit_controls",
        lambda: NS(transaction_rules=()),
    )
    with pytest.raises(HTTPException, match="no longer active"):
        asyncio.run(
            require_return_reference_recheck(
                object(),
                NS(store_id="S1", business_date="2026-10-01"),
                NS(created_at=utcnow()),
                [(corrected, source)],
            )
        )

    monkeypatch.setattr(
        "integrations.ontology.ontology_integration.integration.audit_controls",
        lambda: NS(transaction_rules=(rule,)),
    )

    async def still_failing(_db, _transactions, flag):
        flag("RETURN_REF_REQ", Decimal("12.00"), corrected)

    monkeypatch.setattr("apps.ingest.audit_rules.run_configured_transaction_rules", still_failing)
    with pytest.raises(HTTPException, match="rule still finds"):
        asyncio.run(
            require_return_reference_recheck(
                object(),
                NS(store_id="S1", business_date="2026-10-01"),
                NS(created_at=utcnow()),
                [(corrected, source)],
            )
        )


@pytest.mark.parametrize(
    ("corrected_reference", "should_close"),
    [("SALE-001", True), (None, False), ("   ", False)],
    ids=["exact-reference-clears", "missing-reference-stays-open", "blank-reference-stays-open"],
)
def test_return_reference_validation_persisted_lifecycle(
    monkeypatch, corrected_reference, should_close
):
    rule = TransactionRule(
        id="approved-return-reference-rule",
        name="Return reference required",
        error_code="RETURN_REF_REQ",
        record_type="Return",
        conditions=({"field": "original_reference", "operator": "is_empty"},),
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-release", transaction_rules=(rule,)),
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                old_source, original = transaction(
                    "return-reference-old-source",
                    "S1",
                    action_at - timedelta(minutes=1),
                    "return-reference-old",
                )
                original.transaction_type = "Return"
                original.signed_amount = Decimal("-12.50")
                original.register_id = "R1"
                original.transaction_number = "RET-1001"
                original.original_reference = None
                old_source.status = "Processed"
                new_source, corrected = transaction(
                    "return-reference-new-source",
                    "S1",
                    utcnow(),
                    "return-reference-new",
                )
                corrected.transaction_type = "Return"
                corrected.signed_amount = Decimal("-12.50")
                corrected.register_id = "R1"
                corrected.transaction_number = "RET-1001"
                corrected.original_reference = corrected_reference
                new_source.status = "Processed"
                case = Case(
                    id="return-reference-case",
                    case_number="CASE-RETURN-REFERENCE",
                    case_type="Return reference required",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="return-reference-exception",
                    case_id=case.id,
                    exception_type="RETURN_REF_REQ",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="Sales audit",
                    detection_rule_id=rule.id,
                    detection_rule_name=rule.name,
                    exception_amount=Decimal("0.00"),
                    estimated_exposure=Decimal("0.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="return-reference-workflow",
                    case_id=case.id,
                    recommendation_id="return-reference-recommendation",
                    workflow_type="Correct return source reference",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="return-reference-obligation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Fresh return has its exact original-sale reference",
                    due_window_hours=24,
                    verification_rule="Same return identity and clear approved reference rule",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        old_source,
                        original,
                        new_source,
                        corrected,
                        case,
                        exception,
                        workflow,
                        obligation,
                        ExceptionTransaction(exception_id=exception.id, transaction_id=original.id),
                    ]
                )
                await db.commit()

                candidates = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                assert [item["source_record_id"] for item in candidates["items"]] == [new_source.id]
                request = ValidationRunRequest(
                    source_record_ids=[new_source.id],
                    rationale="The corrected POS return was matched to its exact original sale.",
                )
                if should_close:
                    result = await run_validation(
                        obligation.id,
                        db,
                        request,
                        {"user": "finance", "role": "finance"},
                    )
                    assert result["verification_result"] == "Verified"
                    assert result["case_status"] == "Closed"
                    assert workflow.state == "Completed"
                    snapshot = await db.scalar(
                        select(EvidenceSnapshot).where(
                            EvidenceSnapshot.evidence_type == "Validation observation"
                        )
                    )
                    assert snapshot.evidence_data["source_record_ids"] == [new_source.id]
                else:
                    with pytest.raises(HTTPException, match="exact original-sale reference"):
                        await run_validation(
                            obligation.id,
                            db,
                            request,
                            {"user": "finance", "role": "finance"},
                        )
                    assert case.status == "Pending Validation"
                    assert workflow.state == "Executed"
                    assert (
                        await db.scalar(
                            select(EvidenceSnapshot.id).where(
                                EvidenceSnapshot.evidence_type == "Validation observation"
                            )
                        )
                        is None
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_type", "stored_count", "stored_amount", "should_pass"),
    [
        ("CONNECTOR_TIMEOUT", 1, Decimal("100.00"), True),
        ("CONNECTOR_TIMEOUT", 1, Decimal("90.00"), False),
        ("SHOPIFY_EOD_TOTAL_MISMATCH", 1, Decimal("100.00"), True),
        ("SHOPIFY_EOD_TOTAL_MISMATCH", 1, Decimal("90.00"), False),
        ("SHOPIFY_INCOMPLETE_FEED", 0, Decimal("0.00"), False),
        ("SHOPIFY_INCOMPLETE_FEED", 1, Decimal("100.00"), True),
    ],
)
def test_shopify_day_total_validation_recalculates_current_orders(
    exception_type, stored_count, stored_amount, should_pass
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                case = Case(
                    id="shopify-validation-case",
                    case_number="CASE-SHOPIFY-VALIDATION",
                    case_type="Shopify Day Total",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="shopify-validation-exception",
                    case_id=case.id,
                    exception_type=exception_type,
                    exception_family="Shopify Reconciliation",
                    source_system="Shopify",
                    detection_origin="Reconciliation",
                    detection_rule_id=exception_type,
                    exception_amount=Decimal("10.00"),
                    estimated_exposure=Decimal("10.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="No",
                )
                workflow = Workflow(
                    id="shopify-validation-workflow",
                    case_id=case.id,
                    recommendation_id="shopify-validation-recommendation",
                    workflow_type="Reconcile Shopify day totals",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="shopify-validation-obligation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Shopify day totals agree with stored Shopify orders",
                    due_window_hours=24,
                    verification_rule="Fresh Shopify day total and recalculated current orders",
                    created_at=action_at,
                )
                source, order = transaction(
                    "shopify-order-source",
                    "S1",
                    action_at - timedelta(minutes=1),
                    "shopify-order",
                )
                source.source_system = "Shopify"
                source.status = "Processed"
                order.source_lineage = LINEAGE["Shopify"]
                order.transaction_type = "Order"
                order.signed_amount = stored_amount
                old_control = SourceRecord(
                    id="shopify-day-total-old-source",
                    source_system="Shopify",
                    source_version="test-v1",
                    source_record_id="EOD-2026-10-01-old",
                    delivery_id="shopify-eod-delivery-old",
                    payload=json.dumps(
                        {
                            "record_type": "DayTotal",
                            "store_id": "S1",
                            "business_date": "2026-10-01",
                            "currency": "USD",
                            "order_count": 1,
                            "order_total": "100.00",
                        }
                    ).encode(),
                    payload_hash="1" * 64,
                    received_at=action_at + timedelta(seconds=1),
                    source_event_time=action_at + timedelta(seconds=1),
                    status="Archived",
                )
                control = SourceRecord(
                    id="shopify-day-total-source",
                    source_system="Shopify",
                    source_version="test-v1",
                    source_record_id="EOD-2026-10-01-new",
                    delivery_id="shopify-eod-delivery-new",
                    payload=old_control.payload,
                    payload_hash="2" * 64,
                    received_at=utcnow(),
                    source_event_time=utcnow(),
                    status="Archived",
                )
                order.source_record_id = source.id
                db.add_all(
                    [case, exception, workflow, obligation, source, order, old_control, control]
                )
                await db.commit()

                page = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                assert [item["source_record_id"] for item in page["items"]] == [control.id]
                assert page["items"][0]["transaction_type"] == "Day Total"
                assert page["items"][0]["shopify_order_count"] == 1
                old_request = ValidationRunRequest(
                    source_record_ids=[old_control.id],
                    rationale="The older Shopify day total was checked against stored orders.",
                )
                with pytest.raises(HTTPException) as stale_control:
                    await run_validation(
                        obligation.id,
                        db,
                        old_request,
                        {"user": "finance", "role": "finance"},
                    )
                assert stale_control.value.status_code == 422
                request = ValidationRunRequest(
                    source_record_ids=[control.id],
                    rationale="The newest Shopify day total was checked against stored orders.",
                )
                if should_pass:
                    result = await run_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id,
                            db,
                            request,
                            {"user": "finance", "role": "finance"},
                        )
                    assert refused.value.status_code == 422
                    assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("orders", "should_pass", "expected_candidates"),
    [
        ([("ORDER-REFUND-1", "2026-09-30", -1, 0)], True, 1),
        ([("OTHER-ORDER", "2026-10-01", -1, 0)], False, 0),
        (
            [
                ("ORDER-REFUND-1", "2026-09-30", -1, 0),
                ("ORDER-REFUND-1", "2026-09-30", -1, 1),
            ],
            False,
            2,
        ),
        ([("ORDER-REFUND-1", "2026-09-30", 1, 0)], False, 1),
        ([("ORDER-REFUND-1", "2026-09-30", -1, -600)], False, 0),
    ],
    ids=[
        "late-order-exact-match",
        "wrong-order-id",
        "duplicate-order-id",
        "order-after-refund",
        "pre-action-order-is-not-fresh",
    ],
)
def test_unmatched_shopify_refund_validation_requires_unique_prior_order(
    orders, should_pass, expected_candidates
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                case = Case(
                    id="unmatched-refund-case",
                    case_number="CASE-UNMATCHED-REFUND",
                    case_type="Shopify Unmatched Refund",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="unmatched-refund-exception",
                    case_id=case.id,
                    exception_type="SHOPIFY_UNMATCHED_REFUND",
                    exception_family="Shopify Reconciliation",
                    source_system="Shopify",
                    detection_origin="Reconciliation",
                    detection_rule_id="SHOPIFY_UNMATCHED_REFUND",
                    exception_amount=Decimal("25.00"),
                    estimated_exposure=Decimal("25.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="No",
                )
                workflow = Workflow(
                    id="unmatched-refund-workflow",
                    case_id=case.id,
                    recommendation_id="unmatched-refund-recommendation",
                    workflow_type="Link Shopify refund to order",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                recommendation = Recommendation(
                    id="unmatched-refund-recommendation",
                    case_id=case.id,
                    investigation_id="investigation-1",
                    disposition_type="Recovery",
                    action_class="Source Reprocess",
                    expected_workflow="Re-sync the order and validate the refund link",
                    financial_impact=Decimal("0.00"),
                    confidence="High",
                    status="Approved",
                )
                obligation = ValidationObligation(
                    id="unmatched-refund-obligation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="The Shopify refund links to its original order",
                    due_window_hours=24,
                    verification_rule="Fresh exact Shopify order linkage",
                    created_at=action_at,
                )
                refund_received = action_at - timedelta(minutes=1)
                refund_source, refund = transaction(
                    "unmatched-refund-source",
                    "S1",
                    refund_received,
                    "unmatched-refund-transaction",
                )
                refund_source.source_system = "Shopify"
                refund_source.status = "Processed"
                refund.source_lineage = LINEAGE["Shopify"]
                refund.transaction_type = "Refund"
                refund.event_timestamp = action_at - timedelta(minutes=2)
                refund.transaction_date = refund.event_timestamp
                refund.processing_timestamp = refund_received
                refund.signed_amount = Decimal("-25.00")
                refund.payment_reference = "ORDER-REFUND-1"
                refund.settlement_date = "2026-10-01"
                refund.source_record_id = refund_source.id
                db.add_all(
                    [
                        case,
                        exception,
                        workflow,
                        recommendation,
                        obligation,
                        refund_source,
                        refund,
                        ExceptionTransaction(
                            exception_id=exception.id,
                            transaction_id=refund.id,
                        ),
                    ]
                )
                selected_order_source_id = None
                for index, (reference, business_date, event_offset, received_offset) in enumerate(
                    orders
                ):
                    received_at = utcnow() + timedelta(seconds=received_offset)
                    source, order = transaction(
                        f"late-order-source-{index}",
                        "S1",
                        received_at,
                        f"late-order-transaction-{index}",
                    )
                    source.source_system = "Shopify"
                    source.status = "Processed"
                    order.source_lineage = LINEAGE["Shopify"]
                    order.transaction_type = "Order"
                    order.business_date = business_date
                    order.transaction_date = refund.event_timestamp + timedelta(
                        seconds=event_offset
                    )
                    order.event_timestamp = order.transaction_date
                    order.processing_timestamp = received_at
                    order.signed_amount = Decimal("100.00")
                    order.payment_reference = reference
                    order.settlement_date = business_date
                    order.source_record_id = source.id
                    if reference == "ORDER-REFUND-1" and selected_order_source_id is None:
                        selected_order_source_id = source.id
                    db.add_all([source, order])
                await db.commit()

                candidates = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                assert len(candidates["items"]) == expected_candidates
                if selected_order_source_id is None:
                    assert candidates["items"] == []
                    selected_source_ids = ["late-order-source-0"]
                else:
                    selected_source_ids = [selected_order_source_id]

                request = ValidationRunRequest(
                    source_record_ids=selected_source_ids,
                    rationale="The newly received order was checked against the linked refund.",
                )
                if should_pass:
                    result = await run_validation(
                        obligation.id,
                        db,
                        request,
                        {"user": "finance", "role": "finance"},
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id,
                            db,
                            request,
                            {"user": "finance", "role": "finance"},
                        )
                    assert refused.value.status_code == 422
                    assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_type", "erp_amount", "erp_status"),
    [
        ("GL_VARIANCE", "100.00", "Matched"),
        ("GL_VARIANCE", "95.00", "Exception"),
        ("GL_VARIANCE", "100.00", "Exception"),
        ("MISSING_GL_POSTING", "100.00", "Matched"),
    ],
    ids=[
        "balanced-erp-variance",
        "erp-total-still-varies",
        "erp-feed-not-reconciled",
        "balanced-missing-posting",
    ],
)
def test_finance_posting_references_cannot_be_validated_in_sales_audit(
    exception_type, erp_amount, erp_status
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                pos_source, pos = transaction("gl-pos-source", "S1", action_at, "gl-pos")
                pos_source.source_system = "POS"
                pos.signed_amount = Decimal("100.00")
                pos.reconciliation_status = "Matched"
                erp_source, erp = transaction("gl-erp-source", "S1", utcnow(), "gl-erp")
                erp_source.source_system = "ERP"
                erp.source_lineage = "erp-map-v1"
                erp.signed_amount = Decimal(erp_amount)
                erp.reconciliation_status = erp_status
                erp.disposition = "Closed" if erp_status == "Matched" else "Awaiting"
                case = Case(
                    id="gl-variance-case",
                    case_number="CASE-GL-VARIANCE",
                    case_type="GL Variance",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="gl-variance-exception",
                    case_id=case.id,
                    exception_type=exception_type,
                    exception_family="Financial Reconciliation",
                    source_system="ERP",
                    detection_origin="Reconciliation",
                    detection_rule_id=exception_type,
                    exception_amount=Decimal("5.00"),
                    estimated_exposure=Decimal("5.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="gl-variance-workflow",
                    case_id=case.id,
                    recommendation_id="gl-variance-recommendation",
                    workflow_type="Reconcile ERP total",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="gl-variance-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="ERP daily total agrees with matched POS sales",
                    due_window_hours=24,
                    verification_rule="Fresh balanced ERP store-day total",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        ReconciliationPolicy(
                            id="gl-tolerance-policy",
                            name="GL amount tolerance",
                            amount_tolerance=Decimal("0.00"),
                            amount_tolerance_currency="USD",
                            active=True,
                        ),
                        pos_source,
                        pos,
                        erp_source,
                        erp,
                        case,
                        exception,
                        workflow,
                        obligation,
                    ]
                )
                await db.commit()
                request = ValidationRunRequest(
                    source_record_ids=[erp_source.id],
                    rationale="The newly received ERP feed was compared with the matched POS total.",
                )
                with pytest.raises(HTTPException) as refused:
                    await run_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                assert refused.value.status_code == 422
                assert "cannot be validated in Sales Audit" in refused.value.detail
                assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_type", "bank_amount", "bank_reference", "should_pass"),
    [
        ("BANK_VARIANCE", "100.00", "settle-1", True),
        ("MISSING_DEPOSIT", "100.00", "settle-1", True),
        ("BANK_VARIANCE", "95.00", "settle-1", False),
        ("BANK_VARIANCE", "100.00", "other-settlement", False),
    ],
    ids=["balanced-variance", "deposit-arrived", "amount-still-varies", "wrong-reference"],
)
def test_bank_case_validation_uses_fresh_bank_evidence_and_settlement_date(
    exception_type, bank_amount, bank_reference, should_pass
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=5)
                processor_source, processor = transaction(
                    "settlement-processor-source",
                    "S1",
                    action_at - timedelta(minutes=1),
                    "settlement-processor",
                )
                processor_source.source_system = "Processor"
                processor.source_lineage = LINEAGE["Processor"]
                processor.transaction_type = "Capture"
                processor.signed_amount = Decimal("100.00")
                processor.business_date = "2026-10-01"
                processor.settlement_date = "2026-10-02"
                processor.settlement_reference = "settle-1"
                processor.reconciliation_status = "Matched"
                processor.disposition = "Closed"

                bank_source, bank = transaction(
                    "settlement-bank-source", "S1", utcnow(), "settlement-bank"
                )
                bank_source.source_system = "Bank"
                bank.source_lineage = LINEAGE["Bank"]
                bank.transaction_type = "Deposit"
                bank.signed_amount = Decimal(bank_amount)
                bank.business_date = "2026-10-03"
                bank.settlement_date = "2026-10-02"
                bank.settlement_reference = bank_reference

                case = Case(
                    id="bank-case",
                    case_number="CASE-BANK-SETTLEMENT",
                    case_type="Bank Settlement Variance",
                    business_date="2026-10-02",
                    store_id="S1",
                    currency="USD",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="bank-exception",
                    case_id=case.id,
                    exception_type=exception_type,
                    exception_family="Bank Settlement Reconciliation",
                    source_system="Bank",
                    detection_origin="Reconciliation",
                    detection_rule_id=exception_type,
                    exception_amount=Decimal("100.00"),
                    estimated_exposure=Decimal("100.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="bank-workflow",
                    case_id=case.id,
                    recommendation_id="bank-recommendation",
                    workflow_type="Reconcile bank settlement",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="bank-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Bank deposit matches the processor settlement",
                    due_window_hours=24,
                    verification_rule="Fresh bank settlement match",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        ReconciliationPolicy(
                            id="bank-tolerance-policy",
                            name="Bank settlement tolerance",
                            amount_tolerance=Decimal("0.00"),
                            amount_tolerance_currency="USD",
                            active=True,
                        ),
                        processor_source,
                        processor,
                        bank_source,
                        bank,
                        case,
                        exception,
                        workflow,
                        obligation,
                    ]
                )
                await db.commit()
                candidates = await validation_candidates(
                    obligation.id, db, {"user": "finance", "role": "finance"}
                )
                assert [candidate["source_record_id"] for candidate in candidates["items"]] == [
                    bank_source.id
                ]
                request = ValidationRunRequest(
                    source_record_ids=[bank_source.id],
                    rationale="The fresh bank deposit was reconciled to its processor settlement.",
                )
                if should_pass:
                    result = await run_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id, db, request, {"user": "finance", "role": "finance"}
                        )
                    assert refused.value.status_code == 422
                    assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_validation_list_exposes_the_case_specific_ui_route():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="route-api-case",
                    case_number="CASE-ROUTE-API",
                    case_type="Bank variance",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="In Progress",
                )
                recommendation = Recommendation(
                    id="route-api-recommendation",
                    case_id=case.id,
                    investigation_id="route-api-investigation",
                    disposition_type="Escalation",
                    action_class="Manual Review",
                    expected_workflow="Review the bank evidence",
                    financial_impact=Decimal("10"),
                    confidence="High",
                )
                workflow = Workflow(
                    id="route-api-workflow",
                    case_id=case.id,
                    recommendation_id=recommendation.id,
                    workflow_type="Review",
                    state="Executed",
                    definition_version="test-v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="route-api-obligation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Finance reviewed the bank variance",
                    due_window_hours=24,
                    verification_rule="No generic linked verifier exists",
                )
                exception = DBException(
                    id="route-api-exception",
                    case_id=case.id,
                    exception_type="BANK_VARIANCE",
                    exception_family="Bank Reconciliation",
                    source_system="Bank",
                    detection_origin="Test",
                    detection_rule_id="TEST-BANK",
                    exception_amount=Decimal("10"),
                    estimated_exposure=Decimal("10"),
                    severity="Low",
                    confidence="High",
                    close_impact="No",
                )
                db.add_all([case, recommendation, workflow, obligation, exception])
                await db.flush()

                rows = await list_validations(case.id, db, {"role": "finance"})

                assert len(rows) == 1
                assert rows[0]["id"] == obligation.id
                assert rows[0]["validation_route"] == "generic"
                assert any(
                    "newly received Bank deposit" in item for item in rows[0]["validation_guidance"]
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_validation_request_rejects_empty_sources_and_blank_rationale():
    with pytest.raises(ValidationError):
        ValidationRunRequest(source_record_ids=[], rationale="Valid rationale text")
    with pytest.raises(ValidationError):
        ValidationRunRequest(source_record_ids=["source-1"], rationale="          ")


@pytest.mark.parametrize("exception_type", sorted(FINANCE_WAIVER_TYPES))
def test_validation_waiver_is_finance_scoped_and_audited_for_review_only_exceptions(
    exception_type,
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="waiver-case",
                    case_number="CASE-WAIVER",
                    case_type="Test",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="In Progress",
                )
                workflow = Workflow(
                    id="waiver-workflow",
                    case_id=case.id,
                    recommendation_id="waiver-recommendation",
                    workflow_type="Escalation",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="waiver-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Manual review accepted",
                    due_window_hours=24,
                    verification_rule="Audited exception",
                )
                exception = DBException(
                    id="waiver-exception",
                    case_id=case.id,
                    exception_type=exception_type,
                    exception_family="Finance review only",
                    source_system="POS",
                    detection_origin="Test",
                    detection_rule_id=exception_type,
                    exception_amount=Decimal("0"),
                    estimated_exposure=Decimal("0"),
                    severity="Low",
                    confidence="High",
                    close_impact="No",
                )
                assert validation_route({exception_type}) == "finance_waiver"
                db.add_all([case, workflow, obligation, exception])
                await db.commit()
                request = ValidationWaiveRequest(
                    rationale="Finance reviewed the source limitation and accepts the residual risk."
                )
                from apps.cases.workflows import router

                route = next(
                    route
                    for route in router.routes
                    if getattr(route, "path", None) == "/api/validations/{validation_id}/waive"
                )
                role_dependency = next(
                    dependency
                    for dependency in route.dependant.dependencies
                    if getattr(dependency.call, "roles", None) is not None
                )
                assert role_dependency.call.roles == ("finance",)
                with pytest.raises(HTTPException) as scope_error:
                    await waive_validation(
                        obligation.id,
                        db,
                        request,
                        {
                            "user": "finance",
                            "role": "finance",
                            "store_scoped": True,
                            "stores": ["S2"],
                        },
                    )
                assert scope_error.value.status_code == 403
                assert case.status == "Pending Validation"
                with pytest.raises(ValidationError):
                    ValidationWaiveRequest(rationale="     ")

                result = await waive_validation(
                    obligation.id,
                    db,
                    request,
                    {"user": "finance", "role": "finance", "store_scoped": True, "stores": ["S1"]},
                )
                assert (result["status"], result["verification_result"], result["case_status"]) == (
                    "Complete",
                    "Waived",
                    "Closed",
                )
                event = (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.event_type == "VALIDATION_WAIVED")
                    )
                ).scalar_one()
                assert event.actor == "finance"
                assert event.case_id == case.id
                assert event.object_id == obligation.id
                assert event.after_state["waived"] is True
                assert "residual risk" in event.after_state["rationale"]
                with pytest.raises(HTTPException) as repeated_error:
                    await waive_validation(
                        obligation.id, db, request, {"user": "finance", "role": "finance"}
                    )
                assert repeated_error.value.status_code == 409
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_over_return_validation_needs_linked_fresh_pos_evidence_and_a_clear_quantity():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from models import TransactionLine

                action_at = utcnow() - timedelta(minutes=10)
                sale_source, sale = transaction(
                    "sale-source", "S1", action_at - timedelta(hours=1), "sale-original"
                )
                sale_source.source_system = "POS"
                returned_source, returned = transaction(
                    "return-source", "S1", action_at - timedelta(minutes=30), "return-original"
                )
                returned_source.source_system = "POS"
                returned.transaction_type = "Return"
                returned.signed_amount = Decimal("-10")
                returned.original_transaction_id = sale.id
                returned.reconciliation_status = "Exception"
                fresh_source, fresh_return = transaction(
                    "fresh-return-source", "S1", utcnow(), "fresh-return"
                )
                fresh_source.source_system = "POS"
                fresh_source.source_record_id = "fresh-return-record"
                fresh_return.source_record_id = fresh_source.id
                fresh_return.transaction_type = "Return"
                fresh_return.signed_amount = Decimal("-10")
                fresh_return.original_transaction_id = sale.id
                case = Case(
                    id="over-return-case",
                    case_number="CASE-OVER-RETURN",
                    case_type="Return Exceeds Original Sale",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                )
                exception = DBException(
                    id="over-return-exception",
                    case_id=case.id,
                    exception_type="RETURN_OVER_SOLD",
                    exception_family="Transaction Audit",
                    source_system="POS",
                    detection_origin="Transaction Audit",
                    detection_rule_id="RETURN_OVER_SOLD",
                    exception_amount=Decimal("10"),
                    estimated_exposure=Decimal("10"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="over-return-workflow",
                    case_id=case.id,
                    recommendation_id="over-return-recommendation",
                    workflow_type="Escalation",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="over-return-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="The linked return is corrected and in quantity",
                    due_window_hours=24,
                    verification_rule="Fresh linked return and re-audit",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        sale_source,
                        sale,
                        returned_source,
                        returned,
                        fresh_source,
                        fresh_return,
                        TransactionLine(
                            id="sale-line",
                            transaction_id=sale.id,
                            line_no=1,
                            item_code="SHIRT",
                            quantity=Decimal("2"),
                            unit_price=Decimal("10"),
                            gross_amount=Decimal("20"),
                        ),
                        TransactionLine(
                            id="return-line",
                            transaction_id=returned.id,
                            line_no=1,
                            item_code="SHIRT",
                            quantity=Decimal("-1"),
                            unit_price=Decimal("10"),
                            gross_amount=Decimal("-10"),
                        ),
                        TransactionLine(
                            id="fresh-return-line",
                            transaction_id=fresh_return.id,
                            line_no=1,
                            item_code="SHIRT",
                            quantity=Decimal("-1"),
                            unit_price=Decimal("10"),
                            gross_amount=Decimal("-10"),
                        ),
                        case,
                        exception,
                        workflow,
                        obligation,
                        EvidenceSnapshot(
                            id="return-evidence",
                            case_id=case.id,
                            exception_id=exception.id,
                            evidence_type="Return detail",
                            evidence_status="Complete",
                            source_system="POS",
                            evidence_data={"canonical_transaction_ids": [returned.id]},
                            retrieved_at=action_at - timedelta(minutes=1),
                        ),
                    ]
                )
                await db.commit()

                fresh_line = await db.get(TransactionLine, "fresh-return-line")
                fresh_line.quantity = Decimal("-2")
                await db.flush()
                with pytest.raises(HTTPException) as over_return_error:
                    await run_validation(
                        obligation.id,
                        db,
                        ValidationRunRequest(
                            source_record_ids=[fresh_source.id],
                            rationale="The newly received return is linked to the original sale.",
                        ),
                        {"user": "finance", "role": "finance"},
                    )
                assert over_return_error.value.status_code == 422
                assert "newly received return quantities exceed" in str(
                    over_return_error.value.detail
                )
                assert case.status == "Pending Validation"

                fresh_line.quantity = Decimal("-1")
                result = await run_validation(
                    obligation.id,
                    db,
                    ValidationRunRequest(
                        source_record_ids=[fresh_source.id],
                        rationale="A fresh linked return now matches the sold item quantity.",
                    ),
                    {"user": "finance", "role": "finance"},
                )
                assert (result["verification_result"], result["case_status"]) == (
                    "Verified",
                    "Closed",
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_unmatched_sale_validation_requires_one_fresh_capture_for_the_expected_card_amount():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from models import TransactionTender

                action_at = utcnow() - timedelta(minutes=10)
                pos_source, sale = transaction(
                    "unmatched-sale-pos", "S1", action_at - timedelta(minutes=1), "sale-51"
                )
                pos_source.source_system = "POS"
                sale.payment_reference = "PAY-51"
                sale.signed_amount = Decimal("100.00")
                pos_tenders = [
                    TransactionTender(
                        id="unmatched-sale-card-tender",
                        transaction_id=sale.id,
                        tender_type="Card",
                        amount=Decimal("70.00"),
                    ),
                    TransactionTender(
                        id="unmatched-sale-cash-tender",
                        transaction_id=sale.id,
                        tender_type="Cash",
                        amount=Decimal("30.00"),
                    ),
                ]
                second_pos_source, second_sale = transaction(
                    "unmatched-sale-second-pos",
                    "S1",
                    action_at - timedelta(minutes=3),
                    "sale-52",
                )
                second_pos_source.source_system = "POS"
                second_sale.payment_reference = "PAY-52"
                second_sale.signed_amount = Decimal("50.00")
                second_tender = TransactionTender(
                    id="unmatched-sale-second-card-tender",
                    transaction_id=second_sale.id,
                    tender_type="Card",
                    amount=Decimal("50.00"),
                )
                unrelated_source, unrelated_sale = transaction(
                    "unmatched-sale-unrelated-pos",
                    "S1",
                    action_at - timedelta(minutes=2),
                    "sale-unrelated",
                )
                unrelated_source.source_system = "POS"
                unrelated_sale.payment_reference = "PAY-UNRELATED"
                unrelated_sale.signed_amount = Decimal("40.00")
                unrelated_tender = TransactionTender(
                    id="unmatched-sale-unrelated-card",
                    transaction_id=unrelated_sale.id,
                    tender_type="Card",
                    amount=Decimal("40.00"),
                )

                def capture(record_id, amount, currency, reference):
                    source, row = transaction(record_id, "S1", utcnow(), f"tx-{record_id}")
                    source.source_system = "Processor"
                    row.transaction_type = "Capture"
                    row.signed_amount = Decimal(amount)
                    row.currency = currency
                    row.payment_reference = reference
                    return source, row

                candidates = {
                    "wrong-reference": capture("wrong-reference", "70.00", "USD", "OTHER"),
                    "wrong-amount": capture("wrong-amount", "100.00", "USD", "PAY-51"),
                    "wrong-currency": capture("wrong-currency", "70.00", "EUR", "PAY-51"),
                    "ambiguous-one": capture("ambiguous-one", "70.00", "USD", "PAY-51"),
                    "ambiguous-two": capture("ambiguous-two", "70.00", "USD", "PAY-51"),
                    "unrelated-capture": capture(
                        "unrelated-capture", "40.00", "USD", "PAY-UNRELATED"
                    ),
                    "second-valid-capture": capture(
                        "second-valid-capture", "50.00", "USD", "PAY-52"
                    ),
                    "valid-capture": capture("valid-capture", "70.00", "USD", "PAY-51"),
                }
                case = Case(
                    id="unmatched-sale-case",
                    case_number="CASE-UNMATCHED-SALE",
                    case_type="Unmatched Sale",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="unmatched-sale-exception",
                    case_id=case.id,
                    exception_type="UNMATCHED_SALE",
                    exception_family="Payment Reconciliation",
                    source_system="POS",
                    detection_origin="Reconciliation",
                    detection_rule_id="UNMATCHED_SALE",
                    exception_amount=Decimal("100.00"),
                    estimated_exposure=Decimal("100.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="unmatched-sale-workflow",
                    case_id=case.id,
                    recommendation_id="unmatched-sale-recommendation",
                    workflow_type="Source Reprocess",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="unmatched-sale-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Processor capture matched to the POS card tender",
                    due_window_hours=24,
                    verification_rule="Fresh unique payment-reference, amount, and currency match",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        pos_source,
                        sale,
                        *pos_tenders,
                        second_pos_source,
                        second_sale,
                        second_tender,
                        unrelated_source,
                        unrelated_sale,
                        unrelated_tender,
                        *(row for pair in candidates.values() for row in pair),
                        case,
                        exception,
                        ExceptionTransaction(
                            exception_id="unmatched-sale-exception", transaction_id=sale.id
                        ),
                        ExceptionTransaction(
                            exception_id="unmatched-sale-exception", transaction_id=second_sale.id
                        ),
                        workflow,
                        obligation,
                    ]
                )
                await db.commit()

                async def assert_rejected(source_ids):
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id,
                            db,
                            ValidationRunRequest(
                                source_record_ids=source_ids,
                                rationale="Only the original POS sale's card capture should pass.",
                            ),
                            {"user": "finance", "role": "finance"},
                        )
                    assert refused.value.status_code == 422
                    assert "exactly one fresh Processor capture" in str(refused.value.detail)
                    assert case.status == "Pending Validation"

                for invalid_id in ("wrong-reference", "wrong-amount", "wrong-currency"):
                    await assert_rejected([invalid_id])
                await assert_rejected(["ambiguous-one", "ambiguous-two"])
                await assert_rejected(["unrelated-capture"])
                await assert_rejected(["valid-capture"])

                result = await run_validation(
                    obligation.id,
                    db,
                    ValidationRunRequest(
                        source_record_ids=["valid-capture", "second-valid-capture"],
                        rationale=(
                            "The processor captured the original sale's card tender for its "
                            "stable payment reference."
                        ),
                    ),
                    {"user": "finance", "role": "finance"},
                )
                assert (result["verification_result"], result["case_status"]) == (
                    "Verified",
                    "Closed",
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("capture_amount", "sale_currency", "currency", "reference", "should_pass"),
    [
        ("74.99", "USD", "USD", "PAY-51", True),
        ("75.00", "USD", "USD", "PAY-51", True),
        ("75.01", "USD", "USD", "PAY-51", False),
        ("70.01", "EUR", "EUR", "PAY-51", False),
        ("70.00", "USD", "EUR", "PAY-51", False),
        ("70.00", "USD", "USD", "OTHER", False),
    ],
    ids=[
        "below-tolerance",
        "at-tolerance",
        "above-tolerance",
        "non-policy-currency-has-zero-tolerance",
        "wrong-currency",
        "wrong-ref",
    ],
)
def test_amount_mismatch_validation_uses_the_active_card_tolerance(
    capture_amount, sale_currency, currency, reference, should_pass
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from apps.exports.models import ExportBatch, ExportDestination, ExportItem
                from apps.ingest.models import ReconciliationPolicy
                from apps.store_days.models import AuditTotal, StoreDay
                from apps.totals.models import AuditTotalDefinition
                from models import TransactionTender

                action_at = utcnow() - timedelta(minutes=10)
                pos_source, sale = transaction(
                    "amount-mismatch-pos", "S1", action_at - timedelta(minutes=1), "sale-51"
                )
                pos_source.source_system = "POS"
                sale.payment_reference = "PAY-51"
                sale.signed_amount = Decimal("100.00")
                sale.currency = sale_currency
                second_pos_source, second_sale = transaction(
                    "amount-mismatch-second-pos",
                    "S1",
                    action_at - timedelta(minutes=3),
                    "second-sale",
                )
                second_pos_source.source_system = "POS"
                second_sale.payment_reference = "PAY-52"
                second_sale.signed_amount = Decimal("20.00")
                second_sale.currency = sale_currency
                unrelated_source, unrelated_sale = transaction(
                    "amount-mismatch-unrelated-pos",
                    "S1",
                    action_at - timedelta(minutes=2),
                    "unrelated-sale",
                )
                unrelated_source.source_system = "POS"
                unrelated_sale.payment_reference = "PAY-UNRELATED"
                unrelated_sale.signed_amount = Decimal("40.00")
                unrelated_sale.currency = sale_currency
                processor_source, capture = transaction(
                    "amount-mismatch-processor", "S1", utcnow(), "capture-51"
                )
                processor_source.source_system = "Processor"
                capture.transaction_type = "Capture"
                capture.signed_amount = Decimal(capture_amount)
                capture.currency = currency
                capture.payment_reference = reference
                second_capture_source, second_capture = transaction(
                    "amount-mismatch-second-processor",
                    "S1",
                    utcnow(),
                    "second-capture",
                )
                second_capture_source.source_system = "Processor"
                second_capture.transaction_type = "Capture"
                second_capture.signed_amount = Decimal("20.00")
                second_capture.currency = sale_currency
                second_capture.payment_reference = "PAY-52"
                unrelated_capture_source, unrelated_capture = transaction(
                    "amount-mismatch-unrelated-processor",
                    "S1",
                    utcnow(),
                    "unrelated-capture",
                )
                unrelated_capture_source.source_system = "Processor"
                unrelated_capture.transaction_type = "Capture"
                unrelated_capture.signed_amount = Decimal("40.00")
                unrelated_capture.currency = sale_currency
                unrelated_capture.payment_reference = "PAY-UNRELATED"
                case = Case(
                    id="amount-mismatch-case",
                    case_number="CASE-AMOUNT-MISMATCH",
                    case_type="Amount Mismatch",
                    business_date="2026-10-01",
                    store_id="S1",
                    currency=sale_currency,
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id="amount-mismatch-exception",
                    case_id=case.id,
                    exception_type="AMOUNT_MISMATCH",
                    exception_family="Payment Reconciliation",
                    source_system="Processor",
                    detection_origin="Reconciliation",
                    detection_rule_id="AMOUNT_MISMATCH",
                    exception_amount=Decimal("5.00"),
                    estimated_exposure=Decimal("5.00"),
                    severity="Medium",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="amount-mismatch-workflow",
                    case_id=case.id,
                    recommendation_id="amount-mismatch-recommendation",
                    workflow_type="Correction",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="amount-mismatch-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Processor capture is within the active card tolerance",
                    due_window_hours=24,
                    verification_rule="Fresh payment match within active reconciliation tolerance",
                    created_at=action_at,
                )
                gl_destination = ExportDestination(
                    id="gl-destination",
                    name="General Ledger",
                    kind="file",
                    format="json",
                    config={},
                )
                gl_definition = AuditTotalDefinition(
                    id="gl-total-definition",
                    name="Net sales",
                    revision=1,
                    status="Active",
                    active=True,
                    usages=[
                        {
                            "destination_id": gl_destination.id,
                            "gl_debit_account": "4000",
                            "gl_credit_account": "1000",
                        }
                    ],
                )
                store_day = StoreDay(
                    id="amount-mismatch-store-day",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Closed",
                    audit_version=1,
                    totals_stale=False,
                )
                gl_total = AuditTotal(
                    id="amount-mismatch-gl-total",
                    store_day_id=store_day.id,
                    audit_version=1,
                    total_name="Net sales",
                    definition_id=gl_definition.id,
                    calculated_amount=Decimal("100.00"),
                    currency=sale_currency,
                    created_at=utcnow(),
                )
                gl_batch = ExportBatch(
                    id="amount-mismatch-gl-batch",
                    destination_id=gl_destination.id,
                    dataset="gl_total_journals",
                    status="Sent",
                    record_count=1,
                    idempotency_key="amount-mismatch-gl-key",
                    created_by="it",
                )
                gl_item = ExportItem(
                    id="amount-mismatch-gl-item",
                    batch_id=gl_batch.id,
                    destination_id=gl_destination.id,
                    dataset="gl_total_journals",
                    object_id=gl_total.id,
                    object_version="v1",
                    state="Delivered",
                    store_id="S1",
                    business_date="2026-10-01",
                )
                db.add_all(
                    [
                        gl_destination,
                        gl_definition,
                        store_day,
                        gl_total,
                        gl_batch,
                        gl_item,
                        ReconciliationPolicy(
                            id="active-policy",
                            name="Active card tolerance",
                            amount_tolerance=Decimal("5.00"),
                            amount_tolerance_currency="USD",
                            active=True,
                        ),
                        pos_source,
                        sale,
                        second_pos_source,
                        second_sale,
                        unrelated_source,
                        unrelated_sale,
                        TransactionTender(
                            id="card-tender",
                            transaction_id=sale.id,
                            tender_type="Card",
                            amount=Decimal("70.00"),
                        ),
                        TransactionTender(
                            id="cash-tender",
                            transaction_id=sale.id,
                            tender_type="Cash",
                            amount=Decimal("30.00"),
                        ),
                        TransactionTender(
                            id="unrelated-card-tender",
                            transaction_id=unrelated_sale.id,
                            tender_type="Card",
                            amount=Decimal("40.00"),
                        ),
                        TransactionTender(
                            id="second-card-tender",
                            transaction_id=second_sale.id,
                            tender_type="Card",
                            amount=Decimal("20.00"),
                        ),
                        processor_source,
                        capture,
                        second_capture_source,
                        second_capture,
                        unrelated_capture_source,
                        unrelated_capture,
                        case,
                        exception,
                        ExceptionTransaction(
                            exception_id="amount-mismatch-exception", transaction_id=sale.id
                        ),
                        ExceptionTransaction(
                            exception_id="amount-mismatch-exception", transaction_id=second_sale.id
                        ),
                        workflow,
                        obligation,
                    ]
                )
                await db.commit()

                with pytest.raises(HTTPException) as unrelated:
                    await run_validation(
                        obligation.id,
                        db,
                        ValidationRunRequest(
                            source_record_ids=[unrelated_capture_source.id],
                            rationale="This capture belongs to a different same-day POS sale.",
                        ),
                        {"user": "finance", "role": "finance"},
                    )
                assert unrelated.value.status_code == 422
                assert case.status == "Pending Validation"

                request = ValidationRunRequest(
                    source_record_ids=[processor_source.id, second_capture_source.id],
                    rationale="The fresh capture matches the POS sale under active tolerance.",
                )
                if should_pass:
                    with pytest.raises(HTTPException) as partial:
                        await run_validation(
                            obligation.id,
                            db,
                            ValidationRunRequest(
                                source_record_ids=[processor_source.id],
                                rationale="Only one of the two linked sales has a fresh capture.",
                            ),
                            {"user": "finance", "role": "finance"},
                        )
                    assert partial.value.status_code == 422
                    assert case.status == "Pending Validation"
                    # Audit validation is complete from fresh Processor evidence. Finance
                    # export delivery or GL acknowledgment is outside this workflow.
                    result = await run_validation(
                        obligation.id,
                        db,
                        request,
                        {"user": "finance", "role": "finance"},
                    )
                    assert (result["verification_result"], result["case_status"]) == (
                        "Verified",
                        "Closed",
                    )
                    assert gl_batch.status == "Sent"
                else:
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id,
                            db,
                            request,
                            {"user": "finance", "role": "finance"},
                        )
                    assert refused.value.status_code == 422
                    assert "active currency-specific amount tolerance" in str(refused.value.detail)
                    assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_missing_refund_requires_complete_processor_and_bank_pairs_for_every_linked_return():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                action_at = utcnow() - timedelta(minutes=10)
                linked_returns = []
                links = []
                for index, reference in enumerate(("RETURN-A", "RETURN-B"), start=1):
                    source, row = transaction(
                        f"missing-refund-pos-{index}",
                        "S1",
                        action_at - timedelta(minutes=index),
                        f"return-{index}",
                    )
                    source.source_system = "POS"
                    row.transaction_type = "Return"
                    row.payment_reference = reference
                    row.signed_amount = Decimal("-10.00")
                    linked_returns.append((source, row))
                    links.append(
                        ExceptionTransaction(
                            exception_id="missing-refund-exception", transaction_id=row.id
                        )
                    )

                processor_source, processor_refund = transaction(
                    "missing-refund-processor", "S1", utcnow(), "processor-refund-a"
                )
                processor_source.source_system = "Processor"
                processor_refund.transaction_type = "Refund"
                processor_refund.payment_reference = "RETURN-A"
                processor_refund.signed_amount = Decimal("-10.00")
                bank_source, bank_deposit = transaction(
                    "missing-refund-bank", "S1", utcnow(), "bank-deposit-b"
                )
                bank_source.source_system = "Bank"
                bank_deposit.transaction_type = "Deposit"
                bank_deposit.payment_reference = "RETURN-B"
                bank_deposit.signed_amount = Decimal("-10.00")
                case = Case(
                    id="missing-refund-linked-case",
                    case_number="CASE-MISSING-REFUND-LINKED",
                    case_type="Missing Refund",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                )
                exception = DBException(
                    id="missing-refund-exception",
                    case_id=case.id,
                    exception_type="MISSING_REFUND",
                    exception_family="Payment Reconciliation",
                    source_system="POS",
                    detection_origin="Reconciliation",
                    detection_rule_id="MISSING_REFUND",
                    exception_amount=Decimal("20.00"),
                    estimated_exposure=Decimal("20.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id="missing-refund-linked-workflow",
                    case_id=case.id,
                    recommendation_id="missing-refund-linked-recommendation",
                    workflow_type="Refund Review",
                    state="Executed",
                    definition_version="test-v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id="missing-refund-linked-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="Both refunds and deposits match their investigated returns",
                    due_window_hours=24,
                    verification_rule="One-to-one POS return, Processor refund, and Bank deposit match",
                    created_at=action_at,
                )
                db.add_all(
                    [
                        *(record for pair in linked_returns for record in pair),
                        *links,
                        processor_source,
                        processor_refund,
                        bank_source,
                        bank_deposit,
                        case,
                        exception,
                        workflow,
                        obligation,
                    ]
                )
                await db.flush()
                with pytest.raises(HTTPException) as refused:
                    await require_linked_validation_evidence(
                        db,
                        case,
                        obligation,
                        [(processor_refund, processor_source), (bank_deposit, bank_source)],
                    )
                assert refused.value.status_code == 422
                assert case.status == "Pending Validation"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("processor_type", "pos_type"),
    [("Capture", "Sale"), ("Refund", "Return")],
    ids=["orphan-capture-sale", "orphan-refund-return"],
)
def test_orphan_payment_validation_requires_one_fresh_matching_pos_record(processor_type, pos_type):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from models import TransactionTender

                action_at = utcnow() - timedelta(minutes=10)
                processor_source, processor = transaction(
                    f"orphan-{processor_type.lower()}-source",
                    "S1",
                    action_at - timedelta(minutes=1),
                    f"orphan-{processor_type.lower()}-tx",
                )
                processor_source.source_system = "Processor"
                processor.transaction_type = processor_type
                processor.payment_reference = "PAY-ORPHAN-51"
                processor.signed_amount = Decimal("70.00")
                unrelated_processor_source, unrelated_processor = transaction(
                    f"orphan-{processor_type.lower()}-unrelated-source",
                    "S1",
                    action_at - timedelta(minutes=2),
                    f"orphan-{processor_type.lower()}-unrelated-tx",
                )
                unrelated_processor_source.source_system = "Processor"
                unrelated_processor.transaction_type = processor_type
                unrelated_processor.payment_reference = "PAY-UNRELATED-ORPHAN"
                unrelated_processor.signed_amount = Decimal("70.00")

                def pos_record(
                    record_id, reference="PAY-ORPHAN-51", amount="100.00", currency="USD"
                ):
                    source, row = transaction(record_id, "S1", utcnow(), f"tx-{record_id}")
                    source.source_system = "POS"
                    row.transaction_type = pos_type
                    row.payment_reference = reference
                    row.signed_amount = Decimal(amount)
                    row.currency = currency
                    return source, row

                candidates = {
                    "wrong-reference": pos_record("orphan-wrong-reference", "OTHER"),
                    "wrong-amount": pos_record("orphan-wrong-amount", amount="90.00"),
                    "wrong-currency": pos_record("orphan-wrong-currency", currency="EUR"),
                    "ambiguous-one": pos_record("orphan-ambiguous-one"),
                    "ambiguous-two": pos_record("orphan-ambiguous-two"),
                    "unrelated": pos_record("orphan-unrelated", "PAY-UNRELATED-ORPHAN"),
                    "valid": pos_record("orphan-valid"),
                }
                case = Case(
                    id=f"orphan-payment-{processor_type.lower()}-case",
                    case_number=f"CASE-ORPHAN-{processor_type.upper()}",
                    case_type="Orphan Payment",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Pending Validation",
                    investigation_status="Pending Validation",
                )
                exception = DBException(
                    id=f"orphan-payment-{processor_type.lower()}-exception",
                    case_id=case.id,
                    exception_type="ORPHAN_PAYMENT",
                    exception_family="Payment Reconciliation",
                    source_system="Processor",
                    detection_origin="Reconciliation",
                    detection_rule_id="ORPHAN_PAYMENT",
                    exception_amount=Decimal("70.00"),
                    estimated_exposure=Decimal("70.00"),
                    severity="High",
                    confidence="High",
                    close_impact="Yes",
                )
                workflow = Workflow(
                    id=f"orphan-payment-{processor_type.lower()}-workflow",
                    case_id=case.id,
                    recommendation_id=f"orphan-payment-{processor_type.lower()}-recommendation",
                    workflow_type="Manual Review",
                    state="Executed",
                    definition_version="v1",
                    current_step="Awaiting validation",
                )
                obligation = ValidationObligation(
                    id=f"orphan-payment-{processor_type.lower()}-validation",
                    case_id=case.id,
                    workflow_id=workflow.id,
                    expected_observation="A fresh POS transaction matches the earlier processor payment",
                    due_window_hours=24,
                    verification_rule="Unique payment reference, card amount, and currency match",
                    created_at=action_at,
                )
                tenders = [
                    TransactionTender(
                        id=f"{row.id}-card-tender",
                        transaction_id=row.id,
                        tender_type="Card",
                        amount=Decimal("90.00" if candidate_id == "wrong-amount" else "70.00"),
                    )
                    for candidate_id, (_source, row) in candidates.items()
                ]
                db.add_all(
                    [
                        processor_source,
                        processor,
                        unrelated_processor_source,
                        unrelated_processor,
                        *(record for pair in candidates.values() for record in pair),
                        *tenders,
                        case,
                        exception,
                        ExceptionTransaction(
                            exception_id=f"orphan-payment-{processor_type.lower()}-exception",
                            transaction_id=processor.id,
                        ),
                        workflow,
                        obligation,
                    ]
                )
                await db.commit()

                async def assert_rejected(candidate_ids):
                    with pytest.raises(HTTPException) as refused:
                        await run_validation(
                            obligation.id,
                            db,
                            ValidationRunRequest(
                                source_record_ids=candidate_ids,
                                rationale="Only one fresh POS payment matching the earlier processor record should pass.",
                            ),
                            {"user": "finance", "role": "finance"},
                        )
                    assert refused.value.status_code == 422
                    assert "exactly one fresh POS/OMS" in str(refused.value.detail)
                    assert case.status == "Pending Validation"

                for invalid_id in ("wrong-reference", "wrong-amount", "wrong-currency"):
                    await assert_rejected([candidates[invalid_id][0].id])
                await assert_rejected(
                    [candidates["ambiguous-one"][0].id, candidates["ambiguous-two"][0].id]
                )
                await assert_rejected([candidates["unrelated"][0].id])

                result = await run_validation(
                    obligation.id,
                    db,
                    ValidationRunRequest(
                        source_record_ids=[candidates["valid"][0].id],
                        rationale="The fresh POS sale or return matches the earlier processor reference and card amount.",
                    ),
                    {"user": "finance", "role": "finance"},
                )
                assert (result["verification_result"], result["case_status"]) == (
                    "Verified",
                    "Closed",
                )
        finally:
            await engine.dispose()

    asyncio.run(run())
