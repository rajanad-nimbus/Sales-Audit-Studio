"""A store day ends when its POS sends Day Close, or, for a store whose POS cannot, at its configured cutoff."""

from datetime import UTC, datetime

import pytest
from apps.ingest import pos_cutoffs
from apps.ingest.pos_cutoff_routes import (
    PosCutoffBody,
    list_pos_cutoffs,
    remove_pos_cutoff,
    router,
    set_pos_cutoff,
)
from apps.store_days.readiness import INCOMPLETE, source_day_boundary_ready, with_day_close
from apps.store_days.tests.test_store_day_agent import run_with_db
from fastapi import HTTPException
from models import AuditEvent, FoundationReference
from sqlalchemy import select

SHOPIFY_PAST_CUTOFF = {
    "enabled": True,
    "store_day_cutoff_time": "23:59",
    "store_day_cutoff_timezone": "UTC",
}
CUTOFF = {"cutoff_time": "06:00", "cutoff_day": "next", "cutoff_timezone": "America/New_York"}
ADMIN = {"user": "admin@example.test", "role": "admin"}


def boundary(day_close, *, require_day_close=True, now=datetime(2026, 12, 8, 12, tzinfo=UTC)):
    ingest = {"transactions": 1, "shopify_transactions": 1, "shopify_day_total": True}
    return source_day_boundary_ready(
        {**ingest, "day_close": day_close},
        source_settings_by_name={
            "POS": {"require_day_close": require_day_close},
            "Shopify": SHOPIFY_PAST_CUTOFF,
        },
        business_date="2026-12-07",
        now=now,
    )


def test_a_pos_control_without_any_pos_data_keeps_the_day_waiting_for_day_close():
    # The POS control said sales were coming, but no POS file arrived. The Shopify cutoff alone
    # must not end the day.
    ready, detail = boundary({"pos_control": True, "events": 0, "pos_transactions": 0})
    assert not ready
    assert "Day Close" in detail


def test_without_a_day_close_requirement_the_day_waits_for_pos_sales_data():
    ready, detail = boundary({"pos_control": True}, require_day_close=False)
    assert (ready, detail) == (False, "Waiting for POS sales data")


def test_a_day_with_no_pos_activity_still_closes_on_the_online_cutoff():
    ready, detail = boundary({})
    assert ready and "Shopify Store Day cutoff reached" in detail


def test_a_cutoff_store_ends_its_day_at_the_cutoff_not_at_a_day_close_marker():
    day_close = {"pos_control": True, "pos_transactions": 3, "markers": 0, "pos_cutoff": CUTOFF}
    # 06:00 New York on 8 December is 11:00 UTC.
    before = boundary(day_close, now=datetime(2026, 12, 8, 10, 59, tzinfo=UTC))
    after = boundary(day_close, now=datetime(2026, 12, 8, 11, 0, tzinfo=UTC))
    assert before == (
        False,
        "POS cutoff is 06:00 the day after the business date, America/New_York",
    )
    assert after[0] is True
    assert "POS cutoff reached" in after[1]


def test_a_cutoff_store_does_not_wait_for_the_day_close_marker():
    complete = {"state": "Complete", "detail": ""}
    waiting = with_day_close(complete, {"events": 2, "markers": 0}, required=True)
    cutoff_store = with_day_close(
        complete, {"events": 2, "markers": 0}, required=True, pos_cutoff=CUTOFF
    )
    assert waiting["state"] == INCOMPLETE
    assert cutoff_store["state"] == "Complete"
    assert cutoff_store["day_close"]["required"] is False


@pytest.mark.parametrize(
    ("time", "day", "zone", "message"),
    [
        ("6:00", "next", "UTC", "HH:MM"),
        ("24:00", "next", "UTC", "HH:MM"),
        ("06:00", "later", "UTC", "Cutoff day"),
        ("06:00", "next", "Mars/Base", "IANA timezone"),
    ],
)
def test_invalid_cutoffs_are_refused(time, day, zone, message):
    with pytest.raises(ValueError, match=message):
        pos_cutoffs.validate(time, day, zone)


def test_only_an_administrator_can_change_a_store_cutoff():
    roles = {
        route.path + " " + ",".join(sorted(route.methods)): next(
            dep.call.roles for dep in route.dependant.dependencies if hasattr(dep.call, "roles")
        )
        for route in router.routes
    }
    assert roles["/api/ingest/pos-cutoffs/{store_id} PUT"] == ("admin",)
    assert roles["/api/ingest/pos-cutoffs/{store_id} DELETE"] == ("admin",)


def test_an_administrator_sets_and_removes_a_store_cutoff_with_an_audit_trail():
    async def scenario(db):
        db.add(
            FoundationReference(
                id="s1", category="Store", code="9753", name="Store 9753", active=True
            )
        )
        await db.commit()

        with pytest.raises(HTTPException) as unknown:
            await set_pos_cutoff("0000", PosCutoffBody(**CUTOFF), db, ADMIN)
        assert unknown.value.status_code == 404
        with pytest.raises(HTTPException) as invalid:
            await set_pos_cutoff(
                "9753", PosCutoffBody(**{**CUTOFF, "cutoff_time": "6am"}), db, ADMIN
            )
        assert invalid.value.status_code == 422

        saved = await set_pos_cutoff("9753", PosCutoffBody(**CUTOFF), db, ADMIN)
        assert {k: saved[k] for k in CUTOFF} == CUTOFF
        assert saved["updated_by"] == "admin@example.test"
        assert [row["store_id"] for row in await list_pos_cutoffs(db, ADMIN)] == ["9753"]

        assert (await remove_pos_cutoff("9753", db, ADMIN))["removed"] is True
        assert await list_pos_cutoffs(db, ADMIN) == []
        events = (
            (await db.execute(select(AuditEvent.event_type).order_by(AuditEvent.created_at)))
            .scalars()
            .all()
        )
        assert events == ["POS_CUTOFF_SET", "POS_CUTOFF_REMOVED"]

    run_with_db(scenario)
