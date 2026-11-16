import asyncio

import pytest
from fastapi import HTTPException

from apps.controls.foundation.routes import ReferenceBody, create_reference, update_reference
from apps.totals.routes import (
    activate_definition,
    create_definition,
    impact_definition,
    submit_definition,
    update_definition,
)
from apps.totals.schemas import ActivationBody, TotalDefinitionBody
from model_base import utcnow
from models import (
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    FoundationReference,
    StoreDay,
    StoreDayClosureRequest,
    TransactionLine,
)
from models import (
    Exception as DBException,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


async def activate(db, definition_id: str) -> None:
    """Preview a draft, submit that preview, then have a second user approve it."""
    report = await impact_definition(definition_id, db, {"user": "finance"})
    body = ActivationBody(impact_fingerprint=report["fingerprint"])
    await submit_definition(definition_id, body, db, {"user": "finance"})
    await activate_definition(definition_id, body, db, {"user": "approver"})


def test_definition_invalidation_follows_effective_dates_and_supersedes_requests():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(
                            id="old", store_id="S1", business_date="2026-09-30", audit_version=1
                        ),
                        StoreDay(
                            id="new", store_id="S1", business_date="2026-10-01", audit_version=1
                        ),
                        StoreDayClosureRequest(
                            id="req",
                            store_day_id="new",
                            requested_by="reviewer",
                            evidence_basis="reviewed",
                        ),
                    ]
                )
                db.add(
                    Case(
                        id="case-new",
                        case_number="CASE-NEW",
                        case_type="Configured Total",
                        business_date="2026-10-01",
                        store_id="S1",
                        status="In Review",
                        investigation_status="Ready for Decision",
                        evidence_completeness=100,
                    )
                )
                await db.flush()
                db.add(
                    DBException(
                        id="exception-new",
                        case_id="case-new",
                        exception_type="CONFIGURED_RULE_VARIANCE",
                        exception_family="Totals",
                        source_system="Store Day",
                        detection_origin="rule",
                        detection_rule_id="total-rule",
                        exception_amount=1,
                        estimated_exposure=1,
                        severity="Normal",
                        confidence="High",
                        close_impact="No",
                    )
                )
                await db.flush()
                db.add(
                    EvidenceSnapshot(
                        id="evidence-new",
                        case_id="case-new",
                        exception_id="exception-new",
                        evidence_type="Configured total rule",
                        evidence_status="Complete",
                        source_system="Configured audit rule",
                        evidence_data={"source_record_ids": ["rule-1"]},
                        retrieved_at=utcnow(),
                    )
                )
                await db.commit()
                created = await create_definition(
                    TotalDefinitionBody(name="New", start_date="2026-10-01"),
                    db,
                    {"user": "finance"},
                )
                db.expire_all()
                # Saving a draft leaves the day and its closure request untouched.
                assert not (await db.get(StoreDay, "new")).totals_stale
                assert (await db.get(StoreDayClosureRequest, "req")).status == "Pending"
                await activate(db, created["id"])
                db.expire_all()
                assert not (await db.get(StoreDay, "old")).totals_stale
                assert (await db.get(StoreDay, "new")).totals_stale
                assert (await db.get(StoreDayClosureRequest, "req")).status == "Superseded"
                assert (await db.get(EvidenceSnapshot, "evidence-new")).evidence_status == "Stale"
                assert (await db.get(Case, "case-new")).investigation_status == "Needs Review"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_store_foundation_updates_must_use_the_erp_sync_batch():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            update_reference(
                "store",
                ReferenceBody(
                    category="Store",
                    code="S1",
                    name="Store",
                    attributes={"location_traits": ["North"]},
                ),
                {"user": "finance"},
            )
        )
    assert exc.value.status_code == 405
    assert "ERP-owned" in exc.value.detail


def test_product_foundation_creates_must_use_the_erp_sync_batch():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_reference(
                ReferenceBody(category="Item", code="MISSING", name="New product"),
                {"user": "finance.catalog"},
            )
        )
    assert exc.value.status_code == 405
    assert "ERP-owned" in exc.value.detail


def test_definition_revision_invalidates_days_from_old_and_new_date_ranges():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                created = await create_definition(
                    TotalDefinitionBody(
                        name="Seasonal", start_date="2026-10-01", end_date="2026-10-31"
                    ),
                    db,
                    {"user": "finance"},
                )
                await activate(db, created["id"])
                db.add_all(
                    [
                        StoreDay(
                            id="before", store_id="S1", business_date="2026-09-30", audit_version=1
                        ),
                        StoreDay(
                            id="old-range",
                            store_id="S1",
                            business_date="2026-10-15",
                            audit_version=1,
                        ),
                        StoreDay(
                            id="new-range",
                            store_id="S1",
                            business_date="2026-11-15",
                            audit_version=1,
                        ),
                    ]
                )
                await db.commit()

                revised = await update_definition(
                    created["id"],
                    TotalDefinitionBody(
                        name="Seasonal", start_date="2026-11-01", end_date="2026-11-30"
                    ),
                    db,
                    {"user": "finance"},
                )
                await activate(db, revised["id"])
                db.expire_all()
                assert not (await db.get(StoreDay, "before")).totals_stale
                assert (await db.get(StoreDay, "old-range")).totals_stale
                assert (await db.get(StoreDay, "new-range")).totals_stale
        finally:
            await engine.dispose()

    asyncio.run(run())
