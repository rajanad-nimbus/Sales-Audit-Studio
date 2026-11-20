"""Case evidence listing stays bounded while retaining stable page ordering."""

import asyncio
from datetime import timedelta

from apps.cases.evidence import case_evidence
from fastapi import Response
from models import Base, Case, EvidenceSnapshot, utcnow
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_case_evidence_is_paginated_with_total_headers():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = utcnow()
                db.add(
                    Case(
                        id="case-1",
                        case_number="CASE-1",
                        case_type="Test",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Open",
                    )
                )
                db.add_all(
                    [
                        EvidenceSnapshot(
                            id=f"evidence-{index}",
                            case_id="case-1",
                            exception_id="exception-1",
                            evidence_type="Source",
                            evidence_status="Stale" if index == 0 else "Complete",
                            source_system="POS",
                            evidence_data={
                                "source_record_ids": [f"source-{index}"],
                                **(
                                    {
                                        "source_records_stale": True,
                                        "stale_reason": "A late POS delivery changed the day",
                                        "stale_at": "2026-10-01T11:00:00Z",
                                    }
                                    if index == 0
                                    else {}
                                ),
                                **(
                                    {
                                        "findings": [
                                            {
                                                "cause": "Processor delay",
                                                "verdict": "supported",
                                                "observation": "Processor marked the refund pending.",
                                                "cited_ids": ["source-2"],
                                                "producer": "specialist:payment_settlement",
                                                "model": "test-model",
                                            }
                                        ]
                                    }
                                    if index == 2
                                    else {}
                                ),
                                **(
                                    {
                                        "source_details": [
                                            {
                                                "source_record_id": "match-1",
                                                "actor": "finance-reviewer",
                                                "rationale": "Reviewed against POS evidence.",
                                            }
                                        ]
                                    }
                                    if index == 2
                                    else {}
                                ),
                                **(
                                    {
                                        "reason": "Source record is incomplete.",
                                        "next_action": "Refresh the source record, then rerun validation.",
                                    }
                                    if index == 2
                                    else {}
                                ),
                            },
                            retrieved_at=now + timedelta(seconds=index),
                        )
                        for index in range(3)
                    ]
                )
                await db.commit()

                first_response = Response()
                first_page = await case_evidence(
                    "case-1",
                    db,
                    {"role": "finance", "store_scoped": False},
                    first_response,
                    skip=0,
                    limit=2,
                )
                second_response = Response()
                second_page = await case_evidence(
                    "case-1",
                    db,
                    {"role": "finance", "store_scoped": False},
                    second_response,
                    skip=2,
                    limit=2,
                )

                assert [row["id"] for row in first_page] == ["evidence-2", "evidence-1"]
                assert [row["id"] for row in second_page] == ["evidence-0"]
                assert first_page[0]["source_details"] == [
                    {
                        "source_record_id": "match-1",
                        "actor": "finance-reviewer",
                        "rationale": "Reviewed against POS evidence.",
                    }
                ]
                assert first_page[0]["findings"][0]["cause"] == "Processor delay"
                assert first_page[0]["reason"] == "Source record is incomplete."
                assert first_page[0]["next_action"] == (
                    "Refresh the source record, then rerun validation."
                )
                assert second_page[0]["status"] == "Stale"
                assert second_page[0]["stale_reason"] == "A late POS delivery changed the day"
                assert (
                    first_response.headers["X-Total-Count"]
                    == second_response.headers["X-Total-Count"]
                    == "3"
                )
                assert first_response.headers["X-Has-More"] == "true"
                assert second_response.headers["X-Has-More"] == "false"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_case_evidence_exposes_only_passed_corrected_detail_summary():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = utcnow()
                db.add(
                    Case(
                        id="case-summary",
                        case_number="CASE-SUMMARY",
                        case_type="Product not found",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="Closed",
                    )
                )
                db.add_all(
                    [
                        EvidenceSnapshot(
                            id="passed-review",
                            case_id="case-summary",
                            exception_id="exception-1",
                            evidence_type="Corrected detail recheck",
                            evidence_status="Complete",
                            source_system="Transaction Audit",
                            evidence_data={
                                "error_code": "SKU_NOT_FOUND",
                                "transactions_checked": 2,
                                "all_linked_transactions_passed": True,
                                "store_day_audit_version": 4,
                                "product_codes_checked": ["SKU-NEW", "SKU-2"],
                                "source_record_ids": ["source-1", "source-2"],
                                "rationale": "Finance verified the corrected Product against receipt evidence.",
                                "transaction_ids": ["tx-1", "tx-2"],
                            },
                            retrieved_at=now,
                        ),
                        EvidenceSnapshot(
                            id="failed-review",
                            case_id="case-summary",
                            exception_id="exception-2",
                            evidence_type="Corrected detail recheck",
                            evidence_status="Complete",
                            source_system="Transaction Audit",
                            evidence_data={
                                "transactions_checked": 1,
                                "all_linked_transactions_passed": False,
                            },
                            retrieved_at=now - timedelta(seconds=1),
                        ),
                        EvidenceSnapshot(
                            id="other-evidence",
                            case_id="case-summary",
                            exception_id="exception-3",
                            evidence_type="POS source record",
                            evidence_status="Complete",
                            source_system="POS",
                            evidence_data={
                                "transactions_checked": 1,
                                "all_linked_transactions_passed": True,
                            },
                            retrieved_at=now - timedelta(seconds=2),
                        ),
                    ]
                )
                await db.commit()

                rows = await case_evidence(
                    "case-summary",
                    db,
                    {"role": "finance", "store_scoped": False},
                    Response(),
                )

                assert rows[0]["recheck_summary"] == {
                    "all_linked_transactions_passed": True,
                    "transactions_checked": 2,
                    "error_code": "SKU_NOT_FOUND",
                    "store_day_audit_version": 4,
                    "product_codes_checked": ["SKU-2", "SKU-NEW"],
                }
                assert rows[0]["source_record_ids"] == ["source-1", "source-2"]
                assert rows[0]["reviewer_rationale"] == (
                    "Finance verified the corrected Product against receipt evidence."
                )
                assert rows[1]["recheck_summary"] is None
                assert rows[2]["recheck_summary"] is None
                assert rows[1]["reviewer_rationale"] is None
                assert rows[2]["reviewer_rationale"] is None
                assert "rationale" not in rows[0]["recheck_summary"]
                assert "transaction_ids" not in rows[0]["recheck_summary"]
        finally:
            await engine.dispose()

    asyncio.run(run())
