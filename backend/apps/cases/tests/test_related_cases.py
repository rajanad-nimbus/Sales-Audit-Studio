"""Related-case links use exact, complete transaction lineage only."""

import asyncio
from decimal import Decimal

from apps.cases.lineage_routes import related_cases
from models import AuditEvent, Base, Case
from models import Exception as AuditException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_related_cases_show_separate_findings_for_the_same_transaction():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                cases = [
                    Case(
                        id="missing-tender",
                        case_number="CASE-001",
                        case_type="Missing Tender",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    ),
                    Case(
                        id="unmatched-sale",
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
                            action_description="Created from a transaction finding",
                            after_state={
                                "transaction_ids": [
                                    "tx-1" if case.id != "same-day-only" else "tx-2"
                                ]
                            },
                        )
                        for case in cases
                    ]
                )
                db.add_all(
                    [
                        AuditException(
                            id="exception-tender",
                            case_id="missing-tender",
                            exception_type="TENDER_MISSING",
                            exception_family="Transaction Audit",
                            source_system="POS",
                            detection_origin="rule",
                            detection_rule_id="tender-missing",
                            exception_amount=Decimal("10"),
                            estimated_exposure=Decimal("10"),
                            severity="Normal",
                            confidence="High",
                            close_impact="No",
                        ),
                        AuditException(
                            id="exception-payment",
                            case_id="unmatched-sale",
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

                result = await related_cases(
                    "missing-tender", db, {"user": "sales.auditor", "role": "analyst"}
                )

                assert result == {
                    "case_id": "missing-tender",
                    "linked": True,
                    "items": [
                        {
                            "case_id": "unmatched-sale",
                            "case_number": "CASE-002",
                            "case_type": "Unmatched Sale",
                            "status": "In Review",
                            "shared_transaction_count": 1,
                            "exception_types": ["UNMATCHED_SALE"],
                        }
                    ],
                    "has_more": False,
                    "next_cursor": None,
                }
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_related_cases_page_by_stable_case_number_and_id_cursor():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                cases = [
                    Case(
                        id=f"case-{index}",
                        case_number=f"CASE-{index:03d}",
                        case_type="Balancing Variance",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    )
                    for index in range(4)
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
                            action_description="Created from a transaction finding",
                            after_state={"transaction_ids": ["shared-tx"]},
                        )
                        for case in cases
                    ]
                )
                await db.flush()

                first = await related_cases(
                    "case-0", db, {"user": "sales.auditor", "role": "analyst"}, limit=1
                )
                second = await related_cases(
                    "case-0",
                    db,
                    {"user": "sales.auditor", "role": "analyst"},
                    limit=1,
                    cursor_case_number=first["next_cursor"]["case_number"],
                    cursor_case_id=first["next_cursor"]["case_id"],
                )
                final = await related_cases(
                    "case-0",
                    db,
                    {"user": "sales.auditor", "role": "analyst"},
                    limit=1,
                    cursor_case_number=second["next_cursor"]["case_number"],
                    cursor_case_id=second["next_cursor"]["case_id"],
                )

                assert [item["case_id"] for item in first["items"]] == ["case-1"]
                assert first["has_more"] is True
                assert first["next_cursor"] == {"case_number": "CASE-001", "case_id": "case-1"}
                assert [item["case_id"] for item in second["items"]] == ["case-2"]
                assert second["has_more"] is True
                assert second["next_cursor"] == {"case_number": "CASE-002", "case_id": "case-2"}
                assert [item["case_id"] for item in final["items"]] == ["case-3"]
                assert final["has_more"] is False
                assert final["next_cursor"] is None
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_related_cases_do_not_invent_links_for_legacy_or_same_day_cases():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="legacy",
                        case_number="CASE-LEGACY",
                        case_type="Missing Tender",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    )
                )
                await db.flush()

                result = await related_cases(
                    "legacy", db, {"user": "sales.auditor", "role": "analyst"}
                )

                assert result == {
                    "case_id": "legacy",
                    "linked": False,
                    "items": [],
                    "has_more": False,
                    "next_cursor": None,
                }
        finally:
            await engine.dispose()

    asyncio.run(run())
