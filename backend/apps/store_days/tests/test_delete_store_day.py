"""Sales audit Manage Store Audit: remove only an accidental, empty Store Day placeholder."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cash.models import ACHAdjustment, CashControl, CashDeposit
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.store_days.models import AuditTotal, StoreDay, StoreDayClosureRequest, VarianceExplanation
from apps.store_days.routes import DeleteStoreDayBody, delete_empty_store_day
from apps.store_days.tests.test_store_day_agent import run_with_db
from fastapi import HTTPException
from models import CanonicalTransaction
from sqlalchemy import select

STORE = "S1"
DAY = "2026-10-01"
IT = {"user": "it.operator", "role": "it"}


def body(*, reason="Accidental empty placeholder", confirmation=f"{STORE}/{DAY}"):
    return DeleteStoreDayBody(reason=reason, confirmation=confirmation)


def new_day(*, status="Open", audit_version=0):
    return StoreDay(
        id="day-1",
        store_id=STORE,
        business_date=DAY,
        status=status,
        audit_version=audit_version,
    )


def test_it_can_delete_an_empty_placeholder_and_the_reason_remains_audited():
    async def scenario(db):
        db.add(new_day())
        await db.flush()

        result = await delete_empty_store_day(STORE, DAY, body(), db, IT)

        assert result == {"deleted": True, "store_id": STORE, "business_date": DAY}
        assert await db.get(StoreDay, "day-1") is None
        event = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "STORE_DAY_DELETED",
                    AuditEvent.object_id == "day-1",
                )
            )
        ).scalar_one()
        assert event.actor == IT["user"]
        assert event.after_state["before"] == {
            "store_id": STORE,
            "business_date": DAY,
            "status": "Open",
        }
        assert event.after_state["deleted"] is True
        assert event.after_state["reason"] == "Accidental empty placeholder"

    run_with_db(scenario)


@pytest.mark.parametrize(
    ("user", "request_body", "status", "audit_version", "expected_status", "message"),
    [
        (
            {"user": "scoped.it", "role": "it", "store_scoped": True, "stores": [STORE]},
            body(),
            "Open",
            0,
            403,
            "full access",
        ),
        (IT, body(confirmation="S2/2026-10-01"), "Open", 0, 422, "confirmation"),
        (IT, body(reason=" "), "Open", 0, 422, "reason"),
        (IT, body(), "Closed", 0, 409, "unclosed Store Day"),
        (IT, body(), "Open", 1, 409, "calculated totals"),
    ],
    ids=["scoped-it-denied", "confirmation-mismatch", "blank-reason", "closed-day", "calculated-day"],
)
def test_deletion_rejects_unauthorized_or_ineligible_requests(
    user, request_body, status, audit_version, expected_status, message
):
    async def scenario(db):
        db.add(new_day(status=status, audit_version=audit_version))
        await db.flush()
        with pytest.raises(HTTPException) as raised:
            await delete_empty_store_day(STORE, DAY, request_body, db, user)
        assert raised.value.status_code == expected_status
        assert message in raised.value.detail
        assert await db.get(StoreDay, "day-1") is not None
        assert not (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "STORE_DAY_DELETED")
            )
        ).scalars().all()

    run_with_db(scenario)


@pytest.mark.parametrize(
    "blocker",
    [
        "transaction",
        "register-event",
        "case",
        "cash-control",
        "cash-deposit",
        "ach-adjustment",
        "source-control",
        "calculated-total",
        "closure-request",
        "variance-explanation",
    ],
)
def test_any_business_or_audit_record_blocks_store_day_deletion(blocker):
    async def scenario(db):
        day = new_day()
        db.add(day)
        await db.flush()
        now = datetime(2026, 10, 1, 12, tzinfo=UTC)

        if blocker == "transaction":
            db.add(
                CanonicalTransaction(
                    id="tx-1",
                    business_date=DAY,
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date=DAY,
                    transaction_type="Sale",
                    source_lineage="POS",
                    currency="USD",
                    signed_amount=Decimal("10.00"),
                    store_id=STORE,
                    channel_id="store",
                )
            )
        elif blocker == "register-event":
            db.add(
                RegisterEvent(
                    id="event-1",
                    source_record_id="source-event-1",
                    source_format="standard",
                    store_id=STORE,
                    business_date=DAY,
                    event_time=now,
                    event_type="NoSale",
                    transaction_number="1",
                )
            )
        elif blocker == "case":
            db.add(
                Case(
                    id="case-1",
                    case_number="ZA-20261001-1",
                    case_type="Audit",
                    business_date=DAY,
                    store_id=STORE,
                )
            )
        elif blocker == "cash-control":
            db.add(
                CashControl(
                    id="cash-1",
                    store_id=STORE,
                    business_date=DAY,
                    declared_by=IT["user"],
                )
            )
        elif blocker == "cash-deposit":
            db.add(
                CashDeposit(
                    id="deposit-1",
                    store_id=STORE,
                    business_date=DAY,
                    deposit_reference="DEP-1",
                    deposited_amount=Decimal("10.00"),
                    recorded_by=IT["user"],
                )
            )
        elif blocker == "ach-adjustment":
            db.add(
                ACHAdjustment(
                    id="ach-1",
                    record_type="Store",
                    store_id=STORE,
                    bank_id="BANK-1",
                    business_date=DAY,
                    adjustment_amount=Decimal("1.00"),
                    note="test",
                    created_by=IT["user"],
                )
            )
        elif blocker == "source-control":
            db.add(
                SourceRecord(
                    id="source-control-1",
                    source_system="POSControl",
                    source_version="1",
                    source_record_id="control-1",
                    delivery_id="delivery-1",
                    payload=json.dumps({"store_id": STORE, "business_date": DAY}).encode(),
                    payload_hash="a" * 64,
                    received_at=now,
                    source_event_time=now,
                    status="Processed",
                )
            )
        elif blocker in {"calculated-total", "variance-explanation"}:
            total = AuditTotal(
                id="total-1",
                store_day_id=day.id,
                audit_version=1,
                total_name="Sales",
                calculated_amount=Decimal("10.00"),
            )
            db.add(total)
            if blocker == "variance-explanation":
                db.add(
                    VarianceExplanation(
                        id="variance-1",
                        store_day_id=day.id,
                        audit_total_id=total.id,
                        audit_version=1,
                        total_name="Sales",
                        level="Store",
                        variance_amount=Decimal("1.00"),
                        outcome="Explained",
                        reason="test evidence",
                        explained_by=IT["user"],
                    )
                )
        elif blocker == "closure-request":
            db.add(
                StoreDayClosureRequest(
                    id="closure-1",
                    store_day_id=day.id,
                    requested_by=IT["user"],
                    evidence_basis="test evidence",
                )
            )
        await db.flush()

        with pytest.raises(HTTPException) as raised:
            await delete_empty_store_day(STORE, DAY, body(), db, IT)

        assert raised.value.status_code == 409
        assert "cannot be removed" in raised.value.detail
        assert await db.get(StoreDay, day.id) is not None
        assert not (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "STORE_DAY_DELETED")
            )
        ).scalars().all()

    run_with_db(scenario)
