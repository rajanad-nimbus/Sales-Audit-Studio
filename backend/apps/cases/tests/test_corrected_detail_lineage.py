"""A Finance review must not treat incomplete lineage as a clean result."""

import asyncio

import pytest
from apps.cases import corrected_detail_review
from apps.cases.corrected_detail_review import DetailReview, review_corrected_detail
from fastapi import HTTPException
from models import AuditEvent, Base, Case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.mark.parametrize("state", [None, [], "bad", {"transaction_ids": "bad"}, {"transaction_ids": [None]}, {"transaction_ids": ["missing"]}])
def test_incomplete_or_malformed_lineage_cannot_close_case(state):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(Case(id="case", case_number="C1", case_type="Unknown Item", store_id="S1", business_date="2026-10-01"))
                await db.flush()
                db.add(AuditEvent(id="event", event_type="CASE_CREATED", actor="test", object_type="Case", object_id="case", case_id="case", action_description="Created", after_state=state))
                await db.commit()
                with pytest.raises(HTTPException) as error:
                    await review_corrected_detail("case", DetailReview(rationale="Reviewed source record"), db, {"user": "finance", "role": "finance"})
                assert error.value.status_code == 409
                assert (await db.get(Case, "case")).status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_corrected_detail_review_holds_shared_configuration_lock_before_reconciliation_lock(
    monkeypatch,
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        lock_calls = []
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="case",
                        case_number="C1",
                        case_type="Unknown Product",
                        store_id="S1",
                        business_date="2026-10-01",
                    )
                )
                await db.flush()
                db.add(
                    AuditEvent(
                        id="event",
                        event_type="CASE_CREATED",
                        actor="test",
                        object_type="Case",
                        object_id="case",
                        case_id="case",
                        action_description="Created",
                        after_state={"transaction_ids": []},
                    )
                )
                await db.commit()

                async def configuration_lock(_db, *, exclusive=False):
                    lock_calls.append(("configuration", exclusive))

                async def reconciliation_lock(_db):
                    lock_calls.append(("reconciliation", None))

                monkeypatch.setattr(
                    corrected_detail_review, "lock_configuration", configuration_lock
                )
                monkeypatch.setattr(
                    corrected_detail_review, "lock_reconciliation", reconciliation_lock
                )

                with pytest.raises(HTTPException, match="lineage is incomplete"):
                    await review_corrected_detail(
                        "case",
                        DetailReview(rationale="Review corrected transaction detail"),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                assert lock_calls == [("configuration", False), ("reconciliation", None)]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_missing_creation_lineage_is_not_hidden_by_a_later_link():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(Case(id="case", case_number="C1", case_type="Unknown Item", store_id="S1", business_date="2026-10-01"))
                await db.flush()
                for event_id, event_type, state in (("created", "CASE_CREATED", {}), ("updated", "CASE_UPDATED", {"transaction_ids": ["tx"]})):
                    db.add(AuditEvent(id=event_id, event_type=event_type, actor="reconciliation-engine", object_type="Case", object_id="case", case_id="case", action_description="Finding", after_state=state))
                await db.commit()
                with pytest.raises(HTTPException, match="lineage is incomplete"):
                    await review_corrected_detail("case", DetailReview(rationale="Reviewed source record"), db, {"user": "finance", "role": "finance"})
                assert (await db.get(Case, "case")).status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_follow_up_cannot_close_if_parent_gained_an_unlinked_transaction():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for case_id in ("parent", "child"):
                    db.add(Case(id=case_id, case_number=case_id, case_type="Unknown Item", store_id="S1", business_date="2026-10-01"))
                await db.flush()
                for event_id, case_id, event_type, state in (
                    ("p1", "parent", "CASE_CREATED", {"transaction_ids": ["tx1"]}),
                    ("p2", "parent", "CASE_UPDATED", {"transaction_ids": ["tx2"]}),
                    ("c1", "child", "CASE_CREATED", {"parent_case_id": "parent", "transaction_ids": ["tx1"]}),
                ):
                    db.add(AuditEvent(id=event_id, event_type=event_type, actor="test", object_type="Case", object_id=case_id, case_id=case_id, action_description="Finding", after_state=state))
                await db.commit()
                with pytest.raises(HTTPException, match="parent lineage changed"):
                    await review_corrected_detail("child", DetailReview(rationale="Reviewed source record"), db, {"user": "finance", "role": "finance"})
                assert (await db.get(Case, "child")).status == "Open"
        finally:
            await engine.dispose()

    asyncio.run(run())
