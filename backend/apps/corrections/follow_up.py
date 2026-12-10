"""Create auditable follow-up cases without changing closed case history."""

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from integrations.ontology.nimbus import audit, sla_due
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.identifiers import generate_case_number
from apps.cases.lineage import (
    audit_json_boolean_is,
    case_creation_parent_ids_query,
    linked_follow_up_child_ids_query,
)
from apps.cases.models import (
    Case,
)
from apps.cases.models import (
    Exception as CaseException,
)
from apps.security import scope
from apps.store_days.freshness import lock_store_day_identity

EXCEPTION_COPY_PAGE_SIZE = 500


async def create_follow_up(db: AsyncSession, case_id: str, user: dict, *, expected_child_id: str | None = None) -> Case:
    from apps.ingest.reconciliation import lock_reconciliation

    await lock_reconciliation(db)
    parent = await lock_root_case(db, case_id, user)
    # Finding or creating the follow-up case is check-then-insert under the Store Day's lock.
    await lock_store_day_identity(db, parent.store_id, parent.business_date)
    events = await parent_lineage_events(db, parent.id)
    state = await load_follow_up_state(db, parent.id, events)
    if expected_child_id is not None and (
        len(state.children) != 1 or state.children[0].id != expected_child_id
    ):
        raise HTTPException(status_code=409, detail="This is not the current follow-up case")
    if state.children and not state.pending_event_ids:
        child = state.children[0]
        await refresh_follow_up_lineage(db, parent, child, user)
        await db.commit()
        await db.refresh(child)
        return child
    if not state.pending_event_ids:
        raise HTTPException(status_code=409, detail="No new correction requires a follow-up")
    if state.children:
        child = state.children[0]
        await refresh_existing_follow_up(db, child, events, state.pending_event_ids, user)
        await refresh_follow_up_lineage(db, parent, child, user)
    else:
        child = await create_child_case(db, parent, user)
    audit(
        db,
        "CASE_FOLLOW_UP_LINKED",
        parent.id,
        "Case",
        child.id,
        "Correction linked to follow-up case",
        actor=user["user"],
        after={"follow_up_id": child.id, "stale_event_ids": sorted(
            event.id for event in events if event.event_type == "CASE_EVIDENCE_STALE"
        )},
    )
    # A correction can invalidate both the root and an earlier closed follow-up.
    # Link that follow-up's matching stale events to the new review as well.
    pending_adjustments = {
        event.object_id for event in events
        if event.id in state.pending_event_ids and event.object_type == "TransactionAdjustment"
    }
    if pending_adjustments:
        prior_children = linked_follow_up_child_ids_query(db, parent.id)
        affected_children = select(AuditEvent.case_id).join(Case, Case.id == AuditEvent.case_id).where(
            Case.id.in_(prior_children), Case.id != child.id, Case.status == "Closed",
            AuditEvent.event_type == "CASE_EVIDENCE_STALE",
            AuditEvent.object_type == "TransactionAdjustment",
            AuditEvent.object_id.in_(pending_adjustments),
        )
        prior_stale = (await db.execute(select(AuditEvent).where(
            AuditEvent.case_id.in_(affected_children), AuditEvent.event_type == "CASE_EVIDENCE_STALE",
        ))).scalars().all()
        grouped = {}
        for event in prior_stale:
            grouped.setdefault(event.case_id, []).append(event.id)
        for prior_case_id, stale_ids in grouped.items():
            audit(db, "CASE_FOLLOW_UP_LINKED", prior_case_id, "Case", child.id,
                  "Correction linked to subsequent follow-up case", actor=user["user"],
                  after={"follow_up_id": child.id, "stale_event_ids": sorted(stale_ids)})
    await db.commit()
    await db.refresh(child)
    return child


async def lock_root_case(db: AsyncSession, case_id: str, user: dict) -> Case:
    """Resolve a follow-up lineage to its original case and lock that root."""
    seen: set[str] = set()
    while True:
        if case_id in seen:
            raise HTTPException(status_code=409, detail="Cycle in follow-up case lineage")
        seen.add(case_id)
        current = await db.get(Case, case_id)
        if not current:
            raise HTTPException(status_code=404, detail="Case not found")
        scope.require_store(user, current.store_id)
        if current.status != "Closed" or not current.amount_needs_review:
            raise HTTPException(
                status_code=409, detail="Only a closed case with stale amounts needs a follow-up"
            )
        parent_ids = set(
            (await db.execute(case_creation_parent_ids_query(db, case_id))).scalars().all()
        )
        if len(parent_ids) > 1:
            raise HTTPException(status_code=409, detail="Ambiguous follow-up case lineage")
        if not parent_ids:
            break
        case_id = parent_ids.pop()
    parent = (
        await db.execute(
            select(Case)
            .where(Case.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not parent:
        raise HTTPException(status_code=404, detail="Case not found")
    scope.require_store(user, parent.store_id)
    if parent.status != "Closed" or not parent.amount_needs_review:
        raise HTTPException(
            status_code=409, detail="Only a closed case with stale amounts needs a follow-up"
        )

    return parent


async def parent_lineage_events(db: AsyncSession, parent_id: str) -> list[AuditEvent]:
    """Load invalidation and follow-up events without the potentially large creation payload."""
    return (
        (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.case_id == parent_id,
                    AuditEvent.event_type.in_(["CASE_EVIDENCE_STALE", "CASE_FOLLOW_UP_LINKED"]),
                )
            )
        )
        .scalars()
        .all()
    )


@dataclass
class FollowUpState:
    pending_event_ids: list[str]
    children: list[Case]


async def load_follow_up_state(
    db: AsyncSession, parent_id: str, events: list[AuditEvent]
) -> FollowUpState:
    """Find stale events not already handled and lock the active child, if any."""
    stale_ids = {event.id for event in events if event.event_type == "CASE_EVIDENCE_STALE"}
    links = [event for event in events if event.event_type == "CASE_FOLLOW_UP_LINKED"]
    handled = {
        event_id
        for event in links
        if isinstance(event.after_state, dict)
        and isinstance(event.after_state.get("stale_event_ids"), list)
        for event_id in event.after_state["stale_event_ids"]
        if isinstance(event_id, str)
    }
    child_ids = linked_follow_up_child_ids_query(db, parent_id)
    # A later correction may already have invalidated the linked follow-up directly.
    # Count that as handled even if nobody revisited the original case afterwards.
    child_corrections = set(
        (
            await db.execute(
                select(AuditEvent.object_id)
                .where(
                    AuditEvent.case_id.in_(child_ids),
                    AuditEvent.event_type == "CASE_EVIDENCE_STALE",
                    AuditEvent.object_type == "TransactionAdjustment",
                    audit_json_boolean_is(db, AuditEvent, "case_closed", False),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    handled.update(
        event.id
        for event in events
        if event.event_type == "CASE_EVIDENCE_STALE"
        and event.object_type == "TransactionAdjustment"
        and event.object_id in child_corrections
    )
    pending = sorted(stale_ids - handled)
    children = list(
        (
            await db.execute(
                select(Case)
                .where(Case.id.in_(child_ids), Case.status != "Closed")
                .order_by(Case.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(children) > 1:
        raise HTTPException(
            status_code=409, detail="Multiple active follow-ups require manual investigation"
        )
    return FollowUpState(pending, children)


async def refresh_existing_follow_up(
    db: AsyncSession, child: Case, events: list[AuditEvent], pending: list[str], user: dict
) -> None:
    """Invalidate existing child evidence for newly stale parent corrections."""
    if child.status in {"Resolving", "Pending Validation"}:
        raise HTTPException(status_code=409, detail="Follow-up has an active workflow")
    from apps.corrections.reconciliation import invalidate_case_evidence

    for event in events:
        if event.id in pending:
            await invalidate_case_evidence(db, [child], event.object_id, user["user"])


async def refresh_follow_up_lineage(db: AsyncSession, parent: Case, child: Case, user: dict) -> None:
    """Append newly recorded parent links to an active follow-up before review."""
    if child.status in {"Resolving", "Pending Validation"}:
        raise HTTPException(status_code=409, detail="Follow-up has an active workflow")
    parent_ids, complete = await case_lineage(db, parent.id)
    child_ids, child_complete = await case_lineage(db, child.id)
    if not complete or not child_complete:
        raise HTTPException(status_code=409, detail="Case transaction lineage is incomplete")
    added = sorted(set(parent_ids) - set(child_ids))
    if not added:
        return
    if len(set(parent_ids) | set(child_ids)) > 500:
        raise HTTPException(status_code=409, detail="Follow-up transaction lineage exceeds the review limit")
    from apps.corrections.reconciliation import invalidate_case_evidence

    await invalidate_case_evidence(db, [child], "lineage-refresh", user["user"])
    audit(db, "CASE_UPDATED", child.id, "Case", child.id,
          "Follow-up transaction lineage refreshed from parent", actor=user["user"],
          after={"transaction_ids": added, "parent_case_id": parent.id})


async def create_child_case(db: AsyncSession, parent: Case, user: dict) -> Case:
    """Copy exception context to a new case without mutating closed history."""
    first_page = await load_exception_copy_page(db, parent.id, None)
    if not first_page:
        raise HTTPException(status_code=409, detail="Closed case has no exceptions to review")
    child = Case(
        id=str(uuid.uuid4()),
        case_number=generate_case_number(parent.business_date),
        status="Open",
        case_type=parent.case_type,
        business_date=parent.business_date,
        store_id=parent.store_id,
        currency=parent.currency,
        amount_needs_review=True,
        total_exception_amount=parent.total_exception_amount,
        total_exposure=parent.total_exposure,
        investigation_status="Pending",
        evidence_completeness=0,
        priority=parent.priority,
        sla_due_at=sla_due(parent.priority),
    )
    db.add(child)
    await db.flush()
    originals = first_page
    while originals:
        for original in originals:
            db.add(
                CaseException(
                    id=str(uuid.uuid4()),
                    case_id=child.id,
                    exception_type=original.exception_type,
                    exception_family=original.exception_family,
                    source_system=original.source_system,
                    detection_origin=original.detection_origin,
                    detection_rule_id=original.detection_rule_id,
                    exception_amount=original.exception_amount,
                    estimated_exposure=original.estimated_exposure,
                    severity=original.severity,
                    confidence=original.confidence,
                    close_impact=original.close_impact,
                    close_blocker_reason=original.close_blocker_reason,
                    status="Open",
                )
            )
        await db.flush()
        originals = await load_exception_copy_page(db, parent.id, originals[-1].id)
    transaction_ids, lineage_complete = await case_lineage(db, parent.id)
    audit(
        db,
        "CASE_CREATED",
        child.id,
        "Case",
        child.id,
        "Follow-up to a corrected closed case",
        actor=user["user"],
        after={"parent_case_id": parent.id, "transaction_ids": transaction_ids,
               "transaction_lineage_complete": lineage_complete},
    )
    return child


async def case_lineage(db: AsyncSession, case_id: str) -> tuple[list[str], bool]:
    lineage_events = (
        await db.execute(
            select(AuditEvent)
            .where(AuditEvent.case_id == case_id, AuditEvent.event_type.in_(("CASE_CREATED", "CASE_UPDATED")))
        )
    ).scalars().all()
    lineage_states = [event.after_state for event in lineage_events]
    transaction_ids = sorted({
        item for state in lineage_states if isinstance(state, dict)
        for item in (state.get("transaction_ids") if isinstance(state.get("transaction_ids"), list) else [])
        if isinstance(item, str) and item
    })
    lineage_complete = bool(lineage_events) and all(
        isinstance(event.after_state, dict)
        and event.after_state.get("transaction_lineage_complete") is not False
        and (
            (isinstance(event.after_state.get("transaction_ids"), list)
             and bool(event.after_state["transaction_ids"])
             and all(isinstance(item, str) and bool(item) for item in event.after_state["transaction_ids"]))
            if event.event_type == "CASE_CREATED" or event.actor in {"reconciliation-engine", "transaction-audit-engine"}
            else (event.after_state.get("transaction_ids") is None or (
                isinstance(event.after_state["transaction_ids"], list)
                and all(isinstance(item, str) and bool(item) for item in event.after_state["transaction_ids"])))
        )
        for event in lineage_events
    )
    return transaction_ids, lineage_complete


async def load_exception_copy_page(
    db: AsyncSession, parent_id: str, last_id: str | None
) -> list[CaseException]:
    """Read a stable, bounded page of immutable parent exception context."""
    query = select(CaseException).where(CaseException.case_id == parent_id)
    if last_id is not None:
        query = query.where(CaseException.id > last_id)
    return list(
        (await db.execute(query.order_by(CaseException.id).limit(EXCEPTION_COPY_PAGE_SIZE)))
        .scalars()
        .all()
    )
