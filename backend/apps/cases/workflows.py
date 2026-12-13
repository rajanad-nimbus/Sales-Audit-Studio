"""Case investigation, workflow execution, and validation endpoints."""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from database import get_db
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from integrations.ontology import nimbus
from model_base import utcnow
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import investigation_service
from apps.cases.models import (
    Case,
    EvidenceSnapshot,
    ExceptionTransaction,
    PolicyEvaluation,
    ValidationObligation,
    Workflow,
)
from apps.cases.models import Exception as DBException
from apps.cases.payment_matching import linked_payment_observation
from apps.cases.schemas import Recommendation as RecommendationSchema
from apps.cases.schemas import ValidationRunRequest, ValidationWaiveRequest
from apps.ingest.audit_rules import return_over_sold_ids
from apps.ingest.common import LINEAGE
from apps.ingest.models import ReconciliationPolicy, RegisterEvent, SourceRecord
from apps.ingest.pos_formats import standard
from apps.security import scope
from apps.security.authentication import require_role
from apps.transactions import detail as transaction_detail
from apps.transactions.models import CanonicalTransaction, TransactionTender

router = APIRouter()


def _utc_datetime(value: datetime) -> datetime:
    """Normalize database timestamps before comparing event chronology."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


GENERIC_VALIDATION_TYPES = {
    "MISSING_TRAN",
    "TIMING_DIFFERENCE",
    "MISSING_REFUND",
    "RETURN_OVER_SOLD",
    "RETURN_REF_REQ",
    "RETURN_LINK_UNRESOLVED",
    "UNMATCHED_SALE",
    "AMOUNT_MISMATCH",
    "ORPHAN_PAYMENT",
    "BANK_VARIANCE",
    "MISSING_DEPOSIT",
    "BALANCING_VARIANCE",
    "INCOMPLETE_FEED",
    "MISSING_TRAN_BIG_GAP",
    "FUTURE_DATED_TRANSACTION",
    "VOID_NO_ORIG",
    "CONNECTOR_TIMEOUT",
    "SHOPIFY_UNMATCHED_REFUND",
    "SHOPIFY_EOD_TOTAL_MISMATCH",
    "SHOPIFY_INCOMPLETE_FEED",
}
CORRECTED_DETAIL_REVIEW_TYPES = {
    "ITEM_DETAIL_MISSING",
    "SKU_NOT_FOUND",
    "TAX_MISMATCH",
    "DISCOUNT_EXCEEDS_ITEM_PRICE",
    "DISCOUNT_EXCEEDS_TRANSACTION",
    "NEGATIVE_SELLING_PRICE",
    "DISC_REASON_REQ",
    "TENDER_MISSING",
    "TENDER_NOT_FOUND",
    "TENDER_REF_REQ",
    "TENDER_OVER_LIMIT",
    "TRAN_OUT_BAL",
    "REGISTER_NOT_FOUND",
    "CASHIER_NOT_FOUND",
    "STORE_NOT_FOUND",
}
REGISTER_EVENT_CORRECTION_TYPES = {"PAIDOUT_REASON_REQ"}
SHOPIFY_DECISION_REVIEW_TYPES = {"SHOPIFY_POSSIBLE_DUPLICATE_ORDER"}
SHOPIFY_REVISION_REVIEW_TYPES = {"SHOPIFY_ORDER_REVISION_REVIEW"}
FINANCE_WAIVER_TYPES = {
    "DUPLICATE_SALES",
    "NOSALE_EXCESS",
    "PVOID_AFTER_EXPORT",
    "EXCESSIVE_VOIDS",
    "EXCESSIVE_REFUNDS",
    "SHOPIFY_DUPLICATE_ORDER",
    "SHOPIFY_OVERAGE_REFUND",
    "SHOPIFY_PARTIAL_REFUND",
    "SHOPIFY_REFUND_MANUAL_REVIEW",
}
VALIDATION_ROUTE_TYPES = (
    GENERIC_VALIDATION_TYPES
    | CORRECTED_DETAIL_REVIEW_TYPES
    | REGISTER_EVENT_CORRECTION_TYPES
    | SHOPIFY_DECISION_REVIEW_TYPES
    | SHOPIFY_REVISION_REVIEW_TYPES
    | FINANCE_WAIVER_TYPES
    | {"CONFIGURED_RULE_VARIANCE"}
)


def validation_route(exception_types: set[str]) -> str:
    """Return the supported post-action validation path for a case's exception set."""
    if not exception_types or not exception_types <= VALIDATION_ROUTE_TYPES:
        return "unmapped"
    if "CONFIGURED_RULE_VARIANCE" in exception_types:
        return "configured_total" if len(exception_types) == 1 else "finance_review"
    if exception_types <= GENERIC_VALIDATION_TYPES:
        return "generic"
    if exception_types <= CORRECTED_DETAIL_REVIEW_TYPES:
        return "corrected_detail"
    if exception_types <= REGISTER_EVENT_CORRECTION_TYPES:
        return "register_event_correction"
    if exception_types <= SHOPIFY_DECISION_REVIEW_TYPES:
        return "shopify_duplicate_review"
    if exception_types <= SHOPIFY_REVISION_REVIEW_TYPES:
        return "shopify_revision_review"
    if exception_types <= FINANCE_WAIVER_TYPES:
        return "finance_waiver"
    return "finance_review"


GENERIC_VALIDATION_GUIDANCE = {
    "MISSING_TRAN": (
        "Select a fresh POS transaction matching the register and sequence number.",
        "Every gap needs a matching record; dismissed gaps do not count.",
    ),
    "TIMING_DIFFERENCE": (
        "Select a fresh Processor refund matching reference, amount, and currency.",
        "Timing classification alone does not prove settlement.",
    ),
    "MISSING_REFUND": (
        "Select a fresh Processor refund and Bank deposit matching the POS return by reference, amount, and currency.",
        "Both records must match; unrelated records do not clear the finding.",
    ),
    "RETURN_OVER_SOLD": (
        "Select a fresh POS return linked to the investigated sale.",
        "Cumulative return quantity per item must not exceed the sold quantity.",
    ),
    "RETURN_REF_REQ": (
        "Select a fresh POS return with the same register and transaction number as each investigated return, and with an exact original-sale reference.",
        "The approved Return-reference rule must still be active and clear for every corrected return; do not infer or substitute an original sale.",
    ),
    "RETURN_LINK_UNRESOLVED": (
        "Select the exact newly received POS or OMS Sale referenced by each pending Return, or a fresh corrected Return matching its register and transaction number.",
        "The exact supplied reference must resolve to one linked Sale from the same source system; cross-Store links require the current approved policy.",
    ),
    "UNMATCHED_SALE": (
        "Select a fresh Processor capture matching the POS sale by reference, card amount, and currency.",
        "Split tenders use the card amount; ambiguous matches remain open.",
    ),
    "AMOUNT_MISMATCH": (
        "Select a fresh Processor capture matching the POS sale by reference and currency.",
        "Capture variance must be within the active currency tolerance.",
    ),
    "ORPHAN_PAYMENT": (
        "Select a fresh POS/OMS sale or return matching the Processor record by reference, card amount, and currency.",
        "Exactly one match is required; ambiguous records remain open.",
    ),
    "BANK_VARIANCE": (
        "Select a newly received Bank deposit for this settlement date and currency.",
        "Referenced and daily Bank totals must balance to matched Processor settlements.",
    ),
    "MISSING_DEPOSIT": (
        "Select a newly received Bank deposit for this settlement date and currency.",
        "Referenced and daily Bank totals must balance to matched Processor settlements.",
    ),
    "BALANCING_VARIANCE": (
        "Select a newly received POS or OMS control manifest for this store day and currency.",
        "Declared count and amount must match current source transactions, excluding identified duplicates.",
    ),
    "INCOMPLETE_FEED": (
        "Select a newly received POS or OMS control manifest for this store day and currency.",
        "Feed count and declared amount must match; any remaining gap or variance keeps the case open.",
    ),
    "MISSING_TRAN_BIG_GAP": (
        "Select a newly received POS or OMS control manifest for this store day and currency.",
        "Declared count and amount must match; a large sequence gap or incomplete feed keeps the case open.",
    ),
    "FUTURE_DATED_TRANSACTION": (
        "Compare the source business date with the Store-local date at intake using the recorded processing timestamp and ERP-synced Store timezone.",
        "Correct the source business date upstream and synchronize it before a fresh audit; never change the source date or Store timezone in Sales Audit.",
    ),
    "VOID_NO_ORIG": (
        "Select a fresh POS sale matching the post-void's original register and transaction number.",
        "Each post-void needs exactly one match; similar or ambiguous sales do not count.",
    ),
    "CONNECTOR_TIMEOUT": (
        "Select the newest Shopify day total after the connector retry for this store day and currency.",
        "Order/refund counts and amounts must match current transactions; remaining gaps keep the case open.",
    ),
    "SHOPIFY_UNMATCHED_REFUND": (
        "Select the Shopify order with the exact ID linked to each refund; it may have an earlier business date.",
        "Each refund needs one same-store, same-currency order dated no later than the refund.",
    ),
    "SHOPIFY_EOD_TOTAL_MISMATCH": (
        "Select the newest Shopify day total for this store day and currency.",
        "Order/refund counts and amounts must match current transactions.",
    ),
    "SHOPIFY_INCOMPLETE_FEED": (
        "Select the newest Shopify day total for this store day and currency.",
        "Every declared Shopify order and refund must be present.",
    ),
}


def validation_guidance(exception_types: set[str]) -> list[str]:
    """Return the distinct checks the generic verifier will enforce for this case."""
    if not exception_types or not exception_types <= GENERIC_VALIDATION_TYPES:
        return []
    return list(
        dict.fromkeys(
            instruction
            for exception_type in sorted(exception_types & GENERIC_VALIDATION_TYPES)
            for instruction in GENERIC_VALIDATION_GUIDANCE[exception_type]
        )
    )


@router.post("/api/cases/{case_id}/investigate", response_model=RecommendationSchema)
async def investigate_case(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    """Run the Investigation agent for a case."""
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    scope.require_store(_, case.store_id)
    if case.status in ("Resolving", "Pending Validation", "Closed"):
        raise HTTPException(status_code=409, detail=f"Case is {case.status}")
    exceptions = (
        (await db.execute(select(DBException).where(DBException.case_id == case_id)))
        .scalars()
        .all()
    )
    if not exceptions:
        # Evidence snapshots hang off an exception; synthetic volume-test cases have none.
        raise HTTPException(
            status_code=409,
            detail="This case has no exceptions to investigate. It is likely a synthetic demo case.",
        )
    rec = await investigation_service.run_investigation(db, case, exceptions)
    await db.commit()
    await db.refresh(rec)
    return rec


@router.get("/api/workflows")
async def list_workflows(
    case_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    query = select(Workflow).join(Case, Case.id == Workflow.case_id)
    if case_id:
        query = query.where(Workflow.case_id == case_id)
    query = (
        scope.restrict(query, user, Case.store_id).order_by(Workflow.created_at.desc()).limit(100)
    )
    rows = (await db.execute(query)).scalars().all()
    return [
        {
            "id": w.id,
            "case_id": w.case_id,
            "workflow_type": w.workflow_type,
            "state": w.state,
            "current_step": w.current_step,
            "created_at": w.created_at,
        }
        for w in rows
    ]


@router.post("/api/workflows/{workflow_id}/report-completion")
@router.post("/api/workflows/{workflow_id}/execute", include_in_schema=False)
async def execute_workflow(
    workflow_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    """Record an approved action as completed outside Sales Audit Studio and open validation."""
    workflow_case_id = (
        await db.execute(select(Workflow.case_id).where(Workflow.id == workflow_id))
    ).scalar_one_or_none()
    if workflow_case_id is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == workflow_case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    wf = (
        await db.execute(
            select(Workflow)
            .where(Workflow.id == workflow_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if wf is None or wf.case_id != case.id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    scope.require_store(_, case.store_id)
    if wf.state != "Pending":
        raise HTTPException(status_code=409, detail=f"Workflow is {wf.state}")
    if case.amount_needs_review:
        raise HTTPException(
            status_code=409, detail="Case amounts require finance review before workflow execution"
        )
    if case.status != "Resolving":
        raise HTTPException(
            status_code=409, detail=f"Case is {case.status}; workflow execution is not allowed"
        )
    ob = nimbus.record_action_completion(db, case, wf, actor=_.get("user") or "unknown")
    await db.commit()
    return {
        "workflow_id": wf.id,
        "state": wf.state,
        "validation_id": ob.id,
        "action_execution": "user_reported_external_completion",
    }


@router.get("/api/validations")
async def list_validations(
    case_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    query = select(ValidationObligation).join(Case, Case.id == ValidationObligation.case_id)
    if case_id:
        query = query.where(ValidationObligation.case_id == case_id)
    query = (
        scope.restrict(query, user, Case.store_id)
        .order_by(ValidationObligation.created_at.desc())
        .limit(100)
    )
    rows = (await db.execute(query)).scalars().all()
    exception_types_by_case: dict[str, set[str]] = {}
    if rows:
        linked_exceptions = await db.execute(
            select(DBException.case_id, DBException.exception_type).where(
                DBException.case_id.in_({row.case_id for row in rows})
            )
        )
        for linked_case_id, exception_type in linked_exceptions:
            exception_types_by_case.setdefault(linked_case_id, set()).add(exception_type)
    return [
        {
            "id": v.id,
            "case_id": v.case_id,
            "workflow_id": v.workflow_id,
            "status": v.status,
            "expected_observation": v.expected_observation,
            "verification_result": v.verification_result,
            "due_window_hours": v.due_window_hours,
            "validation_route": validation_route(exception_types_by_case.get(v.case_id, set())),
            "validation_guidance": validation_guidance(
                exception_types_by_case.get(v.case_id, set())
            ),
        }
        for v in rows
    ]


@router.post("/api/validations/{validation_id}/run")
async def run_validation(
    validation_id: str,
    db: AsyncSession = Depends(get_db),
    req: ValidationRunRequest = Body(...),
    _: dict = Depends(require_role("finance", "it")),
):
    """Verify a workflow only from source observations received after it was executed."""
    obligation_case_id = (
        await db.execute(
            select(ValidationObligation.case_id).where(ValidationObligation.id == validation_id)
        )
    ).scalar_one_or_none()
    if obligation_case_id is None:
        raise HTTPException(status_code=404, detail="Validation not found")
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == obligation_case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")
    scope.require_store(_, case.store_id)
    wf_id = (
        await db.execute(
            select(ValidationObligation.workflow_id).where(ValidationObligation.id == validation_id)
        )
    ).scalar_one_or_none()
    if wf_id is None:
        raise HTTPException(status_code=404, detail="Validation not found")
    wf = (
        await db.execute(
            select(Workflow)
            .where(Workflow.id == wf_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    ob = (
        await db.execute(
            select(ValidationObligation)
            .where(ValidationObligation.id == validation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ob is None or wf is None or ob.case_id != case.id or wf.case_id != case.id:
        raise HTTPException(status_code=404, detail="Validation not found")
    if ob.status == "Complete":
        raise HTTPException(status_code=409, detail="Already verified")
    if case.amount_needs_review:
        raise HTTPException(
            status_code=409, detail="Case amounts require finance review before validation"
        )
    if case.status != "Pending Validation" or wf.state not in {"Reported", "Executed"}:
        raise HTTPException(
            status_code=409, detail="Case or workflow is no longer awaiting validation"
        )
    exception_types = set(
        (
            await db.execute(
                select(DBException.exception_type).where(DBException.case_id == case.id)
            )
        ).scalars()
    )
    finance_posting_types = exception_types & {"GL_VARIANCE", "MISSING_GL_POSTING"}
    if finance_posting_types:
        raise HTTPException(
            status_code=422,
            detail=(
                "Finance posting references cannot be validated in Sales Audit. "
                "Finance owns ledger posting and confirms posting in its financial system."
            ),
        )
    unmatched_refund_rows = (
        await _exception_linked_transactions(
            db,
            case,
            ob,
            {"SHOPIFY_UNMATCHED_REFUND"},
            "Shopify",
            {"Refund"},
        )
        if "SHOPIFY_UNMATCHED_REFUND" in exception_types
        else []
    )
    unmatched_order_references = {
        transaction.payment_reference
        for transaction, _source in unmatched_refund_rows
        if transaction.payment_reference
    }
    selected_source_records = (
        (
            await db.execute(
                select(SourceRecord).where(
                    SourceRecord.id.in_(req.source_record_ids),
                    SourceRecord.received_at >= ob.created_at,
                )
            )
        )
        .scalars()
        .all()
    )
    source_date_scope = validation_source_date_scope(case, exception_types)
    if unmatched_order_references:
        source_date_scope = or_(
            source_date_scope,
            and_(
                CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                CanonicalTransaction.transaction_type == "Order",
                CanonicalTransaction.currency == case.currency,
                CanonicalTransaction.payment_reference.in_(unmatched_order_references),
                SourceRecord.source_system == "Shopify",
            ),
        )
    rows = (
        await db.execute(
            select(CanonicalTransaction, SourceRecord)
            .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .where(
                CanonicalTransaction.store_id == case.store_id,
                source_date_scope,
                SourceRecord.id.in_(req.source_record_ids),
                SourceRecord.received_at >= ob.created_at,
            )
        )
    ).all()
    control_manifest_rows = [
        (source, data)
        for source in selected_source_records
        if (data := source_control_manifest_data(source)) is not None
        and data["store_id"] == case.store_id
        and data["business_date"] == case.business_date
        and data["currency"] == case.currency
    ]
    shopify_day_total_rows = [
        (source, data)
        for source in selected_source_records
        if (data := shopify_day_total_data(source)) is not None
        and data["store_id"] == case.store_id
        and data["business_date"] == case.business_date
        and data["currency"] == case.currency
    ]
    valid_source_ids = {source.id for _transaction, source in rows}
    valid_source_ids.update(source.id for source, _data in control_manifest_rows)
    valid_source_ids.update(source.id for source, _data in shopify_day_total_rows)
    if len(selected_source_records) != len(req.source_record_ids) or len(valid_source_ids) != len(
        req.source_record_ids
    ):
        raise HTTPException(
            status_code=422,
            detail="Every selected source record must be fresh and belong to this case's store day or settlement scope",
        )
    await require_linked_validation_evidence(
        db, case, ob, rows, control_manifest_rows, shopify_day_total_rows
    )
    fresh = [
        {
            "source_record_id": record.id,
            "transaction_id": transaction.id,
            "source_system": record.source_system,
        }
        for transaction, record in rows
    ]
    fresh.extend(
        {
            "source_record_id": source.id,
            "transaction_id": None,
            "source_system": source.source_system,
            "transaction_type": "Control Manifest",
        }
        for source, _data in control_manifest_rows
    )
    fresh.extend(
        {
            "source_record_id": source.id,
            "transaction_id": None,
            "source_system": source.source_system,
            "transaction_type": "Shopify Day Total",
        }
        for source, _data in shopify_day_total_rows
    )
    primary = (
        await db.execute(
            select(DBException)
            .where(DBException.case_id == case.id)
            .order_by(DBException.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    db.add(
        EvidenceSnapshot(
            id=str(uuid.uuid4()),
            case_id=case.id,
            exception_id=primary.id if primary else "",
            evidence_type="Validation observation",
            evidence_status="Complete",
            source_system=fresh[0]["source_system"],
            evidence_data={
                "source_record_ids": [item["source_record_id"] for item in fresh],
                "validation_id": ob.id,
                "rationale": req.rationale,
            },
            retrieved_at=utcnow(),
        )
    )
    nimbus.validate(
        db,
        case,
        wf,
        ob,
        fresh,
        rationale=req.rationale,
        actor=_.get("user") or "ontology.user",
    )
    await db.commit()
    return {
        "status": ob.status,
        "verification_result": ob.verification_result,
        "case_status": case.status,
    }


async def require_linked_validation_evidence(
    db, case, obligation, fresh_rows, control_manifest_rows=(), shopify_day_total_rows=()
) -> None:
    """Require a class-specific verifier before fresh source records can close a case."""
    exception_types = set(
        (
            await db.execute(
                select(DBException.exception_type).where(DBException.case_id == case.id)
            )
        ).scalars()
    )
    if not exception_types:
        raise HTTPException(
            status_code=422,
            detail="Validation requires at least one linked case exception",
        )
    control_exception_types = exception_types & {
        "BALANCING_VARIANCE",
        "INCOMPLETE_FEED",
        "MISSING_TRAN_BIG_GAP",
    }
    if control_exception_types:
        await require_reconciled_control_manifests(
            db, case, control_exception_types, control_manifest_rows
        )
    shopify_exception_types = exception_types & {
        "CONNECTOR_TIMEOUT",
        "SHOPIFY_EOD_TOTAL_MISMATCH",
        "SHOPIFY_INCOMPLETE_FEED",
    }
    if shopify_exception_types:
        await require_reconciled_shopify_day_total(db, case, obligation, shopify_day_total_rows)
    if "MISSING_TRAN" in exception_types:
        from apps.ingest.sequence import find_gaps, undismissed_gaps

        gaps = await find_gaps(db, case.business_date, store_id=case.store_id)
        active = await undismissed_gaps(db, gaps)
        day_key = (case.store_id, case.business_date)
        if active.get(day_key):
            raise HTTPException(
                status_code=422,
                detail="Resolve or dismiss all register sequence gaps before validating this case",
            )
        active_by_register = active.get(day_key, {})
        dismissed_gap_exists = any(
            set(numbers) - set(active_by_register.get(register, []))
            for register, numbers in gaps.get(day_key, {}).items()
        )
        if dismissed_gap_exists:
            raise HTTPException(
                status_code=422,
                detail=(
                    "A dismissed register sequence gap requires a reviewed Finance waiver; "
                    "a new transaction cannot verify that no transaction was missing"
                ),
            )
        from apps.ingest.sequence import parse

        if not any(
            source.source_system == "POS"
            and transaction.register_id
            and parse(transaction.transaction_number) is not None
            for transaction, source in fresh_rows
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs a fresh POS transaction with a register and sequence "
                    "number, then a clear register-sequence rule"
                ),
            )
    if "CONFIGURED_RULE_VARIANCE" in exception_types:
        raise HTTPException(
            status_code=422,
            detail=(
                "Configured total-rule validation must use the current cleared total version "
                "through Finance review; transaction records cannot verify this control"
            ),
        )
    unsupported_types = exception_types - GENERIC_VALIDATION_TYPES
    if unsupported_types:
        routes = []
        corrected_detail_types = unsupported_types & CORRECTED_DETAIL_REVIEW_TYPES
        register_event_types = unsupported_types & REGISTER_EVENT_CORRECTION_TYPES
        shopify_decision_types = unsupported_types & SHOPIFY_DECISION_REVIEW_TYPES
        shopify_revision_types = unsupported_types & SHOPIFY_REVISION_REVIEW_TYPES
        if corrected_detail_types:
            routes.append(
                "corrected transaction-detail findings ("
                f"{', '.join(sorted(corrected_detail_types))}) through the Finance "
                "corrected-detail review"
            )
        if register_event_types:
            routes.append(
                f"register-event findings ({', '.join(sorted(register_event_types))}) through "
                "the audited maker-checker correction"
            )
        if shopify_decision_types:
            routes.append(
                f"possible duplicate Shopify findings ({', '.join(sorted(shopify_decision_types))}) "
                "through the customer-confirmed duplicate review"
            )
        if shopify_revision_types:
            routes.append(
                f"Shopify order revision findings ({', '.join(sorted(shopify_revision_types))}) "
                "through a governed transaction correction and re-audit"
            )
        waiver_types = (
            unsupported_types
            - CORRECTED_DETAIL_REVIEW_TYPES
            - REGISTER_EVENT_CORRECTION_TYPES
            - SHOPIFY_DECISION_REVIEW_TYPES
            - SHOPIFY_REVISION_REVIEW_TYPES
        )
        if waiver_types:
            routes.append(
                f"other findings ({', '.join(sorted(waiver_types))}) through the audited "
                "Finance waiver"
            )
        codes = ", ".join(sorted(unsupported_types))
        raise HTTPException(
            status_code=422,
            detail=(
                f"No generic linked validation rule is defined for {codes}. "
                f"Use these Finance review paths: {'; '.join(routes)}"
            ),
        )
    if "RETURN_REF_REQ" in exception_types:
        await require_return_reference_recheck(db, case, obligation, fresh_rows)
    if "RETURN_LINK_UNRESOLVED" in exception_types:
        await require_return_link_recheck(db, case, obligation, fresh_rows)
    if "SHOPIFY_UNMATCHED_REFUND" in exception_types:
        linked_refunds = await _exception_linked_transactions(
            db,
            case,
            obligation,
            {"SHOPIFY_UNMATCHED_REFUND"},
            "Shopify",
            {"Refund"},
        )
        if (
            not case.currency
            or not linked_refunds
            or any(
                refund.currency != case.currency or not refund.payment_reference
                for refund, _source in linked_refunds
            )
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs linked Shopify refunds with an exact order ID and case currency"
                ),
            )
        order_references = {refund.payment_reference for refund, _source in linked_refunds}
        fresh_orders = (
            (
                await db.execute(
                    select(CanonicalTransaction)
                    .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                    .where(
                        CanonicalTransaction.store_id == case.store_id,
                        CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                        CanonicalTransaction.transaction_type == "Order",
                        CanonicalTransaction.currency == case.currency,
                        CanonicalTransaction.payment_reference.in_(order_references),
                        SourceRecord.source_system == "Shopify",
                        SourceRecord.received_at >= obligation.created_at,
                    )
                )
            )
            .scalars()
            .all()
        )
        for refund, _source in linked_refunds:
            matches = [
                order
                for order in fresh_orders
                if order.payment_reference == refund.payment_reference
                and _utc_datetime(order.event_timestamp) <= _utc_datetime(refund.event_timestamp)
            ]
            selected_matches = [
                transaction
                for transaction, source in fresh_rows
                if source.source_system == "Shopify"
                and transaction.transaction_type == "Order"
                and transaction.id in {order.id for order in matches}
            ]
            if len(matches) != 1 or len(selected_matches) != 1:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Validation needs exactly one fresh Shopify order for every linked refund, "
                        "matching its order ID, store, currency, and chronology"
                    ),
                )
    if "VOID_NO_ORIG" in exception_types:
        void_events = (
            (
                await db.execute(
                    select(RegisterEvent).where(
                        RegisterEvent.store_id == case.store_id,
                        RegisterEvent.business_date == case.business_date,
                        RegisterEvent.event_type == standard.POST_VOID,
                        RegisterEvent.audit_code == "VOID_NO_ORIG",
                    )
                )
            )
            .scalars()
            .all()
        )
        fresh_originals = [
            transaction
            for transaction, source in fresh_rows
            if source.source_system == "POS" and transaction.transaction_type in {"Sale", "Return"}
        ]

        def matches_post_void(event, transaction):
            expected_register = event.original_register_id or event.register_id
            return (
                event.original_transaction_number is not None
                and transaction.store_id == event.store_id
                and transaction.business_date == event.business_date
                and transaction.register_id == expected_register
                and transaction.transaction_number == event.original_transaction_number
            )

        if not _matches_every_linked_transaction(void_events, fresh_originals, matches_post_void):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs exactly one fresh POS sale or return for every post-void, "
                    "matching its original register and transaction number"
                ),
            )
        for event in void_events:
            event.audit_code = None
    if "TIMING_DIFFERENCE" in exception_types:
        earlier_refunds = await _exception_linked_transactions(
            db, case, obligation, {"TIMING_DIFFERENCE"}, "Processor", {"Refund"}
        )
        fresh_refunds = [
            (transaction, source)
            for transaction, source in fresh_rows
            if source.source_system == "Processor" and transaction.transaction_type == "Refund"
        ]
        if not _matches_every_linked_transaction(
            [transaction for transaction, _ in earlier_refunds],
            [transaction for transaction, _ in fresh_refunds],
            linked_payment_observation,
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs a fresh processor refund matching the earlier refund's "
                    "payment reference, amount, and currency"
                ),
            )

    if exception_types & {"UNMATCHED_SALE", "AMOUNT_MISMATCH"}:
        from apps.corrections.effects import effective_amounts

        earlier_sales = await _exception_linked_transactions(
            db,
            case,
            obligation,
            exception_types & {"UNMATCHED_SALE", "AMOUNT_MISMATCH"},
            "POS",
            {"Sale"},
        )
        sales = [transaction for transaction, _source in earlier_sales]
        if not sales:
            raise HTTPException(
                status_code=422,
                detail="Validation needs the earlier POS sale records for this case",
            )
        tender_rows = (
            await db.execute(
                select(TransactionTender).where(
                    TransactionTender.transaction_id.in_([sale.id for sale in sales])
                )
            )
        ).scalars()
        tenders_by_sale: dict[str, list[dict]] = {}
        for tender in tender_rows:
            tenders_by_sale.setdefault(tender.transaction_id, []).append(
                {"tender_type": tender.tender_type, "amount": tender.amount}
            )
        amounts = await effective_amounts(db, sales)
        fresh_captures = [
            transaction
            for transaction, source in fresh_rows
            if source.source_system == "Processor" and transaction.transaction_type == "Capture"
        ]
        policy = (
            await db.execute(
                select(ReconciliationPolicy)
                .where(ReconciliationPolicy.active.is_(True))
                .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        policy_tolerance = policy.amount_tolerance if policy else Decimal("0")
        tolerance_currency = policy.amount_tolerance_currency if policy else "USD"

        def matches_sale(sale, capture, tolerance):
            expected_amount = transaction_detail.card_amount(
                tenders_by_sale.get(sale.id, []), amounts[sale.id]
            )
            return expected_amount > 0 and linked_payment_observation(
                sale,
                capture,
                expected_amount=expected_amount,
                amount_tolerance=(
                    tolerance if sale.currency == tolerance_currency else Decimal("0")
                ),
            )

        if "UNMATCHED_SALE" in exception_types and not _matches_every_linked_transaction(
            sales,
            fresh_captures,
            lambda sale, capture: matches_sale(sale, capture, Decimal("0")),
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs exactly one fresh Processor capture for every investigated POS "
                    "sale, matched by stable payment reference, expected card amount, and currency"
                ),
            )
        if "AMOUNT_MISMATCH" in exception_types and not _matches_every_linked_transaction(
            sales,
            fresh_captures,
            lambda sale, capture: matches_sale(sale, capture, policy_tolerance),
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs exactly one fresh Processor capture for every investigated POS "
                    "sale within the active currency-specific amount tolerance"
                ),
            )

    if "ORPHAN_PAYMENT" in exception_types:
        from apps.corrections.effects import effective_amounts

        earlier_processor_rows = await _exception_linked_transactions(
            db, case, obligation, {"ORPHAN_PAYMENT"}, "Processor", {"Capture", "Refund"}
        )
        processor_records = [transaction for transaction, _source in earlier_processor_rows]
        if not processor_records:
            raise HTTPException(
                status_code=422,
                detail="Validation needs the earlier Processor capture or refund for this case",
            )
        fresh_pos_records = [
            transaction
            for transaction, source in fresh_rows
            if source.source_system in {"POS", "OMS"}
            and transaction.transaction_type in {"Sale", "Return"}
        ]
        tenders = (
            await db.execute(
                select(TransactionTender).where(
                    TransactionTender.transaction_id.in_([row.id for row in fresh_pos_records])
                )
            )
        ).scalars()
        tenders_by_transaction: dict[str, list[dict]] = {}
        for tender in tenders:
            tenders_by_transaction.setdefault(tender.transaction_id, []).append(
                {"tender_type": tender.tender_type, "amount": tender.amount}
            )
        amounts = await effective_amounts(db, fresh_pos_records)

        def matches_orphan(processor, candidate):
            expected_type = "Sale" if processor.transaction_type == "Capture" else "Return"
            expected_amount = transaction_detail.card_amount(
                tenders_by_transaction.get(candidate.id, []), amounts[candidate.id]
            )
            return (
                candidate.transaction_type == expected_type
                and expected_amount > 0
                and linked_payment_observation(
                    candidate, processor, expected_amount=expected_amount
                )
            )

        if not _matches_every_linked_transaction(
            processor_records, fresh_pos_records, matches_orphan
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs exactly one fresh POS/OMS sale or return for every investigated "
                    "Processor payment, matched by stable payment reference, expected card "
                    "amount, and currency"
                ),
            )

    if "MISSING_REFUND" in exception_types:
        earlier_returns = await _exception_linked_transactions(
            db, case, obligation, {"MISSING_REFUND"}, "POS", {"Return"}
        )
        processor_refunds = [
            transaction
            for transaction, source in fresh_rows
            if source.source_system == "Processor" and transaction.transaction_type == "Refund"
        ]
        bank_deposits = [
            transaction
            for transaction, source in fresh_rows
            if source.source_system == "Bank" and transaction.transaction_type == "Deposit"
        ]

        returns = [transaction for transaction, _ in earlier_returns]
        if not _matches_every_linked_transaction(
            returns, processor_refunds, linked_payment_observation
        ) or not _matches_every_linked_transaction(
            returns, bank_deposits, linked_payment_observation
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs fresh processor refund and bank deposit records matching "
                    "the POS return's payment reference, amount, and currency"
                ),
            )

    if exception_types & {"BANK_VARIANCE", "MISSING_DEPOSIT"}:
        if not case.currency:
            raise HTTPException(
                status_code=422,
                detail="Bank validation requires the case currency to scope the settlement",
            )
        if not any(
            source.source_system == "Bank"
            and transaction.settlement_date == case.business_date
            and transaction.currency == case.currency
            for transaction, source in fresh_rows
        ):
            raise HTTPException(
                status_code=422,
                detail="Validation needs a fresh Bank deposit for this settlement date and currency",
            )
        findings = []

        def collect_finding(*finding):
            findings.append(finding)

        policy = (
            await db.execute(
                select(ReconciliationPolicy)
                .where(ReconciliationPolicy.active.is_(True))
                .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        from apps.ingest.controls import run_bank_settlement_controls

        await run_bank_settlement_controls(
            db,
            case.business_date,
            {case.store_id},
            collect_finding,
            policy.amount_tolerance if policy else Decimal("0"),
            policy.amount_tolerance_currency if policy else "USD",
        )
        unresolved = [
            finding
            for finding in findings
            if finding[0] in {"BANK_VARIANCE", "MISSING_DEPOSIT"}
            and finding[1] == case.store_id
            and finding[2] == case.business_date
            and finding[4] == case.currency
        ]
        if unresolved:
            raise HTTPException(
                status_code=422,
                detail=(
                    "The current Bank settlement still differs from matched Processor settlements "
                    "for this settlement date and currency"
                ),
            )

    if "RETURN_OVER_SOLD" in exception_types:
        snapshots = (
            (
                await db.execute(
                    select(EvidenceSnapshot)
                    .where(
                        EvidenceSnapshot.case_id == case.id,
                        EvidenceSnapshot.evidence_type == "Return detail",
                    )
                    .order_by(EvidenceSnapshot.retrieved_at.desc(), EvidenceSnapshot.id.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_return_snapshot = snapshots[0] if snapshots else None
        latest_is_stale = bool(
            latest_return_snapshot
            and (
                latest_return_snapshot.evidence_status == "Stale"
                or (latest_return_snapshot.evidence_data or {}).get("source_records_stale")
            )
        )
        if latest_is_stale:
            raise HTTPException(
                status_code=422,
                detail=(
                    "The investigated POS return evidence is stale after source records changed; "
                    "rerun the investigation before validating this case"
                ),
            )
        complete_return_snapshots = [
            snapshot for snapshot in snapshots if snapshot.evidence_status == "Complete"
        ]
        return_ids = {
            transaction_id
            for snapshot in complete_return_snapshots
            for transaction_id in (
                (snapshot.evidence_data or {}).get("canonical_transaction_ids", [])
                if isinstance(
                    (snapshot.evidence_data or {}).get("canonical_transaction_ids", []), list
                )
                else []
            )
            if isinstance(transaction_id, str)
        }
        affected_returns = (
            (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.id.in_(return_ids),
                        CanonicalTransaction.store_id == case.store_id,
                        CanonicalTransaction.business_date == case.business_date,
                        CanonicalTransaction.transaction_type.in_(("Return", "Refund")),
                    )
                )
            )
            .scalars()
            .all()
            if return_ids
            else []
        )
        if not affected_returns:
            raise HTTPException(
                status_code=422,
                detail="Validation needs the investigated POS return records for this case",
            )
        sale_ids = {row.original_transaction_id for row in affected_returns} - {None}
        fresh_returns = [
            (transaction, source)
            for transaction, source in fresh_rows
            if source.source_system == "POS"
            and transaction.transaction_type in {"Return", "Refund"}
            and (transaction.id in return_ids or transaction.original_transaction_id in sale_ids)
        ]
        if not fresh_returns:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs a fresh POS return linked to the sale investigated "
                    "for this case"
                ),
            )
        current_returns_by_id = {
            transaction.id: transaction
            for transaction in [
                *affected_returns,
                *(transaction for transaction, _source in fresh_returns),
            ]
        }
        if await return_over_sold_ids(db, list(current_returns_by_id.values())):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation cannot complete while investigated or newly received return "
                    "quantities exceed the linked sale; correct the return or use the audited "
                    "Finance waiver"
                ),
            )


async def require_reconciled_control_manifests(
    db, case, exception_types: set[str], selected_manifests
) -> None:
    """Recalculate fresh POS/OMS controls with the same count, amount, and duplicate rules."""
    if not case.currency:
        raise HTTPException(
            status_code=422,
            detail="Source-control validation requires the case currency",
        )
    control_sources = {"POSControl", "OMSControl"}
    required_sources = set(
        (
            await db.execute(
                select(DBException.source_system).where(
                    DBException.case_id == case.id,
                    DBException.exception_type.in_(exception_types),
                    DBException.source_system.in_(control_sources),
                )
            )
        ).scalars()
    )
    selected_by_source = {}
    for source, manifest in selected_manifests:
        if source.source_system in control_sources:
            selected_by_source.setdefault(source.source_system, []).append((source, manifest))
    if not required_sources:
        required_sources = set(selected_by_source)
    if not required_sources or not required_sources <= set(selected_by_source):
        raise HTTPException(
            status_code=422,
            detail="Validation needs a newly received control manifest for every affected source",
        )

    duplicate_transaction_ids = set(
        (
            await db.execute(
                select(ExceptionTransaction.transaction_id)
                .join(DBException, DBException.id == ExceptionTransaction.exception_id)
                .join(
                    CanonicalTransaction,
                    CanonicalTransaction.id == ExceptionTransaction.transaction_id,
                )
                .where(
                    DBException.exception_type == "DUPLICATE_SALES",
                    CanonicalTransaction.store_id == case.store_id,
                    CanonicalTransaction.business_date == case.business_date,
                    CanonicalTransaction.currency == case.currency,
                )
            )
        ).scalars()
    )
    policy = (
        await db.execute(
            select(ReconciliationPolicy)
            .where(ReconciliationPolicy.active.is_(True))
            .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    from apps.ingest.controls import reconcile_control_manifest_batch

    findings = []
    for source_system in sorted(required_sources):
        transaction_source = "POS" if source_system == "POSControl" else "OMS"
        manifests = [
            (
                source,
                case.store_id,
                case.business_date,
                manifest["currency"],
                manifest["declared_count"],
                manifest["declared_total"],
            )
            for source, manifest in selected_by_source[source_system]
        ]
        await reconcile_control_manifest_batch(
            db,
            manifests,
            lambda *finding: findings.append(finding),
            policy,
            transaction_source=transaction_source,
            duplicate_transaction_ids=duplicate_transaction_ids,
        )
    unresolved = [
        finding
        for finding in findings
        if finding[0] in {"INCOMPLETE_FEED", "BALANCING_VARIANCE", "MISSING_TRAN_BIG_GAP"}
        and finding[1] == case.store_id
        and finding[2] == case.business_date
        and finding[4] == case.currency
    ]
    if unresolved:
        raise HTTPException(
            status_code=422,
            detail="The current source-control manifest still shows an incomplete feed or balancing variance",
        )


def source_control_manifest_data(source: SourceRecord) -> dict | None:
    """Return a validated POS/OMS control manifest payload suitable for case evidence."""
    if source.source_system not in {"POSControl", "OMSControl"} or source.status not in {
        "Archived",
        "Processed",
    }:
        return None
    try:
        payload = json.loads(source.payload)
        store_id = payload["store_id"]
        business_date = payload["business_date"]
        currency = payload.get("currency", "USD")
        declared_count = payload["declared_count"]
        declared_total = Decimal(str(payload["declared_total"]))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    if (
        not isinstance(store_id, str)
        or not isinstance(business_date, str)
        or not isinstance(currency, str)
        or len(currency) != 3
        or not isinstance(declared_count, int)
        or isinstance(declared_count, bool)
        or declared_count < 0
        or declared_total.is_nan()
        or declared_total.is_infinite()
    ):
        return None
    return {
        "store_id": store_id,
        "business_date": business_date,
        "currency": currency,
        "declared_count": declared_count,
        "declared_total": declared_total,
    }


def shopify_day_total_data(source: SourceRecord) -> dict | None:
    """Return a valid, fresh-eligible Shopify day-total control payload."""
    if source.source_system != "Shopify" or source.status not in {"Archived", "Processed"}:
        return None
    try:
        payload = json.loads(source.payload)
        if payload.get("record_type") != "DayTotal":
            return None
        from apps.ingest.shopify.day_controls import DayTotal

        total = DayTotal.from_payload(payload)
        store_id = payload["store_id"]
        business_date = payload["business_date"]
        currency = payload.get("currency", "USD")
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    if (
        not isinstance(store_id, str)
        or not isinstance(business_date, str)
        or not isinstance(currency, str)
        or len(currency) != 3
        or total.order_count < 0
        or total.order_total.is_nan()
        or total.order_total.is_infinite()
        or (total.refund_count is not None and total.refund_count < 0)
        or (
            total.refund_total is not None
            and (total.refund_total.is_nan() or total.refund_total.is_infinite())
        )
    ):
        return None
    return {
        "store_id": store_id,
        "business_date": business_date,
        "currency": currency,
        "order_count": total.order_count,
        "order_total": total.order_total,
        "refund_count": total.refund_count,
        "refund_total": total.refund_total,
    }


async def require_reconciled_shopify_day_total(db, case, obligation, selected_rows) -> None:
    """Require the latest fresh Shopify control to agree with current stored orders/refunds."""
    from apps.ingest.shopify.day_controls import DayTotal, StoredDay, compare, stored_days

    scoped = (
        (
            await db.execute(
                select(SourceRecord)
                .where(
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.status.in_(("Archived", "Processed")),
                    SourceRecord.received_at >= obligation.created_at,
                )
                .order_by(SourceRecord.received_at.desc(), SourceRecord.id.desc())
            )
        )
        .scalars()
        .all()
    )
    eligible = [
        (source, data)
        for source in scoped
        if (data := shopify_day_total_data(source)) is not None
        and data["store_id"] == case.store_id
        and data["business_date"] == case.business_date
        and data["currency"] == case.currency
    ]
    if not eligible or len(selected_rows) != 1:
        raise HTTPException(
            status_code=422,
            detail="Validation needs exactly one fresh Shopify day-total control for this store day and currency",
        )
    latest_source, payload = eligible[0]
    selected_source, selected_payload = selected_rows[0]
    if selected_source.id != latest_source.id or selected_payload != payload:
        raise HTTPException(
            status_code=422,
            detail="Validation must use the newest fresh Shopify day-total control",
        )
    policy = (
        await db.execute(
            select(ReconciliationPolicy)
            .where(ReconciliationPolicy.active.is_(True))
            .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    tolerance = (
        policy.amount_tolerance
        if policy and case.currency == policy.amount_tolerance_currency
        else Decimal("0")
    )
    scope = (case.store_id, case.currency, case.business_date)
    stored = (await stored_days(db, [scope])).get(scope, StoredDay())
    declared = DayTotal(
        order_count=payload["order_count"],
        order_total=payload["order_total"],
        refund_count=payload["refund_count"],
        refund_total=payload["refund_total"],
    )
    if compare(declared, stored, tolerance) is not None:
        raise HTTPException(
            status_code=422,
            detail="Shopify day totals still differ from current stored orders or refunds; case remains unresolved",
        )


async def _exception_linked_transactions(
    db, case, obligation, exception_types, source_system, transaction_types
):
    """Return only source transactions explicitly linked to this case's relevant exception."""
    if not exception_types:
        return []
    return (
        await db.execute(
            select(CanonicalTransaction, SourceRecord)
            .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .join(
                ExceptionTransaction, ExceptionTransaction.transaction_id == CanonicalTransaction.id
            )
            .join(DBException, DBException.id == ExceptionTransaction.exception_id)
            .where(
                DBException.case_id == case.id,
                DBException.exception_type.in_(exception_types),
                CanonicalTransaction.store_id == case.store_id,
                CanonicalTransaction.business_date == case.business_date,
                CanonicalTransaction.transaction_type.in_(transaction_types),
                SourceRecord.source_system == source_system,
                SourceRecord.received_at < obligation.created_at,
            )
        )
    ).all()


async def require_return_reference_recheck(db, case, obligation, fresh_rows):
    """Verify corrected returns against the exact active approved missing-reference rule."""
    from integrations.ontology.audit_controls import AuditRulesUnavailable
    from integrations.ontology.ontology_integration import integration

    original_returns = await _exception_linked_transactions(
        db, case, obligation, {"RETURN_REF_REQ"}, "POS", {"Return"}
    )
    corrected_returns = [
        transaction
        for transaction, source in fresh_rows
        if source.source_system == "POS" and transaction.transaction_type == "Return"
    ]

    def same_return_identity(original, corrected):
        return bool(
            original.register_id
            and original.transaction_number
            and original.register_id == corrected.register_id
            and original.transaction_number == corrected.transaction_number
            and corrected.original_reference
            and corrected.original_reference.strip()
        )

    if not _matches_every_linked_transaction(
        [transaction for transaction, _source in original_returns],
        corrected_returns,
        same_return_identity,
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Validation needs one fresh POS return for every investigated return, "
                "matched by register and transaction number, with an exact original-sale reference"
            ),
        )
    try:
        approved_rules = integration.audit_controls().transaction_rules
    except AuditRulesUnavailable as exc:
        raise HTTPException(
            status_code=422,
            detail="The approved Return-reference rule is unavailable; this case cannot be revalidated",
        ) from exc
    reference_rules = [
        rule
        for rule in approved_rules
        if rule.error_code == "RETURN_REF_REQ"
        and rule.record_type == "Return"
        and rule.match_mode == "Match"
        and any(
            condition.get("field") == "original_reference"
            and condition.get("operator") == "is_empty"
            for condition in rule.conditions
        )
    ]
    if not reference_rules:
        raise HTTPException(
            status_code=422,
            detail="The approved Return-reference rule is no longer active for this business control",
        )
    from apps.ingest.audit_rules import run_configured_transaction_rules

    current_findings = []
    await run_configured_transaction_rules(
        db,
        corrected_returns,
        lambda code, *_args, **_kwargs: current_findings.append(code),
    )
    if "RETURN_REF_REQ" in current_findings:
        raise HTTPException(
            status_code=422,
            detail="The approved Return-reference rule still finds a missing original-sale reference",
        )


async def require_return_link_recheck(db, case, obligation, fresh_rows):
    """Require fresh evidence that each investigated Return links to an exact Sale."""
    original_returns = await _exception_linked_transactions(
        db, case, obligation, {"RETURN_LINK_UNRESOLVED"}, "POS", {"Return"}
    )
    # OMS-originated returns are also eligible for this finding.
    original_returns += await _exception_linked_transactions(
        db, case, obligation, {"RETURN_LINK_UNRESOLVED"}, "OMS", {"Return"}
    )
    fresh_returns = [
        (transaction, source)
        for transaction, source in fresh_rows
        if source.source_system in {"POS", "OMS"} and transaction.transaction_type == "Return"
    ]
    fresh_sales = [
        (transaction, source)
        for transaction, source in fresh_rows
        if source.source_system in {"POS", "OMS"} and transaction.transaction_type == "Sale"
    ]
    expected = [transaction for transaction, _source in original_returns]
    if not expected:
        raise HTTPException(
            status_code=422,
            detail="Validation could not find the investigated return to recheck",
        )

    def same_return_identity(original, corrected):
        return bool(
            original.register_id
            and original.transaction_number
            and original.register_id == corrected.register_id
            and original.transaction_number == corrected.transaction_number
            and original.source_lineage == corrected.source_lineage
            and (corrected.original_reference or "").strip()
            and corrected.original_transaction_id
        )

    return_proofs = []
    used_returns = set()
    for original, original_source in original_returns:
        corrected = [
            (transaction, source)
            for transaction, source in fresh_returns
            if same_return_identity(original, transaction)
            and source.source_system == original_source.source_system
        ]
        if len(corrected) > 1:
            raise HTTPException(
                status_code=422,
                detail="Validation needs one unique fresh return for every investigated return",
            )
        if corrected:
            corrected_return, return_source = corrected[0]
            if corrected_return.id in used_returns:
                raise HTTPException(
                    status_code=422,
                    detail="A fresh return cannot verify more than one investigated return",
                )
            used_returns.add(corrected_return.id)
            return_proofs.append((corrected_return, return_source, False))
        else:
            # Ingestion links a previously pending Return when its referenced Sale arrives.
            # In that path the old Return is the subject, and the newly received Sale is proof.
            return_proofs.append((original, original_source, True))
    if len(used_returns) != len(fresh_returns):
        raise HTTPException(
            status_code=422,
            detail="Validation needs one fresh return or newly linked Sale for every investigated return",
        )

    for return_transaction, return_source, require_fresh_sale in return_proofs:
        if (
            not return_transaction.original_reference
            or not return_transaction.original_transaction_id
        ):
            raise HTTPException(
                status_code=422,
                detail="The supplied return reference is not linked to a sale",
            )
        sale = await db.get(CanonicalTransaction, return_transaction.original_transaction_id)
        sale_source = (
            await db.get(SourceRecord, sale.source_record_id)
            if sale and sale.source_record_id
            else None
        )
        reference = (return_transaction.original_reference or "").strip()
        if (
            not sale
            or sale.transaction_type != "Sale"
            or not sale_source
            or sale_source.source_system != return_source.source_system
            or reference not in {sale_source.source_record_id, sale.payment_reference}
        ):
            raise HTTPException(
                status_code=422,
                detail="The linked sale does not match the exact return reference and source system",
            )
        if require_fresh_sale and not any(
            fresh_sale.id == sale.id
            and fresh_source.source_system == return_source.source_system
            and reference in {fresh_source.source_record_id, fresh_sale.payment_reference}
            for fresh_sale, fresh_source in fresh_sales
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Validation needs the exact linked Sale to arrive as fresh POS or OMS evidence"
                ),
            )
        if sale.store_id != return_transaction.store_id:
            exact_cross_store_matches = await db.scalar(
                select(func.count(func.distinct(CanonicalTransaction.id)))
                .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                .where(
                    CanonicalTransaction.transaction_type == "Sale",
                    CanonicalTransaction.store_id != return_transaction.store_id,
                    SourceRecord.source_system == return_source.source_system,
                    or_(
                        SourceRecord.source_record_id == reference,
                        CanonicalTransaction.payment_reference == reference,
                    ),
                )
            )
            if exact_cross_store_matches != 1:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "The exact cross-Store reference matches multiple exact cross-Store sales; "
                        "the return link remains unresolved"
                    ),
                )
            policy = (
                await db.execute(
                    select(ReconciliationPolicy.allow_cross_store_returns)
                    .where(ReconciliationPolicy.active.is_(True))
                    .order_by(
                        ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc()
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if not policy:
                raise HTTPException(
                    status_code=422,
                    detail="Cross-Store return linkage is not allowed by the current approved policy",
                )


def _matches_every_linked_transaction(expected, observed, matches) -> bool:
    """Require one unique, non-reused counterpart for every transaction linked to the case."""
    if not expected or len(expected) != len(observed):
        return False
    used_observations = set()
    for source_transaction in expected:
        candidates = [
            observation for observation in observed if matches(source_transaction, observation)
        ]
        if len(candidates) != 1 or candidates[0].id in used_observations:
            return False
        used_observations.add(candidates[0].id)
    return len(used_observations) == len(observed)


@router.post("/api/validations/{validation_id}/waive")
async def waive_validation(
    validation_id: str,
    db: AsyncSession = Depends(get_db),
    req: ValidationWaiveRequest = Body(...),
    user: dict = Depends(require_role("finance")),
):
    """Auditor override: close a validation with a mandatory, audited comment."""
    ob = (
        await db.execute(
            select(ValidationObligation)
            .where(ValidationObligation.id == validation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ob is None:
        raise HTTPException(status_code=404, detail="Validation not found")
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == ob.case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    scope.require_store(user, case.store_id)
    wf = await db.get(Workflow, ob.workflow_id)
    if wf is None or wf.case_id != case.id:
        raise HTTPException(status_code=404, detail="Validation not found")
    if ob.status == "Complete":
        raise HTTPException(status_code=409, detail="Already verified")
    if case.status != "Pending Validation" or wf.state not in {"Reported", "Executed"}:
        raise HTTPException(
            status_code=409, detail="Case or workflow is no longer awaiting validation"
        )
    nimbus.waive_validation(
        db, case, wf, ob, req.rationale, actor=user.get("user") or "ontology.user"
    )
    await db.commit()
    return {
        "status": ob.status,
        "verification_result": ob.verification_result,
        "case_status": case.status,
    }


@router.get("/api/validations/{validation_id}/candidates")
async def validation_candidates(
    validation_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    cursor_received_at: datetime | None = None,
    cursor_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
):
    """List bounded, post-execution records a reviewer may cite for validation."""
    if (cursor_received_at is None) != (cursor_id is None):
        raise HTTPException(
            status_code=422, detail="cursor_received_at and cursor_id must be provided together"
        )
    if cursor_received_at is not None and cursor_received_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="cursor_received_at must include a timezone")
    context = (
        await db.execute(
            select(ValidationObligation, Case)
            .join(Case, Case.id == ValidationObligation.case_id)
            .where(ValidationObligation.id == validation_id)
        )
    ).first()
    if context is None:
        raise HTTPException(status_code=404, detail="Validation not found")
    obligation, case = context
    scope.require_store(user, case.store_id)
    exception_types = set(
        (
            await db.execute(
                select(DBException.exception_type).where(DBException.case_id == case.id)
            )
        ).scalars()
    )
    control_exception_types = exception_types & {
        "BALANCING_VARIANCE",
        "INCOMPLETE_FEED",
        "MISSING_TRAN_BIG_GAP",
    }
    unmatched_order_references: set[str] = set()
    if "SHOPIFY_UNMATCHED_REFUND" in exception_types:
        linked_refunds = await _exception_linked_transactions(
            db,
            case,
            obligation,
            {"SHOPIFY_UNMATCHED_REFUND"},
            "Shopify",
            {"Refund"},
        )
        unmatched_order_references = {
            transaction.payment_reference
            for transaction, _source in linked_refunds
            if transaction.payment_reference
        }

    query = (
        select(CanonicalTransaction, SourceRecord)
        .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
        .where(
            CanonicalTransaction.store_id == case.store_id,
            validation_source_date_scope(case, exception_types),
            SourceRecord.received_at >= obligation.created_at,
        )
    )
    if unmatched_order_references:
        query = query.where(
            or_(
                ~and_(
                    SourceRecord.source_system == "Shopify",
                    CanonicalTransaction.transaction_type == "Order",
                ),
                and_(
                    SourceRecord.source_system == "Shopify",
                    CanonicalTransaction.transaction_type == "Order",
                    CanonicalTransaction.payment_reference.in_(unmatched_order_references),
                ),
            )
        )
    if cursor_received_at is not None and cursor_id is not None:
        query = query.where(
            or_(
                SourceRecord.received_at > cursor_received_at,
                and_(SourceRecord.received_at == cursor_received_at, SourceRecord.id > cursor_id),
            )
        )
    rows = (
        await db.execute(query.order_by(SourceRecord.received_at, SourceRecord.id).limit(limit + 1))
    ).all()
    candidates = [
        {
            "source_record_id": source.id,
            "transaction_id": transaction.id,
            "source_system": source.source_system,
            "transaction_type": transaction.transaction_type,
            "register_id": transaction.register_id,
            "transaction_number": transaction.transaction_number,
            "amount": transaction.signed_amount,
            "currency": transaction.currency,
            "received_at": source.received_at,
            "payment_reference": transaction.payment_reference,
            "settlement_reference": transaction.settlement_reference,
        }
        for transaction, source in rows
    ]
    if "SHOPIFY_UNMATCHED_REFUND" in exception_types:
        if unmatched_order_references:
            order_query = (
                select(CanonicalTransaction, SourceRecord)
                .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                .where(
                    CanonicalTransaction.store_id == case.store_id,
                    CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                    CanonicalTransaction.transaction_type == "Order",
                    CanonicalTransaction.currency == case.currency,
                    CanonicalTransaction.payment_reference.in_(unmatched_order_references),
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.received_at >= obligation.created_at,
                )
            )
            if cursor_received_at is not None and cursor_id is not None:
                order_query = order_query.where(
                    or_(
                        SourceRecord.received_at > cursor_received_at,
                        and_(
                            SourceRecord.received_at == cursor_received_at,
                            SourceRecord.id > cursor_id,
                        ),
                    )
                )
            order_rows = (
                await db.execute(
                    order_query.order_by(SourceRecord.received_at, SourceRecord.id).limit(limit + 1)
                )
            ).all()
            existing_candidate_ids = {item["source_record_id"] for item in candidates}
            for transaction, source in order_rows:
                if source.id in existing_candidate_ids:
                    continue
                candidates.append(
                    {
                        "source_record_id": source.id,
                        "transaction_id": transaction.id,
                        "source_system": source.source_system,
                        "transaction_type": transaction.transaction_type,
                        "register_id": transaction.register_id,
                        "transaction_number": transaction.transaction_number,
                        "amount": transaction.signed_amount,
                        "currency": transaction.currency,
                        "received_at": source.received_at,
                        "payment_reference": transaction.payment_reference,
                        "settlement_reference": transaction.settlement_reference,
                    }
                )
                existing_candidate_ids.add(source.id)
    if control_exception_types:
        control_sources = set(
            (
                await db.execute(
                    select(DBException.source_system).where(
                        DBException.case_id == case.id,
                        DBException.exception_type.in_(control_exception_types),
                        DBException.source_system.in_(("POSControl", "OMSControl")),
                    )
                )
            ).scalars()
        )
        if not control_sources:
            control_sources = {"POSControl", "OMSControl"}
        manifests_query = select(SourceRecord).where(
            SourceRecord.source_system.in_(control_sources),
            SourceRecord.status.in_(("Archived", "Processed")),
            SourceRecord.received_at >= obligation.created_at,
        )
        if cursor_received_at is not None and cursor_id is not None:
            manifests_query = manifests_query.where(
                or_(
                    SourceRecord.received_at > cursor_received_at,
                    and_(
                        SourceRecord.received_at == cursor_received_at,
                        SourceRecord.id > cursor_id,
                    ),
                )
            )
        manifest_sources = (
            (
                await db.execute(
                    manifests_query.order_by(SourceRecord.received_at, SourceRecord.id).limit(
                        limit + 1
                    )
                )
            )
            .scalars()
            .all()
        )
        for source in manifest_sources:
            data = source_control_manifest_data(source)
            if (
                data is None
                or data["store_id"] != case.store_id
                or data["business_date"] != case.business_date
                or data["currency"] != case.currency
            ):
                continue
            candidates.append(
                {
                    "source_record_id": source.id,
                    "transaction_id": None,
                    "source_system": source.source_system,
                    "transaction_type": "Control Manifest",
                    "register_id": None,
                    "transaction_number": None,
                    "amount": str(data["declared_total"]),
                    "currency": data["currency"],
                    "received_at": source.received_at,
                    "payment_reference": None,
                    "settlement_reference": None,
                    "manifest_declared_count": data["declared_count"],
                }
            )
    if exception_types & {
        "CONNECTOR_TIMEOUT",
        "SHOPIFY_EOD_TOTAL_MISMATCH",
        "SHOPIFY_INCOMPLETE_FEED",
    }:
        shopify_sources = (
            (
                await db.execute(
                    select(SourceRecord)
                    .where(
                        SourceRecord.source_system == "Shopify",
                        SourceRecord.status.in_(("Archived", "Processed")),
                        SourceRecord.received_at >= obligation.created_at,
                    )
                    .order_by(SourceRecord.received_at.desc(), SourceRecord.id.desc())
                )
            )
            .scalars()
            .all()
        )
        latest = next(
            (
                (source, data)
                for source in shopify_sources
                if (data := shopify_day_total_data(source)) is not None
                and data["store_id"] == case.store_id
                and data["business_date"] == case.business_date
                and data["currency"] == case.currency
            ),
            None,
        )
        if latest is not None:
            source, data = latest
            after_cursor = cursor_received_at is None or (
                _candidate_received_key(source.received_at),
                source.id,
            ) > (_candidate_received_key(cursor_received_at), cursor_id)
        else:
            after_cursor = False
        if latest is not None and after_cursor:
            candidates.append(
                {
                    "source_record_id": source.id,
                    "transaction_id": None,
                    "source_system": "Shopify",
                    "transaction_type": "Day Total",
                    "register_id": None,
                    "transaction_number": None,
                    "amount": str(data["order_total"]),
                    "currency": data["currency"],
                    "received_at": source.received_at,
                    "payment_reference": None,
                    "settlement_reference": None,
                    "shopify_order_count": data["order_count"],
                    "shopify_refund_count": data["refund_count"],
                    "shopify_refund_total": (
                        str(data["refund_total"]) if data["refund_total"] is not None else None
                    ),
                }
            )
    candidates.sort(
        key=lambda item: (_candidate_received_key(item["received_at"]), item["source_record_id"])
    )
    has_more = len(candidates) > limit or len(rows) > limit
    candidates = candidates[:limit]
    next_cursor = None
    if has_more and candidates:
        timestamp = candidates[-1]["received_at"]
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        next_cursor = {
            "received_at": timestamp,
            "source_record_id": candidates[-1]["source_record_id"],
        }
    return {"items": candidates, "has_more": has_more, "next_cursor": next_cursor}


def validation_source_date_scope(case, exception_types: set[str]):
    """Use settlement date for bank cases while retaining ordinary business-day evidence."""
    business_day = CanonicalTransaction.business_date == case.business_date
    if not exception_types & {"BANK_VARIANCE", "MISSING_DEPOSIT"}:
        return business_day
    settlement_day = and_(
        CanonicalTransaction.source_lineage.in_((LINEAGE["Processor"], LINEAGE["Bank"])),
        CanonicalTransaction.settlement_date == case.business_date,
    )
    return or_(business_day, settlement_day)


def _candidate_received_key(value: datetime):
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


@router.get("/api/policy-evaluations")
async def list_policy_evaluations(
    case_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance", "it")),
):
    query = select(PolicyEvaluation).join(Case, Case.id == PolicyEvaluation.case_id)
    if case_id:
        query = query.where(PolicyEvaluation.case_id == case_id)
    query = (
        scope.restrict(query, user, Case.store_id)
        .order_by(PolicyEvaluation.created_at.desc())
        .limit(100)
    )
    rows = (await db.execute(query)).scalars().all()
    return [
        {
            "id": p.id,
            "case_id": p.case_id,
            "rule_version": p.rule_version,
            "outcome": p.outcome,
            "reasons": p.reasons,
            "created_at": p.created_at,
        }
        for p in rows
    ]
