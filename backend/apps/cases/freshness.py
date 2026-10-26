"""Change-based invalidation for evidence used in case decisions."""

from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.models import Case, EvidenceConflict, EvidenceSnapshot, Recommendation, Workflow


async def mark_case_evidence_stale(
    db: AsyncSession,
    store_id: str,
    business_date: str,
    actor: str,
    reason: str,
) -> int:
    """Stale evidence and pending decisions for active cases on one changed Store Day."""
    return await mark_case_evidence_stale_many(db, [(store_id, business_date)], actor, reason)


async def mark_case_evidence_stale_many(
    db: AsyncSession,
    day_keys: list[tuple[str, str]],
    actor: str,
    reason: str,
) -> int:
    """Invalidate active cases for many changed Store Days using bounded queries."""
    ordered_keys = sorted(set(day_keys))
    cases = []
    for offset in range(0, len(ordered_keys), 200):
        key_chunk = ordered_keys[offset : offset + 200]
        cases.extend(
            (
                await db.execute(
                    select(Case)
                    .where(
                        tuple_(Case.store_id, Case.business_date).in_(key_chunk),
                        Case.status.not_in(("Closed", "Auto-Resolved", "Resolved")),
                    )
                    .order_by(Case.id)
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
    if not cases:
        return 0

    case_ids = [case.id for case in cases]
    snapshots = []
    for offset in range(0, len(case_ids), 500):
        snapshots.extend(
            (
                await db.execute(
                    select(EvidenceSnapshot)
                    .where(EvidenceSnapshot.case_id.in_(case_ids[offset : offset + 500]))
                    .order_by(EvidenceSnapshot.case_id, EvidenceSnapshot.id)
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
    changed_by_case: dict[str, int] = {}
    now = utcnow()
    for snapshot in snapshots:
        if snapshot.evidence_status == "Stale":
            continue
        snapshot.evidence_status = "Stale"
        snapshot.evidence_data = {
            **(snapshot.evidence_data or {}),
            "source_records_stale": True,
            "stale_reason": reason,
            "stale_at": now.isoformat(),
        }
        changed_by_case[snapshot.case_id] = changed_by_case.get(snapshot.case_id, 0) + 1

    if not changed_by_case:
        return 0

    recommendations = (
        (
            await db.execute(
                select(Recommendation)
                .where(
                    Recommendation.case_id.in_(changed_by_case),
                    Recommendation.status.in_(("Proposed", "Approved")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for recommendation in recommendations:
        recommendation.status = "Needs Review"

    conflicts = (
        (
            await db.execute(
                select(EvidenceConflict)
                .where(
                    EvidenceConflict.case_id.in_(changed_by_case),
                    EvidenceConflict.status == "Open",
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for conflict in conflicts:
        conflict.status = "Stale"

    workflows = (
        (
            await db.execute(
                select(Workflow)
                .where(
                    Workflow.case_id.in_(changed_by_case),
                    Workflow.state == "Pending",
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    cancelled_by_case: dict[str, list[str]] = {}
    for workflow in workflows:
        workflow.state = "Cancelled"
        workflow.current_step = "Cancelled: evidence changed; investigate again before disposition"
        cancelled_by_case.setdefault(workflow.case_id, []).append(workflow.id)

    for case in cases:
        if case.id not in changed_by_case:
            continue
        case.evidence_completeness = 0
        case.investigation_status = "Needs Review"
        if case.status == "Resolving":
            case.status = "Open"
        audit(
            db,
            "CASE_EVIDENCE_STALE",
            case.id,
            "Case",
            case.id,
            "Evidence used in this case became stale after Store Day data changed",
            actor=actor,
            after={
                "reason": reason,
                "stale_snapshot_count": changed_by_case[case.id],
                "cancelled_workflow_ids": cancelled_by_case.get(case.id, []),
            },
        )
    return sum(changed_by_case.values())
