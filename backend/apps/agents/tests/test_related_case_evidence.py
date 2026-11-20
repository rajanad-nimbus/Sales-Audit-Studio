"""Investigation sees sibling findings only through exact scoped transaction lineage."""

import asyncio
from decimal import Decimal

from apps.agents.agent_tools import EvidenceTools
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cases.models import Exception as AuditException
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_related_case_evidence_uses_exact_shared_transactions_and_store_day_scope():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                cases = [
                    Case(
                        id="source-case",
                        case_number="CASE-001",
                        case_type="Missing Tender",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    ),
                    Case(
                        id="sibling-case",
                        case_number="CASE-002",
                        case_type="Unmatched Sale",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="In Review",
                    ),
                    Case(
                        id="same-day-only",
                        case_number="CASE-003",
                        case_type="Tax Mismatch",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    ),
                    Case(
                        id="other-store",
                        case_number="CASE-004",
                        case_type="Unmatched Sale",
                        business_date="2026-10-01",
                        store_id="S2",
                        status="Open",
                    ),
                ]
                db.add_all(cases)
                db.add_all(
                    [
                        AuditEvent(
                            id=f"event-{case.id}",
                            event_type="CASE_CREATED",
                            actor="reconciliation-engine",
                            object_type="Case",
                            object_id=case.id,
                            case_id=case.id,
                            action_description="Case linked to source transactions",
                            after_state={
                                "transaction_ids": (
                                    ["tx-1", "tx-2"]
                                    if case.id in {"source-case", "sibling-case"}
                                    else ["tx-3"]
                                    if case.id == "same-day-only"
                                    else ["tx-1"]
                                )
                            },
                        )
                        for case in cases
                    ]
                )
                db.add_all(
                    [
                        AuditException(
                            id=f"finding-sibling-{index:02d}",
                            case_id="sibling-case",
                            exception_type="UNMATCHED_SALE",
                            exception_family="Payment Reconciliation",
                            source_system="Processor",
                            detection_origin="rule",
                            detection_rule_id="unmatched-sale",
                            exception_amount=Decimal("10"),
                            estimated_exposure=Decimal("10"),
                            severity="Normal",
                            confidence="High",
                            close_impact="No",
                        )
                        for index in range(9)
                    ]
                    + [
                        AuditException(
                            id="finding-other-store",
                            case_id="other-store",
                            exception_type="UNMATCHED_SALE",
                            exception_family="Payment Reconciliation",
                            source_system="Processor",
                            detection_origin="rule",
                            detection_rule_id="unmatched-sale",
                            exception_amount=Decimal("10"),
                            estimated_exposure=Decimal("10"),
                            severity="Normal",
                            confidence="High",
                            close_impact="No",
                        ),
                    ]
                )
                await db.flush()

                tool = EvidenceTools(db, cases[0], {"list_related_cases"})
                result = await tool.call("list_related_cases", {})

                assert result["linked"] is True
                assert result["truncated"] is True
                assert len(result["items"]) == 1
                sibling = result["items"][0]
                assert sibling == {
                    "case_id": "sibling-case",
                    "case_number": "CASE-002",
                    "case_type": "Unmatched Sale",
                    "status": "In Review",
                    "shared_transaction_count": 2,
                    "findings": [
                        {
                            "id": f"finding-sibling-{index:02d}",
                            "type": "UNMATCHED_SALE",
                            "status": "Open",
                        }
                        for index in range(8)
                    ],
                    "findings_truncated": True,
                }
                assert "sibling-case" in tool.seen_ids
                assert "finding-sibling-00" in tool.seen_ids
                assert "finding-sibling-08" not in tool.seen_ids
                assert "finding-other-store" not in tool.seen_ids
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_related_case_evidence_reports_legacy_case_lineage_as_unavailable():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                case = Case(
                    id="legacy-case",
                    case_number="CASE-LEGACY",
                    case_type="Missing Tender",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Open",
                )
                db.add(case)
                await db.flush()

                result = await EvidenceTools(db, case, {"list_related_cases"}).call(
                    "list_related_cases", {}
                )

                assert result == {"linked": False, "items": [], "truncated": False}
        finally:
            await engine.dispose()

    asyncio.run(run())
