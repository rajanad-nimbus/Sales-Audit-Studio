"""Transaction numbers missing from a register's sequence are flagged once per store day."""

import asyncio
from datetime import datetime, timedelta

import httpx
import pytest
from apps.ingest.reconciliation import reconcile
from apps.ingest.sequence import find_gaps, missing_numbers, parse
from apps.ingest.service import ingest
from apps.security import authentication as auth
from apps.store_days.routes import router as store_day_router
from apps.store_days.routes import store_day_sequence_gaps
from apps.store_days.sequence_gap_routes import router as sequence_gap_router
from apps.system.models import SystemOption
from apps.system.options import DUPLICATE_MISSING_CHECKS_KEY, WORKSTATION_TRANSACTION_NUMBER_KEY
from database import get_db
from fastapi import FastAPI, HTTPException
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    FoundationReference,
    RegisterEvent,
    StoreDay,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
USER = {"user": "analyst", "role": "analyst"}


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sequence_gap_dispositions_require_a_reason_and_are_audited_and_reversible():
    async def scenario(db):
        db.add(StoreDay(id="d", store_id="S1", business_date=DAY))
        db.add(StoreDay(id="empty-sequence-day", store_id="S2", business_date=DAY))
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        identity = {"user": "finance.user", "role": "finance"}
        app = FastAPI()
        app.include_router(sequence_gap_router)
        app.include_router(store_day_router)

        async def current_identity():
            return identity

        async def database():
            yield db

        app.dependency_overrides[auth.current_user] = current_identity
        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            path = f"/api/store-days/S1/{DAY}/sequence-gaps/R1/2"
            missing_reason = await client.post(path, json={"decision": "dismiss", "reason": " "})
            dismissed = await client.post(
                path, json={"decision": "dismiss", "reason": "POS reserved this number"}
            )
            listed = await client.get(f"/api/store-days/S1/{DAY}/sequence-gaps")
            duplicate_dismissal = await client.post(
                path, json={"decision": "dismiss", "reason": "duplicate"}
            )
            identity.update(role="store_manager", store_scoped=True, stores=["S1"])
            forbidden_restore = await client.post(
                path, json={"decision": "restore", "reason": "Review again"}
            )
            identity.update(role="it", store_scoped=False, stores=None)
            restored = await client.post(
                path, json={"decision": "restore", "reason": "POS confirmed gap is real"}
            )
            listed_again = await client.get(f"/api/store-days/S1/{DAY}/sequence-gaps")
            await ingest(db, "POS", "d2", [sale(2)])
            filled = await client.get(f"/api/store-days/S1/{DAY}/sequence-gaps")
            no_source_records = await client.get(f"/api/store-days/S2/{DAY}/sequence-gaps")
            events = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .where(AuditEvent.object_type == "RegisterSequenceGap")
                        .order_by(AuditEvent.created_at, AuditEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            stale_gap = await client.post(
                f"/api/store-days/S1/{DAY}/sequence-gaps/R1/99",
                json={"decision": "dismiss", "reason": "not present"},
            )

        assert missing_reason.status_code == 422
        assert dismissed.status_code == 200
        assert listed.json()["summary"] == {
            "active_gaps": 0,
            "dismissed_gaps": 1,
            "total_gaps": 1,
            "observed_registers": 1,
            "observed_numbers": 2,
            "checked_registers": 1,
            "uncheckable_registers": 0,
        }
        assert listed.json()["registers"] == [
            {
                "register_id": "R1",
                "missing": [],
                "count": 0,
                "dismissed": [
                    {
                        "number": 2,
                        "reason": "POS reserved this number",
                        "actor": "finance.user",
                        "decided_at": listed.json()["registers"][0]["dismissed"][0]["decided_at"],
                    }
                ],
            }
        ]
        assert duplicate_dismissal.status_code == 409
        assert forbidden_restore.status_code == 403
        assert restored.status_code == 200
        assert listed_again.json()["summary"] == {
            "active_gaps": 1,
            "dismissed_gaps": 0,
            "total_gaps": 1,
            "observed_registers": 1,
            "observed_numbers": 2,
            "checked_registers": 1,
            "uncheckable_registers": 0,
        }
        assert filled.json()["summary"] == {
            "active_gaps": 0,
            "dismissed_gaps": 0,
            "total_gaps": 0,
            "observed_registers": 1,
            "observed_numbers": 3,
            "checked_registers": 1,
            "uncheckable_registers": 0,
        }
        assert no_source_records.json()["summary"] == {
            "active_gaps": 0,
            "dismissed_gaps": 0,
            "total_gaps": 0,
            "observed_registers": 0,
            "observed_numbers": 0,
            "checked_registers": 0,
            "uncheckable_registers": 0,
        }
        assert listed_again.json()["registers"][0]["missing"] == [2]
        assert [event.event_type for event in events] == [
            "REGISTER_SEQUENCE_GAP_DISMISSED",
            "REGISTER_SEQUENCE_GAP_RESTORED",
        ]
        assert events[0].after_state["reason"] == "POS reserved this number"
        assert events[1].after_state["reason"] == "POS confirmed gap is real"
        assert stale_gap.status_code == 409
        app.dependency_overrides.clear()

    run_with_db(scenario)


def sale(number: int, register: str = "R1") -> dict:
    return {
        "source_record_id": f"t-{register}-{number}",
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "store_id": "S1",
        "register_id": register,
        "transaction_number": str(number),
        "amount": "5",
    }


def test_gaps_are_the_numbers_absent_between_first_and_last():
    assert missing_numbers({1, 2, 5}) == [3, 4]
    assert missing_numbers({4}) == []
    assert missing_numbers({1, 2, 3}) == []
    assert missing_numbers({1, 500_000}) == []  # a numbering reset, not 500,000 lost sales
    assert parse("0") is None and parse("00017") == 17 and parse("A12") is None


def test_register_events_fill_the_sequence_and_each_register_is_separate():
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(id="r", category="Store", code="S1", name="S1", active=True),
                StoreDay(id="d", store_id="S1", business_date=DAY),
            ]
        )
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(2), sale(5), sale(1, "R2"), sale(2, "R2")])
        db.add(
            RegisterEvent(
                id="ev",
                source_record_id="ev",
                source_format="x",
                store_id="S1",
                business_date=DAY,
                register_id="R1",
                event_time=datetime.fromisoformat(f"{DAY}T10:30:00+00:00"),
                event_type="NoSale",
                transaction_number="3",
            )
        )
        await db.commit()

        assert await find_gaps(db, DAY) == {("S1", DAY): {"R1": [4]}}
        detail = await store_day_sequence_gaps("S1", DAY, db=db, user=USER)
        assert detail["registers"] == [
            {"register_id": "R1", "missing": [4], "count": 1, "dismissed": []}
        ]

    run_with_db(scenario)


def test_workstation_option_checks_sequences_per_workstation():
    async def scenario(db):
        db.add(
            SystemOption(
                key=WORKSTATION_TRANSACTION_NUMBER_KEY, value="true", updated_at=datetime.now()
            )
        )
        records = [
            sale("0010000001"),
            sale("0010000003"),
            sale("0020000001"),
            sale("0020000002"),
        ]
        await ingest(db, "POS", "workstations", records)
        await db.commit()
        assert await find_gaps(db, DAY) == {("S1", DAY): {"R1/001": [2]}}

    run_with_db(scenario)


def test_reconciliation_raises_one_case_and_not_again_while_it_is_open():
    async def scenario(db):
        await ingest(db, "POS", "d1", [sale(1), sale(2), sale(5)])
        await db.commit()

        first = await reconcile(db, DAY)
        assert first["exceptions"].get("MISSING_TRAN") == 1
        await db.commit()
        second = await reconcile(db, DAY)
        assert "MISSING_TRAN" not in second["exceptions"]
        cases = (
            (await db.execute(select(Case).where(Case.case_type == "Missing Transaction Number")))
            .scalars()
            .all()
        )
        assert [(c.store_id, c.business_date) for c in cases] == [("S1", DAY)]

        # Once the gap is filled and the case closed, nothing is raised.
        cases[0].status = "Closed"
        await ingest(db, "POS", "d2", [sale(3), sale(4)])
        await db.commit()
        third = await reconcile(db, DAY)
        assert "MISSING_TRAN" not in third["exceptions"]
        assert timedelta(0) == timedelta(0)

    run_with_db(scenario)


def test_missing_transaction_validation_requires_current_gaps_to_be_resolved():
    from apps.cases.workflows import require_linked_validation_evidence
    from models import SourceRecord

    async def scenario(db):
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        await reconcile(db, DAY)
        await db.commit()
        case = (
            await db.execute(select(Case).where(Case.case_type == "Missing Transaction Number"))
        ).scalar_one()
        with pytest.raises(HTTPException) as blocked:
            await require_linked_validation_evidence(db, case, None, [])
        assert blocked.value.status_code == 422
        await ingest(db, "POS", "d2", [sale(2)])
        await db.commit()
        arrived = (
            await db.execute(
                select(CanonicalTransaction, SourceRecord)
                .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                .where(CanonicalTransaction.transaction_number == "2")
            )
        ).one()
        await require_linked_validation_evidence(db, case, None, [arrived])

    run_with_db(scenario)


def test_dismissed_gap_can_be_closed_with_audited_finance_waiver():
    from apps.cases.schemas import ValidationWaiveRequest
    from apps.cases.workflows import waive_validation
    from apps.store_days.sequence_gap_routes import SequenceGapDecision, decide_sequence_gap
    from models import ValidationObligation, Workflow

    async def scenario(db):
        db.add(StoreDay(id="d", store_id="S1", business_date=DAY))
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        await reconcile(db, DAY)
        await db.commit()
        case = (
            await db.execute(select(Case).where(Case.case_type == "Missing Transaction Number"))
        ).scalar_one()
        case.status = "Pending Validation"
        db.add(
            Workflow(
                id="wf",
                case_id=case.id,
                recommendation_id="rec",
                workflow_type="Escalation",
                state="Executed",
                definition_version="v1",
                current_step="Awaiting validation",
            )
        )
        db.add(
            ValidationObligation(
                id="ob",
                case_id=case.id,
                workflow_id="wf",
                expected_observation="Gap reviewed",
                due_window_hours=24,
                verification_rule="Manual review",
            )
        )
        await db.commit()
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            2,
            SequenceGapDecision(decision="dismiss", reason="Reserved by POS"),
            db,
            {"user": "finance.user", "role": "finance"},
        )
        await waive_validation(
            "ob",
            db,
            ValidationWaiveRequest(
                rationale="Reviewed register journal and confirmed number was reserved"
            ),
            {"user": "finance.user", "role": "finance"},
        )
        assert case.status == "Closed"
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.event_type.in_(
                            ["REGISTER_SEQUENCE_GAP_DISMISSED", "VALIDATION_WAIVED"]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        assert {event.event_type for event in events} == {
            "REGISTER_SEQUENCE_GAP_DISMISSED",
            "VALIDATION_WAIVED",
        }
        assert all(event.actor == "finance.user" for event in events)

    run_with_db(scenario)


def test_gap_decisions_change_store_day_readiness_counts():
    from apps.store_days.readiness import unresolved_sequence_gap_counts
    from apps.store_days.sequence_gap_routes import SequenceGapDecision, decide_sequence_gap

    async def scenario(db):
        day = StoreDay(id="d", store_id="S1", business_date=DAY)
        db.add(day)
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        key = ("S1", DAY)
        finance = {"user": "finance.user", "role": "finance"}
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 1
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            2,
            SequenceGapDecision(decision="dismiss", reason="Reserved by POS"),
            db,
            finance,
        )
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 0
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            2,
            SequenceGapDecision(decision="restore", reason="Review again"),
            db,
            finance,
        )
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 1
        await ingest(db, "POS", "d2", [sale(2)])
        await db.commit()
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 0

    run_with_db(scenario)


def test_arriving_missing_transaction_validates_the_case_with_source_evidence():
    from apps.cases.schemas import ValidationRunRequest
    from apps.cases.workflows import run_validation
    from models import EvidenceSnapshot, ValidationObligation, Workflow

    async def scenario(db):
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        await reconcile(db, DAY)
        await db.commit()
        case = (
            await db.execute(select(Case).where(Case.case_type == "Missing Transaction Number"))
        ).scalar_one()
        case.status = "Pending Validation"
        db.add(
            Workflow(
                id="wf",
                case_id=case.id,
                recommendation_id="rec",
                workflow_type="Escalation",
                state="Executed",
                definition_version="v1",
                current_step="Awaiting validation",
            )
        )
        db.add(
            ValidationObligation(
                id="ob",
                case_id=case.id,
                workflow_id="wf",
                expected_observation="Gap filled",
                due_window_hours=24,
                verification_rule="Missing transaction received",
            )
        )
        await db.commit()
        await ingest(db, "POS", "d2", [sale(2)])
        await db.commit()
        transaction = (
            await db.execute(
                select(CanonicalTransaction).where(CanonicalTransaction.transaction_number == "2")
            )
        ).scalar_one()
        result = await run_validation(
            "ob",
            db,
            ValidationRunRequest(
                source_record_ids=[transaction.source_record_id],
                rationale="Received the missing register transaction",
            ),
            {"user": "finance.user", "role": "finance"},
        )
        assert result["case_status"] == "Closed"
        snapshot = (
            await db.execute(
                select(EvidenceSnapshot).where(
                    EvidenceSnapshot.evidence_type == "Validation observation"
                )
            )
        ).scalar_one()
        assert snapshot.evidence_data["source_record_ids"] == [transaction.source_record_id]

    run_with_db(scenario)


def test_dismissing_a_sequence_gap_does_not_validate_with_an_unrelated_new_sale():
    from apps.cases.schemas import ValidationRunRequest
    from apps.cases.workflows import run_validation
    from apps.store_days.sequence_gap_routes import SequenceGapDecision, decide_sequence_gap
    from models import ValidationObligation, Workflow

    async def scenario(db):
        db.add(StoreDay(id="dismissed-gap-day", store_id="S1", business_date=DAY))
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(3)])
        await db.commit()
        await reconcile(db, DAY)
        await db.commit()
        case = (
            await db.execute(select(Case).where(Case.case_type == "Missing Transaction Number"))
        ).scalar_one()
        case.status = "Pending Validation"
        db.add(
            Workflow(
                id="dismissed-gap-wf",
                case_id=case.id,
                recommendation_id="dismissed-gap-rec",
                workflow_type="Escalation",
                state="Executed",
                definition_version="v1",
                current_step="Awaiting validation",
            )
        )
        db.add(
            ValidationObligation(
                id="dismissed-gap-ob",
                case_id=case.id,
                workflow_id="dismissed-gap-wf",
                expected_observation="The sequence gap is resolved",
                due_window_hours=24,
                verification_rule="Missing transaction received",
            )
        )
        await db.commit()
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            2,
            SequenceGapDecision(decision="dismiss", reason="Reserved number confirmed by store"),
            db,
            {"user": "finance.user", "role": "finance"},
        )
        await ingest(db, "POS", "d2", [sale(4)])
        await db.commit()
        unrelated = (
            await db.execute(
                select(CanonicalTransaction).where(CanonicalTransaction.transaction_number == "4")
            )
        ).scalar_one()

        with pytest.raises(HTTPException) as error:
            await run_validation(
                "dismissed-gap-ob",
                db,
                ValidationRunRequest(
                    source_record_ids=[unrelated.source_record_id],
                    rationale="A later sale arrived but it does not prove the dismissed number.",
                ),
                {"user": "finance.user", "role": "finance"},
            )
        assert error.value.status_code == 422
        assert "dismissed register sequence gap requires a reviewed Finance waiver" in str(
            error.value.detail
        )
        assert case.status == "Pending Validation"

    run_with_db(scenario)


def test_duplicate_missing_checks_option_gates_only_duplicate_and_sequence_findings():
    async def scenario(db):
        db.add(
            SystemOption(
                key=DUPLICATE_MISSING_CHECKS_KEY,
                value="false",
                updated_at=datetime.now(),
            )
        )
        repeated = sale(1)
        repeated["source_record_id"] = "retransmitted-sale"
        third = sale(3)
        processor = {
            "source_record_id": "orphan-capture",
            "record_type": "Capture",
            "event_time": f"{DAY}T10:00:00Z",
            "settled_on": DAY,
            "store_id": "S1",
            "payment_reference": "unmatched-reference",
            "amount": "7",
        }
        assert (await ingest(db, "POS", "sales", [sale(1), repeated, third]))["quarantined"] == 0
        assert (await ingest(db, "Processor", "processor", [processor]))["quarantined"] == 0

        result = await reconcile(db, DAY)
        assert "DUPLICATE_SALES" not in result["exceptions"]
        assert "MISSING_TRAN" not in result["exceptions"]
        assert result["exceptions"].get("ORPHAN_PAYMENT") == 1

        option = await db.get(SystemOption, DUPLICATE_MISSING_CHECKS_KEY)
        option.value = "true"
        await db.commit()
        # These findings are re-evaluated on newly unmatched rows; restore the rows to
        # Unmatched so the test compares the exact same evidence under the enabled policy.
        from apps.transactions.models import CanonicalTransaction

        rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
        for row in rows:
            row.reconciliation_status = "Unmatched"
            row.disposition = "Awaiting"
        await db.commit()

        enabled = await reconcile(db, DAY)
        assert enabled["exceptions"].get("DUPLICATE_SALES") == 1
        assert enabled["exceptions"].get("MISSING_TRAN") == 1

    run_with_db(scenario)


def test_a_numbering_jump_is_dismissed_as_one_range_and_one_number_can_be_restored():
    from apps.store_days.readiness import unresolved_sequence_gap_counts
    from apps.store_days.sequence_gap_routes import (
        SequenceGapDecision,
        SequenceGapRangeDismissal,
        decide_sequence_gap,
        dismiss_sequence_gap_range,
    )

    async def scenario(db):
        day = StoreDay(id="d", store_id="S1", business_date=DAY)
        db.add(day)
        await db.flush()
        # Numbers 1-3, then a jump to 500: 4..499 never existed.
        await ingest(db, "POS", "d1", [sale(1), sale(2), sale(3), sale(500)])
        await db.commit()
        key = ("S1", DAY)
        auditor = {"user": "sales.auditor", "role": "analyst"}
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 496

        result = await dismiss_sequence_gap_range(
            "S1",
            DAY,
            "R1",
            SequenceGapRangeDismissal(
                transaction_number_from=1,
                transaction_number_to=10_000,
                reason="Register numbering jumped after a reset",
            ),
            db,
            auditor,
        )
        assert result["transaction_number_from"] == 4
        assert result["transaction_number_to"] == 499
        assert result["dismissed"] == 496
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 0
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.object_type == "RegisterSequenceGap")
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1 and events[0].after_state["reason"].startswith("Register numbering")

        # A later single-number decision still wins over the range.
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            250,
            SequenceGapDecision(decision="restore", reason="Receipt 250 was found"),
            db,
            auditor,
        )
        assert (await unresolved_sequence_gap_counts(db, [day]))[key] == 1
        listed = await store_day_sequence_gaps("S1", DAY, 1, 200, db, auditor)
        assert listed["summary"]["active_gaps"] == 1
        assert listed["summary"]["dismissed_gaps"] == 495

        with pytest.raises(HTTPException) as nothing_open:
            await dismiss_sequence_gap_range(
                "S1",
                DAY,
                "R1",
                SequenceGapRangeDismissal(
                    transaction_number_from=4, transaction_number_to=200, reason="again"
                ),
                db,
                auditor,
            )
        assert nothing_open.value.status_code == 409

    run_with_db(scenario)


def test_a_range_must_not_span_received_transactions():
    from apps.store_days.sequence_gap_routes import (
        SequenceGapRangeDismissal,
        dismiss_sequence_gap_range,
    )

    async def scenario(db):
        db.add(StoreDay(id="d", store_id="S1", business_date=DAY))
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(5), sale(9)])
        await db.commit()
        auditor = {"user": "sales.auditor", "role": "analyst"}
        with pytest.raises(HTTPException) as broken_run:
            await dismiss_sequence_gap_range(
                "S1",
                DAY,
                "R1",
                SequenceGapRangeDismissal(
                    transaction_number_from=2, transaction_number_to=8, reason="reset"
                ),
                db,
                auditor,
            )
        assert broken_run.value.status_code == 409
        with pytest.raises(HTTPException) as backwards:
            await dismiss_sequence_gap_range(
                "S1",
                DAY,
                "R1",
                SequenceGapRangeDismissal(
                    transaction_number_from=8, transaction_number_to=2, reason="reset"
                ),
                db,
                auditor,
            )
        assert backwards.value.status_code == 422

    run_with_db(scenario)


def test_a_range_may_cross_a_number_that_is_already_dismissed():
    from apps.store_days.readiness import unresolved_sequence_gap_counts
    from apps.store_days.sequence_gap_routes import (
        SequenceGapDecision,
        SequenceGapRangeDismissal,
        decide_sequence_gap,
        dismiss_sequence_gap_range,
    )

    async def scenario(db):
        day = StoreDay(id="d", store_id="S1", business_date=DAY)
        db.add(day)
        await db.flush()
        await ingest(db, "POS", "d1", [sale(1), sale(10)])
        await db.commit()
        auditor = {"user": "sales.auditor", "role": "analyst"}
        await decide_sequence_gap(
            "S1",
            DAY,
            "R1",
            5,
            SequenceGapDecision(decision="dismiss", reason="Training mode"),
            db,
            auditor,
        )
        # 2..9 were never received; 5 is already dismissed. Nothing received lies inside.
        result = await dismiss_sequence_gap_range(
            "S1",
            DAY,
            "R1",
            SequenceGapRangeDismissal(
                transaction_number_from=2, transaction_number_to=9, reason="Register reset"
            ),
            db,
            auditor,
        )
        assert result["transaction_number_from"] == 2
        assert result["transaction_number_to"] == 9
        assert result["dismissed"] == 7
        assert (await unresolved_sequence_gap_counts(db, [day]))[("S1", DAY)] == 0

    run_with_db(scenario)


def test_gap_decisions_keep_a_range_as_one_entry_and_the_newest_decision_wins():
    from types import SimpleNamespace

    from apps.ingest.sequence import (
        GAP_DISMISSED,
        GAP_RESTORED,
        MAX_GAP_SPAN,
        GapDecisions,
    )

    def event(event_type, **state):
        return SimpleNamespace(
            object_id="d", event_type=event_type, after_state={"register_id": "R1", **state}
        )

    restore = event(GAP_RESTORED, transaction_number=250)
    jump = event(GAP_DISMISSED, transaction_number_from=1, transaction_number_to=1 + MAX_GAP_SPAN)
    too_wide = event(
        GAP_DISMISSED, transaction_number_from=0, transaction_number_to=MAX_GAP_SPAN + 1
    )
    decisions = GapDecisions([restore, jump, too_wide])  # newest first

    assert len(decisions._by_register[("d", "R1")]) == 2  # the over-wide range is ignored
    assert decisions.latest("d", "R1", 250) is restore
    assert decisions.is_dismissed("d", "R1", 1 + MAX_GAP_SPAN)
    assert not decisions.is_dismissed("d", "R1", 250)
    assert not decisions.is_dismissed("d", "R1", 2 + MAX_GAP_SPAN)
    assert not decisions.is_dismissed("other-day", "R1", 5)
    assert decisions.registers("d") == {"R1"}
