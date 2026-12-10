"""Auditor access to financial Shopify order revisions held in source quarantine."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology import nimbus
from model_base import utcnow
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.identifiers import generate_case_number
from apps.cases.models import (
    Case,
    EvidenceSnapshot,
    ExceptionTransaction,
    ValidationObligation,
    Workflow,
)
from apps.cases.models import Exception as DBException
from apps.cases.service import locked_scoped_case
from apps.corrections.effects import effective_amounts
from apps.corrections.models import TransactionAdjustment
from apps.ingest.common import LINEAGE
from apps.ingest.models import SourceRecord
from apps.ingest.reconciliation import lock_reconciliation
from apps.security.authentication import require_role
from apps.store_days.freshness import lock_store_day, lock_store_day_identities
from apps.store_days.models import AuditTotal, StoreDay
from apps.transactions.models import CanonicalTransaction

router = APIRouter()
REVISION_EXCEPTION = "SHOPIFY_ORDER_REVISION_REVIEW"
CONFLICT_REASON = "Conflicting resubmission: same record id, different payload"
REVISION_SETTLEMENT_ERRORS = {
    "AMOUNT_MISMATCH",
    "BANK_VARIANCE",
    "MISSING_DEPOSIT",
    "MISSING_REFUND",
    "SHOPIFY_EOD_TOTAL_MISMATCH",
    "SHOPIFY_OVERAGE_REFUND",
    "SHOPIFY_PARTIAL_REFUND",
    "SHOPIFY_REFUND_MANUAL_REVIEW",
    "SHOPIFY_UNMATCHED_REFUND",
    "TIMING_DIFFERENCE",
    "UNMATCHED_SALE",
}
OPEN_EXCEPTION_STATUSES = ("Open", "In Review", "Pending Validation")


class ShopifyRevisionReview(BaseModel):
    rationale: str = Field(min_length=10, max_length=2000)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def create_revision_cases(db: AsyncSession, delivery_id: str) -> int:
    """Open a case for each changed Shopify order whose canonical transaction already exists."""
    records = (
        await db.execute(
            select(SourceRecord).where(
                SourceRecord.source_system == "Shopify",
                SourceRecord.delivery_id == delivery_id,
                SourceRecord.status == "Quarantined",
                SourceRecord.quarantine_reason == CONFLICT_REASON,
            )
        )
    ).scalars().all()
    revisions = []
    for revision in records:
        original = (
            await db.execute(
                select(CanonicalTransaction, SourceRecord)
                .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                .where(
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.source_record_id == revision.source_record_id,
                    CanonicalTransaction.transaction_type == "Order",
                )
                .order_by(SourceRecord.received_at, SourceRecord.id)
                .limit(1)
            )
        ).first()
        if original is None:
            continue
        transaction, _source = original
        try:
            payload = json.loads(revision.payload)
        except (TypeError, ValueError):
            continue
        revisions.append((revision, transaction, _amount(payload.get("amount"))))

    # Finding or creating a case is check-then-insert, so hold each Store Day's lock first.
    await lock_store_day_identities(
        db, {(transaction.store_id, transaction.business_date) for _, transaction, _ in revisions}
    )
    created = 0
    for revision, transaction, new_amount in revisions:
        difference = abs(new_amount - abs(transaction.signed_amount))

        existing = (
            await db.execute(
                select(Case)
                .join(DBException, DBException.case_id == Case.id)
                .join(ExceptionTransaction, ExceptionTransaction.exception_id == DBException.id)
                .where(
                    DBException.exception_type == REVISION_EXCEPTION,
                    DBException.status.not_in(("Resolved", "Superseded", "Closed")),
                    ExceptionTransaction.transaction_id == transaction.id,
                    Case.status == "Open",
                )
                .order_by(Case.created_at, Case.id)
                .limit(1)
            )
        ).scalars().first()
        case = existing
        if case is None:
            case = Case(
                id=str(uuid.uuid4()),
                case_number=generate_case_number(transaction.business_date),
                status="Open",
                case_type="Shopify Order Financial Revision Requires Review",
                business_date=transaction.business_date,
                store_id=transaction.store_id,
                currency=transaction.currency,
                total_exception_amount=Decimal("0"),
                total_exposure=Decimal("0"),
                investigation_status="Pending",
                evidence_completeness=0,
                priority="High" if difference > 1000 else "Normal",
                sla_due_at=utcnow() + timedelta(hours=24),
            )
            db.add(case)
            await db.flush()
            created += 1

        exception = DBException(
            id=str(uuid.uuid4()),
            case_id=case.id,
            exception_type=REVISION_EXCEPTION,
            exception_family="Transaction Audit",
            source_system="Shopify",
            detection_origin="Connector",
            detection_rule_id="SHOPIFY_ORDER_REVISION",
            detection_rule_name="Shopify order financial revision",
            exception_amount=difference,
            estimated_exposure=Decimal("0"),
            severity="High" if difference > 1000 else "Medium",
            confidence="High",
            close_impact="Yes",
            status="Open",
        )
        db.add(exception)
        await db.flush()
        db.add(ExceptionTransaction(exception_id=exception.id, transaction_id=transaction.id))
        case.total_exception_amount = Decimal(case.total_exception_amount or 0) + difference
        case.priority = "High" if case.total_exception_amount > 1000 else "Normal"
        nimbus.audit(
            db,
            "SHOPIFY_ORDER_REVISION_DETECTED",
            case.id,
            "ShopifyOrderRevision",
            revision.id,
            "A changed Shopify order snapshot was quarantined for auditor review",
            actor="shopify-connector",
            after={
                "transaction_id": transaction.id,
                "source_record_id": revision.id,
                "source_record_id_external": revision.source_record_id,
                "payload_hash": revision.payload_hash,
                "amount_difference": str(difference),
            },
        )
    return created


def _amount(value) -> Decimal:
    try:
        amount = abs(Decimal(str(value)))
        return amount if amount.is_finite() else Decimal("0")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _payload(value: str) -> dict:
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def financial_revision_snapshot(payload: dict) -> dict:
    """Allowlist the financial details shown in review; omit customer and payment credentials."""
    return {
        "amount": payload.get("amount"),
        "currency": payload.get("currency"),
        "financial_status": payload.get("financial_status"),
        "cancelled_at": payload.get("cancelled_at"),
        "cancel_reason": payload.get("cancel_reason"),
        "lines": _safe_rows(payload.get("lines"), {"item_code", "sku", "title", "quantity", "price", "amount", "tax_amount", "discount_amount"}),
        "discounts": _safe_rows(payload.get("discounts"), {"code", "description", "amount", "type"}),
        "taxes": _safe_rows(payload.get("taxes"), {"title", "rate", "amount", "tax_amount"}),
        "tenders": _safe_rows(payload.get("tenders"), {"tender_type", "type", "amount", "currency"}),
    }


def _safe_rows(value, allowed: set[str]) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [
        {
            key: row[key]
            for key in sorted(allowed)
            if key in row
            and isinstance(row[key], (str, int, float, bool))
            and not (isinstance(row[key], str) and len(row[key]) > 500)
        }
        for row in value[:200]
        if isinstance(row, dict)
    ]


@router.get("/api/cases/{case_id}/shopify-revisions")
async def shopify_revision_evidence(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance")),
):
    """Return the original and changed financial snapshots linked to a revision case."""
    case = await locked_scoped_case(db, case_id, user)
    revisions, truncated = await revision_records_for_case(db, case)
    return {
        "case_id": case.id,
        "revisions": [
            {
                "transaction_id": transaction.id,
                "store_id": transaction.store_id,
                "business_date": transaction.business_date,
                "currency": transaction.currency,
                "original": {
                    "source_record_id": original.id,
                    "payload_hash": original.payload_hash,
                    "received_at": original.received_at,
                    **financial_revision_snapshot(stored_source_payload(original)),
                    "amount": str(abs(transaction.signed_amount)),
                    "currency": transaction.currency,
                },
                "revision": {
                    "source_record_id": changed.id,
                    "payload_hash": changed.payload_hash,
                    "received_at": changed.received_at,
                    **financial_revision_snapshot(stored_source_payload(changed)),
                },
            }
            for transaction, original, changed in revisions
        ],
        "truncated": truncated,
    }


@router.post("/api/cases/{case_id}/review-shopify-revisions")
async def review_shopify_revisions(
    case_id: str,
    body: ShopifyRevisionReview,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance")),
):
    """Close revision findings only after linked corrections and fresh audit/reconciliation pass."""
    rationale = body.rationale.strip()
    if len(rationale) < 10:
        raise HTTPException(422, "A review rationale of at least 10 characters is required")
    await lock_reconciliation(db)
    case = await locked_scoped_case(db, case_id, user)
    if case.status not in {"Open", "In Review", "Pending Validation"}:
        raise HTTPException(409, "Only an active Shopify revision case can be reviewed")
    if case.amount_needs_review:
        raise HTTPException(409, "Complete Finance amount review before closing the revision case")

    exceptions = (
        await db.execute(
            select(DBException)
            .where(
                DBException.case_id == case_id,
                DBException.status.in_(("Open", "In Review", "Pending Validation")),
            )
            .with_for_update()
        )
    ).scalars().all()
    if not exceptions or any(row.exception_type != REVISION_EXCEPTION for row in exceptions):
        raise HTTPException(409, "The case must contain only active Shopify order revision findings")

    workflows = (
        await db.execute(
            select(ValidationObligation, Workflow)
            .join(Workflow, Workflow.id == ValidationObligation.workflow_id)
            .where(
                ValidationObligation.case_id == case_id,
                ValidationObligation.status != "Complete",
            )
            .with_for_update()
        )
    ).all()
    if any(
        obligation.status != "Pending" or workflow.state not in {"Reported", "Executed"}
        for obligation, workflow in workflows
    ):
        raise HTTPException(409, "Complete the approved action before reviewing its outcome")

    detection_events = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.case_id == case_id,
                AuditEvent.event_type == "SHOPIFY_ORDER_REVISION_DETECTED",
            )
            .order_by(AuditEvent.created_at, AuditEvent.id)
        )
    ).scalars().all()
    detections: dict[str, str] = {}
    for event in detection_events:
        state = event.after_state if isinstance(event.after_state, dict) else {}
        source_id = state.get("source_record_id")
        transaction_id = state.get("transaction_id")
        if isinstance(source_id, str) and isinstance(transaction_id, str):
            detections[source_id] = transaction_id
    if not detections:
        raise HTTPException(409, "Complete Shopify revision lineage is unavailable")

    source_rows = (
        await db.execute(select(SourceRecord).where(SourceRecord.id.in_(sorted(detections))))
    ).scalars().all()
    if len(source_rows) != len(detections):
        raise HTTPException(409, "One or more quarantined Shopify revisions are missing")
    source_by_id = {row.id: row for row in source_rows}
    transaction_ids = sorted(set(detections.values()))
    await lock_store_day(db, case.store_id, case.business_date)
    transactions = (
        await db.execute(
            select(CanonicalTransaction)
            .where(CanonicalTransaction.id.in_(transaction_ids))
            .order_by(CanonicalTransaction.id)
            .with_for_update()
        )
    ).scalars().all()
    if len(transactions) != len(transaction_ids):
        raise HTTPException(409, "One or more revised Shopify orders are missing")
    transaction_by_id = {row.id: row for row in transactions}

    correction_rows = (
        await db.execute(
            select(TransactionAdjustment).where(
                TransactionAdjustment.source_record_id.in_(sorted(detections)),
                TransactionAdjustment.status == "Approved",
            )
        )
    ).scalars().all()
    correction_by_source = {}
    for correction in correction_rows:
        prior = correction_by_source.get(correction.source_record_id)
        if prior is None or _as_utc(correction.reviewed_at) > _as_utc(prior.reviewed_at):
            correction_by_source[correction.source_record_id] = correction

    latest_approval = None
    correction_ids = []
    cancelled_revisions = []
    for source_id, transaction_id in detections.items():
        revision = source_by_id[source_id]
        transaction = transaction_by_id[transaction_id]
        original = await db.get(SourceRecord, transaction.source_record_id)
        if (
            revision.source_system != "Shopify"
            or revision.status != "Quarantined"
            or revision.quarantine_reason != CONFLICT_REASON
            or original is None
            or original.source_system != "Shopify"
            or original.source_record_id != revision.source_record_id
            or transaction.source_lineage != LINEAGE["Shopify"]
            or transaction.transaction_type != "Order"
            or transaction.store_id != case.store_id
            or transaction.business_date != case.business_date
        ):
            raise HTTPException(409, "Shopify revision lineage no longer matches the case")
        revision_payload = _payload(revision.payload)
        if revision_payload.get("cancelled_at"):
            cancelled_revisions.append((source_id, transaction, revision_payload))
        correction = correction_by_source.get(source_id)
        if (
            correction is None
            or correction.transaction_id != transaction_id
            or correction.reviewed_by == correction.proposed_by
            or correction.reviewed_at is None
            or _as_utc(correction.reviewed_at) <= _as_utc(revision.received_at)
        ):
            raise HTTPException(
                409,
                "Every quarantined revision needs a later, independently approved governed correction",
            )
        correction_ids.append(correction.id)
        if latest_approval is None or _as_utc(correction.reviewed_at) > latest_approval:
            latest_approval = _as_utc(correction.reviewed_at)
        if transaction.reconciliation_status != "Matched":
            raise HTTPException(
                409,
                "Run post-close reconciliation and resolve the revised order's processor match first",
            )
        if not transaction.payment_reference:
            raise HTTPException(409, "The revised order has no payment reference to validate")

    if latest_approval is None:
        raise HTTPException(409, "Approved correction timestamps are unavailable")
    day = (
        await db.execute(
            select(StoreDay)
            .where(StoreDay.store_id == case.store_id, StoreDay.business_date == case.business_date)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if day is None or day.status != "Closed":
        raise HTTPException(409, "The Store Day must remain operationally closed during review")
    if day.audit_version < 1 or day.totals_stale:
        raise HTTPException(409, "Re-total the closed Store Day after the approved correction")
    current_total = await db.scalar(
        select(AuditTotal.id)
        .where(
            AuditTotal.store_day_id == day.id,
            AuditTotal.audit_version == day.audit_version,
            AuditTotal.created_at >= latest_approval,
        )
        .limit(1)
    )
    if current_total is None:
        raise HTTPException(409, "Current Store Day totals must be generated after the correction")

    completed_runs = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.event_type == "RECONCILIATION_RUN_COMPLETED",
                AuditEvent.created_at >= latest_approval,
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        )
    ).scalars().all()
    source_run = next(
        (
            event
            for event in completed_runs
            if isinstance(event.after_state, dict)
            and event.after_state.get("business_date") == case.business_date
            and case.store_id in (event.after_state.get("store_ids") or [])
        ),
        None,
    )
    if source_run is None:
        raise HTTPException(409, "Run source reconciliation after the correction and re-total")
    run_errors = set((source_run.after_state.get("exceptions") or {}).keys()) & REVISION_SETTLEMENT_ERRORS
    if run_errors:
        raise HTTPException(
            409,
            "Post-close reconciliation still reports: " + ", ".join(sorted(run_errors)),
        )

    processor_rows = (
        await db.execute(
            select(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == LINEAGE["Processor"],
                CanonicalTransaction.transaction_type.in_(("Capture", "Refund")),
                CanonicalTransaction.reconciliation_status == "Matched",
                CanonicalTransaction.store_id == case.store_id,
                CanonicalTransaction.currency == case.currency,
                CanonicalTransaction.payment_reference.in_(
                    sorted({row.payment_reference for row in transactions if row.payment_reference})
                ),
            )
        )
    ).scalars().all()
    by_payment_reference: dict[str, list[CanonicalTransaction]] = {}
    for row in processor_rows:
        by_payment_reference.setdefault(row.payment_reference or "", []).append(row)
    if any(
        not any(
            processor.transaction_type == "Capture"
            for processor in by_payment_reference.get(row.payment_reference or "", [])
        )
        for row in transactions
    ):
        raise HTTPException(409, "Fresh matched Processor capture evidence is required for every revised order")

    verified_refunds = []
    verified_processor_refunds = []
    if cancelled_revisions:
        order_amounts = await effective_amounts(db, transactions)
        for _source_id, order, revision_payload in cancelled_revisions:
            if revision_payload.get("financial_status") != "refunded":
                raise HTTPException(
                    409,
                    "A canceled order must have Shopify financial status refunded before review",
                )
            refunds = (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                        CanonicalTransaction.transaction_type == "Refund",
                        CanonicalTransaction.store_id == case.store_id,
                        CanonicalTransaction.currency == case.currency,
                        CanonicalTransaction.payment_reference == order.payment_reference,
                    )
                )
            ).scalars().all()
            if not refunds or any(row.reconciliation_status != "Matched" for row in refunds):
                raise HTTPException(
                    409,
                    "Reconcile every Shopify refund for the canceled order before review",
                )
            for refund_date in sorted({row.business_date for row in refunds} - {case.business_date}):
                refund_run = next(
                    (
                        event
                        for event in completed_runs
                        if isinstance(event.after_state, dict)
                        and event.after_state.get("business_date") == refund_date
                        and case.store_id in (event.after_state.get("store_ids") or [])
                    ),
                    None,
                )
                if refund_run is None:
                    raise HTTPException(
                        409,
                        f"Run source reconciliation after the correction for refund business date {refund_date}",
                    )
                refund_run_errors = (
                    set((refund_run.after_state.get("exceptions") or {}).keys())
                    & REVISION_SETTLEMENT_ERRORS
                )
                if refund_run_errors:
                    raise HTTPException(
                        409,
                        f"Refund reconciliation for {refund_date} still reports: "
                        + ", ".join(sorted(refund_run_errors)),
                    )
            refund_amounts = await effective_amounts(db, refunds)
            refunded_total = sum((abs(refund_amounts[row.id]) for row in refunds), Decimal("0"))
            expected_refund = abs(order_amounts[order.id])
            if refunded_total != expected_refund:
                raise HTTPException(
                    409,
                    "The canceled order needs a fully reconciled Shopify refund equal to its current order amount",
                )
            processor_refunds = [
                row
                for row in by_payment_reference.get(order.payment_reference or "", [])
                if row.transaction_type == "Refund"
            ]
            all_processor_refunds = (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.source_lineage == LINEAGE["Processor"],
                        CanonicalTransaction.transaction_type == "Refund",
                        CanonicalTransaction.store_id == case.store_id,
                        CanonicalTransaction.currency == case.currency,
                        CanonicalTransaction.payment_reference == order.payment_reference,
                    )
                )
            ).scalars().all()
            if (
                not processor_refunds
                or len(processor_refunds) != len(all_processor_refunds)
                or not all_processor_refunds
            ):
                raise HTTPException(
                    409,
                    "Match every Processor refund for the canceled order before review",
                )
            processor_refund_amounts = await effective_amounts(db, all_processor_refunds)
            processor_refunded_total = sum(
                (abs(processor_refund_amounts[row.id]) for row in all_processor_refunds),
                Decimal("0"),
            )
            if processor_refunded_total != refunded_total:
                raise HTTPException(
                    409,
                    "Matched Processor refunds do not equal the confirmed Shopify refund amount",
                )
            verified_refunds.extend(row.id for row in refunds)
            verified_processor_refunds.extend(row.id for row in all_processor_refunds)

    settlement_dates = sorted({row.settlement_date for row in processor_rows})
    if not settlement_dates:
        raise HTTPException(409, "Matched Processor settlement dates are unavailable")
    bank_runs = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.event_type == "BANK_SETTLEMENT_RECONCILIATION_COMPLETED",
                AuditEvent.created_at >= latest_approval,
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        )
    ).scalars().all()
    selected_bank_runs = []
    bank_record_ids = []
    for settlement_date in settlement_dates:
        event = next(
            (
                item
                for item in bank_runs
                if isinstance(item.after_state, dict)
                and item.after_state.get("settlement_date") == settlement_date
                and case.store_id in (item.after_state.get("store_ids") or [])
            ),
            None,
        )
        if event is None:
            raise HTTPException(
                409,
                f"Run bank settlement reconciliation after the correction for {settlement_date}",
            )
        bank_errors = set((event.after_state.get("exceptions") or {}).keys()) & {
            "BANK_VARIANCE",
            "MISSING_DEPOSIT",
        }
        if bank_errors:
            raise HTTPException(
                409,
                f"Bank settlement reconciliation for {settlement_date} still reports: "
                + ", ".join(sorted(bank_errors)),
            )
        bank_records = (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.source_lineage == LINEAGE["Bank"],
                    CanonicalTransaction.store_id == case.store_id,
                    CanonicalTransaction.currency == case.currency,
                    CanonicalTransaction.settlement_date == settlement_date,
                    CanonicalTransaction.reconciliation_status == "Matched",
                )
            )
        ).scalars().all()
        if not bank_records:
            raise HTTPException(
                409,
                f"Matched Bank statement evidence is required for settlement date {settlement_date}",
            )
        bank_record_ids.extend(row.id for row in bank_records)
        selected_bank_runs.append(event.id)

    active_related = (
        await db.execute(
            select(DBException.exception_type)
            .join(ExceptionTransaction, ExceptionTransaction.exception_id == DBException.id)
            .where(
                ExceptionTransaction.transaction_id.in_(transaction_ids),
                DBException.status.in_(OPEN_EXCEPTION_STATUSES),
                DBException.exception_type != REVISION_EXCEPTION,
            )
        )
    ).scalars().all()
    if active_related:
        raise HTTPException(
            409,
            "Resolve the revised orders' remaining audit findings first: "
            + ", ".join(sorted(set(active_related))),
        )

    now = datetime.now(UTC)
    actor = user.get("user") or user.get("email") or "ontology.user"
    evidence = {
        "source_record_ids": sorted(detections),
        "transaction_ids": transaction_ids,
        "correction_ids": sorted(correction_ids),
        "audit_version": day.audit_version,
        "reconciliation_run_id": source_run.id,
        "bank_reconciliation_run_ids": selected_bank_runs,
        "shopify_refund_transaction_ids": sorted(verified_refunds),
        "processor_refund_transaction_ids": sorted(verified_processor_refunds),
        "bank_transaction_ids": sorted(set(bank_record_ids)),
        "rationale": rationale,
    }
    for exception in exceptions:
        exception.status = "Resolved"
        db.add(
            EvidenceSnapshot(
                id=str(uuid.uuid4()),
                case_id=case_id,
                exception_id=exception.id,
                evidence_type="Shopify revision re-audit and settlement review",
                evidence_status="Complete",
                source_system="Sales Audit and settlement reconciliation",
                evidence_data=evidence,
                retrieved_at=now,
                staleness_threshold=0,
            )
        )
    for obligation, workflow in workflows:
        obligation.status = "Complete"
        obligation.verification_result = "Verified"
        workflow.state = "Completed"
        workflow.current_step = "Closed"
    case.status = "Closed"
    case.investigation_status = "Resolved"
    nimbus.audit(
        db,
        "SHOPIFY_ORDER_REVISION_REVIEWED",
        case_id,
        "Case",
        case_id,
        "Finance verified approved Shopify revision corrections against current audit and settlement evidence",
        actor=actor,
        after=evidence,
    )
    await db.commit()
    return {"case_id": case_id, "status": case.status, "verified": True}


async def revision_records_for_case(db: AsyncSession, case: Case) -> tuple[list, bool]:
    """Return bounded canonical/revision source triples for this exact store-day case."""
    exceptions = (
        await db.execute(
            select(DBException).where(
                DBException.case_id == case.id,
                DBException.exception_type == REVISION_EXCEPTION,
            )
        )
    ).scalars().all()
    exception_ids = [row.id for row in exceptions]
    linked = (
        await db.execute(
            select(CanonicalTransaction, SourceRecord)
            .join(ExceptionTransaction, ExceptionTransaction.transaction_id == CanonicalTransaction.id)
            .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
            .where(ExceptionTransaction.exception_id.in_(exception_ids))
            .where(
                CanonicalTransaction.store_id == case.store_id,
                CanonicalTransaction.business_date == case.business_date,
                CanonicalTransaction.transaction_type == "Order",
                SourceRecord.source_system == "Shopify",
            )
            .order_by(CanonicalTransaction.id)
            .limit(101)
        )
    ).all() if exception_ids else []
    truncated = len(linked) > 100
    revisions = []
    seen = set()
    for transaction, original in linked[:100]:
        if transaction.id in seen:
            continue
        seen.add(transaction.id)
        changes = (
            await db.execute(
                select(SourceRecord).where(
                    SourceRecord.source_system == "Shopify",
                        SourceRecord.source_record_id == original.source_record_id,
                    SourceRecord.status == "Quarantined",
                    SourceRecord.quarantine_reason == CONFLICT_REASON,
                ).order_by(SourceRecord.received_at, SourceRecord.id)
                .limit(101)
            )
        ).scalars().all()
        truncated = truncated or len(changes) > 100
        revisions.extend((transaction, original, changed) for changed in changes[: 100-len(revisions)])
        if len(revisions) >= 100:
            truncated = True
            break
    return revisions, truncated


def stored_source_payload(source: SourceRecord) -> dict:
    try:
        payload = json.loads(source.payload)
        return payload if isinstance(payload, dict) else {}
    except (TypeError, ValueError):
        return {}
