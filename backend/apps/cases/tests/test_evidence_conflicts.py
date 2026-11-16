"""A case analyst resolves evidence disagreements without changing Store Day state."""

import asyncio

import pytest
from apps.cases.evidence import resolve_case_evidence_conflict
from apps.cases.models import EvidenceConflict
from apps.cases.schemas import EvidenceConflictResolve
from model_base import utcnow
from models import Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_resolve_conflict_restores_decision_readiness_without_reopening_close():
    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case-1",
                        case_number="CASE-1",
                        case_type="Reconciliation",
                        business_date="2026-12-01",
                        store_id="S1",
                        status="In Review",
                        investigation_status="Conflict",
                        evidence_completeness=100,
                    )
                )
                db.add(
                    EvidenceConflict(
                        id="conflict-1",
                        case_id="case-1",
                        investigation_id="investigation-1",
                        requirement="POS evidence",
                        conflict_type="human_agent",
                        cause="duplicate sale",
                        left_evidence={"verdict": "supported"},
                        right_evidence={"verdict": "contradicted"},
                        status="Open",
                        created_at=utcnow(),
                    )
                )
                await db.commit()
                result = await resolve_case_evidence_conflict(
                    "case-1",
                    "conflict-1",
                    EvidenceConflictResolve(side="left", rationale="The POS source record is authoritative."),
                    db,
                    {"user": "auditor.one", "role": "analyst"},
                )
                case = await db.get(Case, "case-1")
                assert result["status"] == "Resolved"
                assert case.investigation_status == "Ready for Decision"
                assert case.status == "In Review"
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_conflict_resolution_requires_a_reason():
    with pytest.raises(ValueError):
        EvidenceConflictResolve(side="left", rationale="too short")
