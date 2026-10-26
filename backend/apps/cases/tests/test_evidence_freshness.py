"""Changed Store Day inputs stale old investigation evidence and pending decisions."""

import asyncio

from apps.cases import freshness
from model_base import utcnow
from models import (
    Base,
    Case,
    EvidenceSnapshot,
    Recommendation,
    Workflow,
)
from models import (
    Exception as DBException,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_changed_store_day_stales_active_case_evidence_and_cancels_pending_decision(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        Case(
                            id="active",
                            case_number="CASE-ACTIVE",
                            case_type="Reconciliation",
                            business_date="2026-10-01",
                            store_id="S1",
                            status="Resolving",
                            investigation_status="Ready for Decision",
                            evidence_completeness=100,
                        ),
                        Case(
                            id="closed",
                            case_number="CASE-CLOSED",
                            case_type="Reconciliation",
                            business_date="2026-10-01",
                            store_id="S1",
                            status="Closed",
                            investigation_status="Resolved",
                            evidence_completeness=100,
                        ),
                    ]
                )
                await db.flush()
                db.add_all(
                    [
                        DBException(
                            id="exception-active",
                            case_id="active",
                            exception_type="TIMING_DIFFERENCE",
                            exception_family="Payment",
                            source_system="Processor",
                            detection_origin="reconciliation",
                            detection_rule_id="timing",
                            exception_amount=0,
                            estimated_exposure=0,
                            severity="Normal",
                            confidence="High",
                            close_impact="No",
                        ),
                        DBException(
                            id="exception-closed",
                            case_id="closed",
                            exception_type="TIMING_DIFFERENCE",
                            exception_family="Payment",
                            source_system="Processor",
                            detection_origin="reconciliation",
                            detection_rule_id="timing",
                            exception_amount=0,
                            estimated_exposure=0,
                            severity="Normal",
                            confidence="High",
                            close_impact="No",
                        ),
                    ]
                )
                await db.flush()
                db.add_all(
                    [
                        EvidenceSnapshot(
                            id="active-evidence",
                            case_id="active",
                            exception_id="exception-active",
                            evidence_type="Processor settlement",
                            evidence_status="Complete",
                            source_system="Processor",
                            evidence_data={"source_record_ids": ["processor-1"]},
                            retrieved_at=utcnow(),
                        ),
                        EvidenceSnapshot(
                            id="closed-evidence",
                            case_id="closed",
                            exception_id="exception-closed",
                            evidence_type="Processor settlement",
                            evidence_status="Complete",
                            source_system="Processor",
                            evidence_data={"source_record_ids": ["processor-closed"]},
                            retrieved_at=utcnow(),
                        ),
                        Recommendation(
                            id="recommendation",
                            case_id="active",
                            investigation_id="investigation",
                            disposition_type="Timing",
                            action_class="Disposition Only",
                            expected_workflow="Review the settlement",
                            financial_impact=0,
                            confidence="Medium",
                            status="Proposed",
                        ),
                        Workflow(
                            id="workflow",
                            case_id="active",
                            recommendation_id="recommendation",
                            workflow_type="Timing",
                            state="Pending",
                            definition_version="1",
                            current_step="Finance review",
                        ),
                    ]
                )
                await db.commit()
                audit_events = []
                monkeypatch.setattr(
                    freshness,
                    "audit",
                    lambda *args, **kwargs: audit_events.append((args, kwargs)),
                )

                changed = await freshness.mark_case_evidence_stale(
                    db,
                    "S1",
                    "2026-10-01",
                    "ingest",
                    "POS/OMS source changed",
                )
                await db.flush()
                evidence = await db.get(EvidenceSnapshot, "active-evidence")
                case = await db.get(Case, "active")
                recommendation = await db.get(Recommendation, "recommendation")
                workflow = await db.get(Workflow, "workflow")

                assert changed == 1
                assert evidence.evidence_status == "Stale"
                assert evidence.evidence_data["source_records_stale"] is True
                assert evidence.evidence_data["stale_reason"] == "POS/OMS source changed"
                assert case.investigation_status == "Needs Review"
                assert case.evidence_completeness == 0
                assert case.status == "Open"
                assert recommendation.status == "Needs Review"
                assert workflow.state == "Cancelled"
                assert workflow.current_step.startswith("Cancelled: evidence changed")
                assert len(audit_events) == 1

                assert (
                    await freshness.mark_case_evidence_stale(
                        db,
                        "S1",
                        "2026-10-01",
                        "ingest",
                        "Later source changed",
                    )
                    == 0
                )
                await db.refresh(evidence)
                assert evidence.evidence_data["stale_reason"] == "POS/OMS source changed"
                closed_evidence = await db.get(EvidenceSnapshot, "closed-evidence")
                assert closed_evidence.evidence_status == "Complete"
                assert await db.scalar(select(Case.status).where(Case.id == "closed")) == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(run())
