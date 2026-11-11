"""Finance review of corrected transaction-detail audit findings."""

import uuid
from datetime import UTC, datetime

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology import nimbus
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import Case, EvidenceSnapshot, ValidationObligation, Workflow
from apps.cases.models import Exception as AuditException
from apps.controls.foundation.models import FoundationReference
from apps.controls.foundation.product_effectivity import (
    PRODUCT_REFERENCE_CATEGORIES,
    preferred_product_references,
    product_validity,
    reference_validity,
)
from apps.ingest.audit_rules import (
    chunks,
    recheck_correctable_detail,
    run_configured_transaction_rules,
    run_detail_rules,
)
from apps.ingest.reconciliation import create_reconciliation_cases, lock_reconciliation
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.freshness import lock_configuration, lock_store_day
from apps.store_days.models import AuditTotal, StoreDay
from apps.transactions.models import CanonicalTransaction, TransactionLine

router = APIRouter()
SUPPORTED = {
    "SKU_NOT_FOUND",
    "ITEM_DETAIL_MISSING",
    "TAX_MISMATCH",
    "NEGATIVE_SELLING_PRICE",
    "DISCOUNT_EXCEEDS_TRANSACTION",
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


class DetailReview(BaseModel):
    rationale: str = Field(min_length=10, max_length=2000)


async def require_current_product_totals(
    db: AsyncSession, case: Case, transaction_ids: list[str]
) -> dict:
    """Block Product-case closure while totals are missing, stale, or predate Product setup."""
    day = await db.scalar(
        select(StoreDay)
        .where(
            StoreDay.store_id == case.store_id,
            StoreDay.business_date == case.business_date,
        )
        .with_for_update()
    )
    if day is None or day.audit_version < 1 or day.totals_stale:
        raise HTTPException(
            409,
            "Re-total the affected Store Day after the Product or POS correction before closing this case",
        )
    totals_created_at = await db.scalar(
        select(func.max(AuditTotal.created_at)).where(
            AuditTotal.store_day_id == day.id,
            AuditTotal.audit_version == day.audit_version,
        )
    )
    if totals_created_at is None:
        raise HTTPException(
            409,
            "Current Store Day totals are unavailable; re-total the day before closing this case",
        )
    item_codes = set(
        (
            await db.execute(
                select(TransactionLine.item_code).where(
                    TransactionLine.transaction_id.in_(transaction_ids)
                )
            )
        )
        .scalars()
        .all()
    )
    if not item_codes:
        raise HTTPException(409, "Product codes are unavailable; keep the case open for review")
    product_reference_rows = (
        await db.execute(
            select(FoundationReference).where(
                FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                FoundationReference.code.in_(item_codes),
            )
        )
    ).scalars().all()
    references_by_code = preferred_product_references(product_reference_rows)
    if item_codes - references_by_code.keys():
        raise HTTPException(409, "An active Product record is required for every corrected item line")
    for code in item_codes:
        reference = references_by_code[code]
        valid_on_day, effective_date_support = product_validity(
            reference.attributes, case.business_date
        )
        if not valid_on_day:
            raise HTTPException(
                409,
                f"Product {code} is not recorded as valid on the transaction business date",
            )
        updated_at = reference.updated_at
        updated_time = (
            updated_at.replace(tzinfo=UTC)
            if updated_at.tzinfo is None
            else updated_at.astimezone(UTC)
        )
        if (
            effective_date_support != "recorded"
            and updated_time.date().isoformat() > case.business_date
        ):
            raise HTTPException(
                409,
                f"Product {code} was added after the transaction date; record approved effective dates before closing this case",
            )
    total_time = (
        totals_created_at.replace(tzinfo=UTC)
        if totals_created_at.tzinfo is None
        else totals_created_at.astimezone(UTC)
    )
    latest_product_update = max(
            (row.updated_at for row in references_by_code.values() if row.updated_at), default=None
    )
    product_time = None
    if latest_product_update is not None:
        product_time = (
            latest_product_update.replace(tzinfo=UTC)
            if latest_product_update.tzinfo is None
            else latest_product_update.astimezone(UTC)
        )
        if product_time > total_time:
            raise HTTPException(
                409,
                "Store Day totals predate the Product update; re-total before closing this case",
            )
    return {
        "store_day_id": day.id,
        "store_day_audit_version": day.audit_version,
        "totals_created_at": total_time.isoformat(),
        "product_codes_checked": sorted(item_codes),
        "latest_product_update_at": product_time.isoformat() if product_time else None,
    }


async def require_current_reference_totals(
    db: AsyncSession, case: Case, transactions: list[CanonicalTransaction], code: str
) -> dict:
    """Require dated identity references and Store Day totals refreshed after their setup."""
    category, field = {
        "REGISTER_NOT_FOUND": ("Register", "register_id"),
        "CASHIER_NOT_FOUND": ("Cashier", "cashier_id"),
        "STORE_NOT_FOUND": ("Store", "store_id"),
    }[code]
    codes = {str(getattr(transaction, field) or "").strip() for transaction in transactions}
    codes.discard("")
    if not codes:
        raise HTTPException(409, f"{category} IDs are not present on every linked transaction")
    references = (
        await db.execute(
            select(FoundationReference).where(
                FoundationReference.category == category,
                FoundationReference.code.in_(codes),
                FoundationReference.active.is_(True),
            )
        )
    ).scalars().all()
    by_code = {reference.code: reference for reference in references}
    if codes - by_code.keys():
        raise HTTPException(409, f"Active {category.lower()} references are required before closure")
    for reference in references:
        valid, evidence_state = reference_validity(reference.attributes, case.business_date)
        if not valid:
            raise HTTPException(
                409,
                f"{category} {reference.code} is not recorded as valid on the transaction date",
            )
        if evidence_state != "recorded":
            raise HTTPException(
                409,
                f"Record approved effective dates for {category.lower()} {reference.code} before closing",
            )

    day = await db.scalar(
        select(StoreDay)
        .where(StoreDay.store_id == case.store_id, StoreDay.business_date == case.business_date)
        .with_for_update()
    )
    if day is None or day.audit_version < 1 or day.totals_stale:
        raise HTTPException(
            409,
            "Re-total the affected Store Day after the reference update before closing this case",
        )
    totals_created_at = await db.scalar(
        select(func.max(AuditTotal.created_at)).where(
            AuditTotal.store_day_id == day.id,
            AuditTotal.audit_version == day.audit_version,
        )
    )
    if totals_created_at is None:
        raise HTTPException(409, "Current Store Day totals are unavailable; re-total before closing")
    latest_reference_update = max(
        (row.updated_at for row in references if row.updated_at), default=None
    )
    total_time = (
        totals_created_at.replace(tzinfo=UTC)
        if totals_created_at.tzinfo is None
        else totals_created_at.astimezone(UTC)
    )
    if latest_reference_update is not None:
        reference_time = (
            latest_reference_update.replace(tzinfo=UTC)
            if latest_reference_update.tzinfo is None
            else latest_reference_update.astimezone(UTC)
        )
        if reference_time > total_time:
            raise HTTPException(
                409, "Store Day totals predate the reference update; re-total before closing"
            )
    else:
        reference_time = None
    return {
        "store_day_id": day.id,
        "store_day_audit_version": day.audit_version,
        "totals_created_at": total_time.isoformat(),
        f"{category.lower()}_codes_checked": sorted(codes),
        "effective_references_checked": [
            {
                "category": category,
                "code": reference.code,
                "effective_from": reference.attributes.get("effective_from"),
                "effective_to": reference.attributes.get("effective_to"),
                "effective_on_transaction_date": True,
                "updated_at": (
                    reference.updated_at.isoformat() if reference.updated_at else None
                ),
            }
            for reference in sorted(references, key=lambda row: row.code)
        ],
        "latest_reference_update_at": reference_time.isoformat() if reference_time else None,
    }


@router.post("/api/cases/{case_id}/refresh-follow-up-lineage")
async def refresh_follow_up_lineage_action(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    from apps.cases.lineage import case_creation_parent_ids_query, linked_follow_up_child_ids_query
    from apps.corrections.follow_up import create_follow_up

    case = await db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "Case not found")
    scope.require_store(user, case.store_id)
    if case.status not in {"Open", "In Review", "In Investigation"}:
        raise HTTPException(409, "Only an active follow-up can be refreshed")
    parents = set((await db.execute(case_creation_parent_ids_query(db, case_id))).scalars().all())
    if len(parents) != 1:
        raise HTTPException(409, "Follow-up parent lineage is unavailable or ambiguous")
    parent_id = next(iter(parents))
    linked = set(
        (await db.execute(linked_follow_up_child_ids_query(db, parent_id))).scalars().all()
    )
    if case_id not in linked:
        raise HTTPException(409, "Follow-up is not linked to its parent")
    refreshed = await create_follow_up(db, parent_id, user, expected_child_id=case_id)
    return {"case_id": case_id, "amount_needs_review": refreshed.amount_needs_review}


@router.post("/api/cases/{case_id}/review-corrected-detail")
async def review_corrected_detail(
    case_id: str,
    body: DetailReview,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    """Close only when all recorded transactions pass the same supported detail rule."""
    if len(body.rationale.strip()) < 10:
        raise HTTPException(422, "A review rationale of at least 10 characters is required")
    # Reference setup takes the exclusive form of this lock before invalidating totals.
    # Hold the shared form across recheck and closure so Product/operator setup cannot
    # change between validation and commit. Keep lock order consistent with re-totaling.
    await lock_configuration(db)
    await lock_reconciliation(db)
    case = await db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "Case not found")
    scope.require_store(user, case.store_id)
    events = (
        (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == case_id,
                    AuditEvent.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                )
            )
        )
        .scalars()
        .all()
    )
    ids = set()
    for event in events:
        if event.after_state is not None and not isinstance(event.after_state, dict):
            raise HTTPException(409, "Case transaction lineage is invalid")
        if (event.after_state or {}).get("transaction_lineage_complete") is False:
            raise HTTPException(409, "Case transaction lineage is incomplete")
        values = (event.after_state or {}).get("transaction_ids")
        if (
            event.event_type == "CASE_CREATED"
            or event.actor in {"reconciliation-engine", "transaction-audit-engine"}
        ) and not values:
            raise HTTPException(409, "Case transaction lineage is incomplete")
        if values is not None:
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value for value in values
            ):
                raise HTTPException(409, "Case transaction lineage is invalid")
            ids.update(values)
    if not ids or len(ids) > 500:
        raise HTTPException(409, "Complete bounded transaction lineage is required")
    parent_ids = {
        event.after_state.get("parent_case_id")
        for event in events
        if event.event_type == "CASE_CREATED"
        and isinstance(event.after_state, dict)
        and event.after_state.get("parent_case_id")
    }
    if len(parent_ids) > 1 or any(not isinstance(parent_id, str) for parent_id in parent_ids):
        raise HTTPException(409, "Follow-up case lineage is invalid")
    if parent_ids:
        parent_id = next(iter(parent_ids))
        parent_events = (
            (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.case_id == parent_id,
                        AuditEvent.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not parent_events:
            raise HTTPException(409, "Follow-up parent lineage is incomplete")
        for event in parent_events:
            state = event.after_state
            if not isinstance(state, dict) or state.get("transaction_lineage_complete") is False:
                raise HTTPException(409, "Follow-up parent lineage is incomplete")
            values = state.get("transaction_ids")
            if (
                event.event_type == "CASE_CREATED"
                or event.actor in {"reconciliation-engine", "transaction-audit-engine"}
            ) and not values:
                raise HTTPException(409, "Follow-up parent lineage is incomplete")
            if values is not None and (
                not isinstance(values, list)
                or any(
                    not isinstance(value, str) or not value or value not in ids for value in values
                )
            ):
                raise HTTPException(409, "Follow-up parent lineage changed; refresh the follow-up")
    transactions = (
        (
            await db.execute(
                select(CanonicalTransaction)
                .where(CanonicalTransaction.id.in_(sorted(ids)))
                .order_by(CanonicalTransaction.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(transactions) != len(ids) or any(
        row.store_id != case.store_id or row.business_date != case.business_date
        for row in transactions
    ):
        raise HTTPException(409, "Case transaction lineage is incomplete or outside the store day")
    await lock_store_day(db, case.store_id, case.business_date)
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    exceptions = (
        (
            await db.execute(
                select(AuditException).where(AuditException.case_id == case_id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    codes = {item.exception_type for item in exceptions}
    if (
        len(codes) != 1
        or not codes.issubset(SUPPORTED)
        or any(item.status != "Open" or item.override_requested_by for item in exceptions)
    ):
        raise HTTPException(409, "Case must contain only open supported detail findings")
    code = next(iter(codes))
    if case.amount_needs_review:
        raise HTTPException(409, "Complete Finance amount review before the corrected-detail recheck")
    active_workflows = (
        await db.execute(
            select(Workflow)
            .where(Workflow.case_id == case_id, Workflow.state.in_(("Pending", "Reported", "Executed")))
            .with_for_update()
        )
    ).scalars().all()
    reported_workflow = None
    pending_validation = None
    if active_workflows:
        if (
            code not in SUPPORTED
            or case.status != "Pending Validation"
            or len(active_workflows) != 1
            or active_workflows[0].state != "Reported"
            or active_workflows[0].current_step != "Awaiting validation"
        ):
            raise HTTPException(409, "Complete or cancel active workflows before the corrected-detail recheck")
        reported_workflow = active_workflows[0]
        pending_validation = await db.scalar(
            select(ValidationObligation)
            .where(
                ValidationObligation.case_id == case_id,
                ValidationObligation.workflow_id == reported_workflow.id,
                ValidationObligation.status.in_(("Pending", "Waiting")),
            )
            .with_for_update()
        )
        if pending_validation is None:
            raise HTTPException(409, "The reported action has no pending validation for this case")
    elif case.status not in {"Open", "In Review"}:
        raise HTTPException(409, "The case is not ready for corrected-detail recheck")
    if code == "TRAN_OUT_BAL":
        from apps.corrections.approval import refresh_detail_balance

        for transaction in transactions:
            await refresh_detail_balance(db, transaction)
    try:
        failed = await recheck_correctable_detail(db, transactions, code)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if failed:
        raise HTTPException(409, "The audit error remains on one or more linked transactions")
    current_product_totals = {}
    if code == "SKU_NOT_FOUND":
        current_product_totals = await require_current_product_totals(db, case, sorted(ids))
    current_reference_totals = {}
    if code in {"REGISTER_NOT_FOUND", "CASHIER_NOT_FOUND", "STORE_NOT_FOUND"}:
        current_reference_totals = await require_current_reference_totals(
            db, case, transactions, code
        )
    current_detail_totals = {}
    if code == "ITEM_DETAIL_MISSING":
        day = await db.scalar(
            select(StoreDay)
            .where(
                StoreDay.store_id == case.store_id,
                StoreDay.business_date == case.business_date,
            )
            .with_for_update()
        )
        if day is None or day.audit_version < 1 or day.totals_stale:
            raise HTTPException(409, "Re-total the affected Store Day after recovering item detail")
        has_current_totals = await db.scalar(
            select(
                exists().where(
                    AuditTotal.store_day_id == day.id,
                    AuditTotal.audit_version == day.audit_version,
                )
            )
        )
        if not has_current_totals:
            raise HTTPException(
                409, "Current Store Day totals are unavailable; re-total before closing this case"
            )
        current_detail_totals = {
            "store_day_id": day.id,
            "store_day_audit_version": day.audit_version,
        }
    if code in {"TRAN_OUT_BAL", "ITEM_DETAIL_MISSING"}:
        await raise_new_detail_findings(db, transactions)
    actor = user.get("user") or "ontology.user"
    evidence = {
        "transaction_ids": sorted(ids),
        # Keep the source lineage on the closure snapshot so the evidence table
        # can link every rechecked transaction back to its original source row.
        "source_record_ids": sorted(
            {transaction.source_record_id for transaction in transactions if transaction.source_record_id}
        ),
        "error_code": code,
        "transactions_checked": len(ids),
        "all_linked_transactions_passed": True,
        "rationale": body.rationale.strip(),
        **current_product_totals,
        **current_reference_totals,
        **current_detail_totals,
    }
    for item in exceptions:
        item.status = "Resolved"
        db.add(
            EvidenceSnapshot(
                id=str(uuid.uuid4()),
                case_id=case_id,
                exception_id=item.id,
                evidence_type="Corrected detail recheck",
                evidence_status="Complete",
                source_system="Transaction Audit",
                evidence_data=evidence,
                retrieved_at=datetime.now(UTC),
            )
        )
    if pending_validation is not None and reported_workflow is not None:
        pending_validation.status = "Complete"
        pending_validation.verification_result = "Verified"
        reported_workflow.state = "Completed"
        reported_workflow.current_step = "Closed"
    case.status = "Closed"
    case.investigation_status = "Resolved"
    nimbus.audit(
        db,
        "CORRECTED_DETAIL_REVIEWED",
        case_id,
        "Case",
        case_id,
        "Finance reviewed corrected transaction detail and closed the case",
        actor=actor,
        after=evidence,
    )
    await db.commit()
    return {"case_id": case_id, "status": case.status, "transaction_count": len(ids)}


async def raise_new_detail_findings(
    db: AsyncSession, transactions: list[CanonicalTransaction]
) -> tuple[dict, int]:
    """Surface detail errors previously masked by an out-of-balance receipt."""
    from apps.cases.lineage import case_creation_mentions_transaction
    from apps.corrections.models import TransactionAdjustment
    from apps.transactions.models import TransactionDiscount

    findings = []

    def flag(code, amount, *rows, detection_rule_id=None, detection_rule_name=None, **_):
        for row in rows:
            findings.append(
                (
                    code,
                    row.store_id,
                    row.business_date,
                    amount,
                    [row.id],
                    row.currency,
                    detection_rule_id,
                    detection_rule_name,
                )
            )

    ids = [row.id for row in transactions]
    if not ids:
        return {}, 0
    by_id = {row.id: row for row in transactions}
    for row in transactions:
        if row.detail_status == "Unbalanced":
            flag("TRAN_OUT_BAL", abs(row.signed_amount), row)
    for batch in chunks(ids):
        discounts = (
            (
                await db.execute(
                    select(TransactionDiscount).where(
                        TransactionDiscount.transaction_id.in_(batch),
                        TransactionDiscount.kind == "Manual",
                    )
                )
            )
            .scalars()
            .all()
        )
        for discount in discounts:
            if not (discount.description or "").strip():
                flag("DISC_REASON_REQ", 0, by_id[discount.transaction_id])
    await run_detail_rules(db, transactions, flag)
    await run_configured_transaction_rules(
        db,
        transactions,
        flag,
        business_date=transactions[0].business_date,
        store_ids={row.store_id for row in transactions},
    )
    codes = {item[0] for item in findings}
    rule_ids = {item[6] or f"RECON-{item[0]}" for item in findings}
    prior_findings = bool(codes) and await db.scalar(
        select(
            exists().where(
                AuditException.exception_type.in_(codes),
                AuditException.detection_rule_id.in_(rule_ids),
            )
        )
    )
    new = []
    groups = {}
    for finding in findings:
        code, _, _, _, transaction_ids, _, rule_id, _ = finding
        groups.setdefault((code, rule_id or f"RECON-{code}"), {}).setdefault(
            transaction_ids[0], finding
        )
    for (code, rule_id), group in groups.items():
        for batch in chunks(group):
            overridden_ids, existing_ids, follow_up_ids = set(), set(), set()
            if prior_findings:
                event = AuditEvent.__table__.alias()
                stale_event = AuditEvent.__table__.alias()
                linked = case_creation_mentions_transaction(db, CanonicalTransaction.id, event.c)
                later_correction = exists(
                    select(TransactionAdjustment.id)
                    .where(
                        TransactionAdjustment.transaction_id == CanonicalTransaction.id,
                        TransactionAdjustment.status == "Approved",
                        TransactionAdjustment.reviewed_at > AuditException.override_approved_at,
                    )
                    .correlate(CanonicalTransaction, AuditException)
                )
                history = (
                    select(AuditException.id)
                    .join(Case, Case.id == AuditException.case_id)
                    .join(event, event.c.case_id == Case.id)
                    .where(
                        AuditException.exception_type == code,
                        AuditException.detection_rule_id == rule_id,
                        event.c.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                        linked,
                    )
                    .correlate(CanonicalTransaction)
                )
                overridden = history.where(
                    AuditException.status == "Overridden",
                    AuditException.override_approved_at.is_not(None),
                    event.c.created_at <= AuditException.override_approved_at,
                    AuditException.exception_type == code,
                    ~later_correction,
                ).exists()
                existing = history.where(
                    Case.status != "Closed", AuditException.status == "Open"
                ).exists()
                awaiting_follow_up = history.where(
                    Case.status == "Closed",
                    Case.amount_needs_review.is_(True),
                    exists(
                        select(stale_event.c.id).where(
                            stale_event.c.case_id == Case.id,
                            stale_event.c.event_type == "CASE_EVIDENCE_STALE",
                        )
                    ),
                ).exists()
                states = (
                    await db.execute(
                        select(
                            CanonicalTransaction.id, overridden, existing, awaiting_follow_up
                        ).where(CanonicalTransaction.id.in_(batch))
                    )
                ).all()
                overridden_ids = {
                    transaction_id
                    for transaction_id, was_overridden, _, _ in states
                    if was_overridden
                }
                existing_ids = {
                    transaction_id for transaction_id, _, is_open, _ in states if is_open
                }
                follow_up_ids = {
                    transaction_id for transaction_id, _, _, awaiting in states if awaiting
                }
            for transaction_id in batch:
                if transaction_id in overridden_ids:
                    continue
                row = by_id[transaction_id]
                if row.reconciliation_status != "Duplicate":
                    row.reconciliation_status, row.disposition = "Exception", "Awaiting"
                if transaction_id not in existing_ids and transaction_id not in follow_up_ids:
                    new.append(group[transaction_id])
    if new:
        return await create_incremental_detail_cases(db, new)
    return {}, 0


async def create_incremental_detail_cases(
    db: AsyncSession, findings: list[tuple]
) -> tuple[dict, int]:
    """Keep prior case totals when a new transaction joins an existing case."""
    scopes = {(item[1], item[2], item[5]) for item in findings}
    codes = {item[0] for item in findings}
    rules = {(item[6] if len(item) > 6 else None) or f"RECON-{item[0]}" for item in findings}
    cases = (
        (
            await db.execute(
                select(Case)
                .where(
                    tuple_(Case.store_id, Case.business_date, Case.currency).in_(scopes),
                    Case.status == "Open",
                    Case.id.in_(
                        select(AuditException.case_id).where(
                            AuditException.exception_type.in_(codes),
                            AuditException.detection_rule_id.in_(rules),
                        )
                    ),
                )
                .order_by(Case.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    before = {
        case.id: (case.total_exception_amount or 0, case.total_exposure or 0) for case in cases
    }
    old_ids = set()
    for batch in chunks(before):
        old_ids.update(
            (await db.execute(select(AuditException.id).where(AuditException.case_id.in_(batch))))
            .scalars()
            .all()
        )
    result = await create_reconciliation_cases(db, findings)
    await db.flush()
    if before:
        by_id = {case.id: case for case in cases}
        updated = set()
        for batch in chunks(before):
            exceptions = (
                (await db.execute(select(AuditException).where(AuditException.case_id.in_(batch))))
                .scalars()
                .all()
            )
            for item in exceptions:
                if item.id not in old_ids:
                    amount, exposure = before[item.case_id]
                    before[item.case_id] = (
                        amount + item.exception_amount,
                        exposure + item.estimated_exposure,
                    )
                    updated.add(item.case_id)
        for case_id in updated:
            case = by_id[case_id]
            case.total_exception_amount, case.total_exposure = before[case.id]
            total = case.total_exception_amount
            case.priority = "Critical" if total > 3000 else "High" if total > 1000 else "Normal"
    return result
