"""Development-only demo data endpoints."""

import uuid
from datetime import UTC, datetime

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import (
    Case,
    Finding,
    Recommendation,
)
from apps.cases.models import (
    Exception as DBException,
)
from apps.development.scenario_expectations import (
    compare_scenario_result,
    scenario_comparison_result,
    scenario_expectations,
    scenario_run_diagnostics,
)
from apps.security import scope
from apps.security.authentication import require_role

router = APIRouter(tags=["Development"])


@router.get("/api/demo-scenarios")
async def list_demo_scenarios(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(
        require_role("analyst", "finance", "it")
    ),
):
    """List synthetic case scenarios within the caller's normal store scope."""
    query = (
        select(Case, DBException, AuditEvent)
        .join(DBException, DBException.case_id == Case.id)
        .join(AuditEvent, AuditEvent.case_id == Case.id)
        .where(
            Case.case_number.like("DEMO-SC-%"),
            AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
            AuditEvent.actor == "demo.seed",
        )
        .order_by(Case.case_number)
        .limit(500)
    )
    rows = (await db.execute(scope.restrict(query, user, Case.store_id))).all()
    case_ids = [case.id for case, _, _ in rows]
    events = (
        (
            await db.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.case_id.in_(case_ids),
                    AuditEvent.event_type.in_(
                        (
                            "AGENT_RUN",
                            "SPECIALIST_AGENT_RUN",
                            "SPECIALIST_ROUTING_PLAN",
                            "AGENT_EVIDENCE_FALLBACK",
                            "INVESTIGATION_COMPLETED",
                        )
                    ),
                )
                .order_by(AuditEvent.seq, AuditEvent.created_at, AuditEvent.id)
            )
        )
        .scalars()
        .all()
        if case_ids
        else []
    )
    activity = {}
    events_by_case = {}
    for event in events:
        events_by_case.setdefault(event.case_id, []).append(event)
        entry = activity.setdefault(
            event.case_id,
            {
                "agent_runs": 0,
                "specialist_runs": 0,
                "evidence_fallback_runs": 0,
            },
        )
        if event.event_type == "AGENT_RUN":
            entry["agent_runs"] += 1
        elif event.event_type == "SPECIALIST_AGENT_RUN":
            entry["specialist_runs"] += 1
        elif event.event_type == "AGENT_EVIDENCE_FALLBACK":
            entry["evidence_fallback_runs"] += 1
    comparison_by_case = {
        case_id: scenario_comparison_result(case_events)
        for case_id, case_events in events_by_case.items()
    }
    recommendations = (
        (
            await db.execute(
                select(Recommendation)
                .where(Recommendation.case_id.in_(case_ids))
                .order_by(Recommendation.created_at, Recommendation.id)
            )
        )
        .scalars()
        .all()
        if case_ids
        else []
    )
    recommendation_by_case = {row.case_id: row for row in recommendations}

    def linked_action(case_id):
        recommendation = recommendation_by_case.get(case_id)
        return recommendation.action_class if recommendation else None

    return [
        {
            "case_id": case.id,
            "case_number": case.case_number,
            "scenario": (creation.after_state or {}).get("scenario_id", "Unknown scenario"),
            "exception_type": exception.exception_type,
            "investigation_status": case.investigation_status,
            "actual_recommendation_action": linked_action(case.id),
            "expected": scenario_expectations((creation.after_state or {}).get("scenario_id")),
            "comparison_source": comparison_by_case.get(case.id, (None, None))[1],
            "run_diagnostics": scenario_run_diagnostics(events_by_case.get(case.id, [])),
            "expectation_review": compare_scenario_result(
                (creation.after_state or {}).get("scenario_id"),
                comparison_by_case.get(case.id, (None, None))[0],
                actual_investigation_status=case.investigation_status,
                actual_recommendation_action=linked_action(case.id),
                state_evaluated=comparison_by_case.get(case.id, (None, None))[0] is not None,
            ),
            **{
                key: activity.get(case.id, {}).get(key, default)
                for key, default in (
                    ("agent_runs", 0),
                    ("specialist_runs", 0),
                    ("evidence_fallback_runs", 0),
                )
            },
            "result_available": comparison_by_case.get(case.id, (None, None))[0] is not None,
        }
        for case, exception, creation in rows
    ]


@router.get("/api/demo-scenarios/{case_id}/comparison")
async def demo_scenario_comparison(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(
        require_role("analyst", "finance", "it")
    ),
):
    """Compare a scoped synthetic case's latest agent result to fixture labels."""
    query = (
        select(Case, AuditEvent)
        .join(AuditEvent, AuditEvent.case_id == Case.id)
        .where(
            Case.id == case_id,
            Case.case_number.like("DEMO-SC-%"),
            AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
            AuditEvent.actor == "demo.seed",
        )
    )
    row = (await db.execute(scope.restrict(query, user, Case.store_id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Demo scenario not found")
    case, creation = row
    events = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.case_id == case_id,
                AuditEvent.event_type.in_(
                    (
                        "AGENT_RUN",
                        "SPECIALIST_AGENT_RUN",
                        "SPECIALIST_ROUTING_PLAN",
                        "AGENT_EVIDENCE_FALLBACK",
                        "INVESTIGATION_COMPLETED",
                    )
                ),
            )
            .order_by(AuditEvent.seq.desc(), AuditEvent.created_at.desc(), AuditEvent.id.desc())
        )
    ).scalars().all()
    result, _source = scenario_comparison_result(list(reversed(events)))
    lead_event = next((event for event in events if event.event_type == "AGENT_RUN"), None)
    agent_run_id = (lead_event.after_state or {}).get("agent_run_id") if lead_event else None
    link = (
        (
            await db.execute(
                select(AuditEvent.after_state)
                .where(
                    AuditEvent.case_id == case_id,
                    AuditEvent.event_type == "INVESTIGATION_COMPLETED",
                    AuditEvent.after_state["agent_run_id"].as_string() == agent_run_id,
                )
                .order_by(AuditEvent.seq.desc(), AuditEvent.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if agent_run_id
        else None
    )
    recommendation = (
        await db.get(Recommendation, (link or {}).get("recommendation_id")) if link else None
    )
    return compare_scenario_result(
        (creation.after_state or {}).get("scenario_id"),
        result,
        actual_investigation_status=case.investigation_status,
        actual_recommendation_action=(recommendation.action_class if recommendation else None),
        state_evaluated=result is not None,
    )


@router.post("/api/seed")
async def seed_demo_data(
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("it")),
):
    """Load synthetic demo cases only into an empty case database."""
    if (await db.execute(select(func.count(Case.id)))).scalar():
        raise HTTPException(status_code=409, detail="Data already present")

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    demo_cases = (
        (
            "Timing Difference",
            "STORE-014",
            "Ready for Decision",
            "In Review",
            "High",
            "TIMING_DIFFERENCE",
            "Settlement",
            550,
            0,
            "Medium",
            "Refund of $550 occurred after 23:00 cutoff; confirmed by processor settlement batch.",
            "Timing",
            "Disposition Only",
        ),
        (
            "Duplicate Sales",
            "STORE-022",
            "In Progress",
            "In Investigation",
            "Normal",
            "DUPLICATE_SALES",
            "Transaction Audit",
            1280,
            1280,
            "High",
            None,
            None,
            None,
        ),
        (
            "Missing Refund",
            "STORE-007",
            "Pending",
            "Open",
            "Critical",
            "MISSING_REFUND",
            "Payment Reconciliation",
            3420,
            3420,
            "Critical",
            None,
            None,
            None,
        ),
        (
            "Connector Failure",
            "STORE-031",
            "Needs Intervention",
            "Open",
            "High",
            "CONNECTOR_TIMEOUT",
            "Ingestion",
            0,
            0,
            "Medium",
            None,
            None,
            None,
        ),
    )
    for index, values in enumerate(demo_cases, start=1):
        (
            case_type,
            store,
            status,
            investigation_status,
            priority,
            exception_type,
            family,
            amount,
            exposure,
            severity,
            conclusion,
            disposition,
            action_class,
        ) = values
        case_id = str(uuid.uuid4())
        db.add(
            Case(
                id=case_id,
                case_number=f"ZA-{today.replace('-', '')}-{index:04d}",
                status=status,
                case_type=case_type,
                business_date=today,
                store_id=store,
                total_exception_amount=amount,
                total_exposure=exposure,
                investigation_status=investigation_status,
                evidence_completeness=100 if conclusion else 40,
                priority=priority,
            )
        )
        await db.flush()
        db.add(
            DBException(
                id=str(uuid.uuid4()),
                case_id=case_id,
                exception_type=exception_type,
                exception_family=family,
                source_system="POS",
                detection_origin="Audit Rule",
                detection_rule_id=f"RULE-{exception_type}",
                exception_amount=amount,
                estimated_exposure=exposure,
                severity=severity,
                confidence="High",
                close_impact="Yes" if amount else "No",
            )
        )
        if conclusion:
            investigation_id = f"INV-{index:04d}"
            db.add(
                Finding(
                    id=str(uuid.uuid4()),
                    case_id=case_id,
                    investigation_id=investigation_id,
                    conclusion=conclusion,
                    finding_type="Supported Finding",
                    confidence="High",
                    supporting_rationale="Evidence complete and consistent across sources.",
                )
            )
            db.add(
                Recommendation(
                    id=str(uuid.uuid4()),
                    case_id=case_id,
                    investigation_id=investigation_id,
                    disposition_type=disposition,
                    action_class=action_class,
                    expected_workflow="Apply classification -> Schedule validation -> Monitor -> Close",
                    financial_impact=0,
                    confidence="High",
                )
            )
        db.add(
            AuditEvent(
                id=str(uuid.uuid4()),
                event_type="CASE_CREATED",
                actor="system",
                object_type="Case",
                object_id=case_id,
                case_id=case_id,
                action_description=f"Case created: {case_type}",
            )
        )

    await db.commit()
    return {"seeded": len(demo_cases)}


SCALE_DEMO_CASE_TYPES = (
    "Timing Difference",
    "Duplicate Sales",
    "Missing Refund",
    "Amount Mismatch",
    "Orphan Payment",
    "Unmatched Sale",
    "Bank Deposit Variance",
    "Incomplete Feed",
    "Balancing Variance",
)


@router.post("/api/action-center/scale-demo")
async def scale_demo(
    cases: int = Query(50_000, ge=1_000, le=500_000),
    stores: int = Query(300, ge=10, le=1_000),
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("it")),
):
    """Create tagged synthetic cases for action-center volume checks."""
    case_types_sql = (
        "ARRAY[" + ",".join(f"'{case_type}'" for case_type in SCALE_DEMO_CASE_TYPES) + "]"
    )
    tag = uuid.uuid4().hex[:4].upper()
    await db.execute(
        text(f"""
        INSERT INTO cases (id, case_number, status, case_type, business_date, store_id, total_exception_amount,
            total_exposure, investigation_status, evidence_completeness, assigned_to, priority, sla_due_at, created_at, updated_at)
        SELECT gen_random_uuid()::text, 'ZS-DEMO-{tag}-' || lpad(i::text, 7, '0'),
            CASE WHEN random() < 0.35 THEN 'In Review' WHEN random() < 0.5 THEN 'Open' WHEN random() < 0.4 THEN 'In Investigation'
                 WHEN random() < 0.25 THEN 'Resolving' WHEN random() < 0.2 THEN 'Pending Validation' ELSE 'Closed' END,
            ({case_types_sql})[1 + floor(random() * {len(SCALE_DEMO_CASE_TYPES)})::int],
            to_char(current_date - floor(random() * 14)::int, 'YYYY-MM-DD'),
            'STORE-' || lpad((1 + floor(random() * :stores)::int)::text, 3, '0'),
            round((power(random(), 3) * 6000 + 1)::numeric, 2), round((power(random(), 3) * 5000)::numeric, 2),
            'Pending', 100, NULL, 'Normal', now() + ((random() * 90 - 20) || ' hours')::interval,
            now() - ((random() * 14 * 24) || ' hours')::interval, now()
        FROM generate_series(1, :n) AS i
    """),
        {"n": cases, "stores": stores},
    )
    await db.execute(
        text(f"""
        UPDATE cases SET priority = CASE WHEN total_exposure > 3000 THEN 'Critical' WHEN total_exposure > 1000 THEN 'High' ELSE 'Normal' END,
            investigation_status = CASE WHEN status = 'In Review' THEN 'Ready for Decision' WHEN status = 'Closed' THEN 'Resolved' ELSE 'Pending' END,
            evidence_completeness = CASE WHEN status IN ('Open') THEN 0 ELSE 100 END
        WHERE case_number LIKE 'ZS-DEMO-{tag}-%'
    """)
    )
    await db.commit()
    total = (await db.execute(select(func.count()).select_from(Case))).scalar()
    return {"created": cases, "tag": tag, "total_cases": total}


@router.delete("/api/action-center/scale-demo")
async def clear_scale_demo(
    db: AsyncSession = Depends(get_db),
    _user: dict = Depends(require_role("it")),
):
    """Delete only cases created in the reserved synthetic-data namespace."""
    result = await db.execute(delete(Case).where(Case.case_number.like("ZS-DEMO-%")))
    await db.commit()
    return {"deleted": result.rowcount or 0}
