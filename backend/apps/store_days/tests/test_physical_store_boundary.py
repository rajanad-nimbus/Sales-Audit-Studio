"""A physical store closes on its POS boundary alone; only online stores wait on an online cutoff (ticket 18)."""

from datetime import UTC, datetime

from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.tests.test_rtlog import build
from apps.store_days.readiness import readiness, source_day_boundary_ready
from apps.store_days.tests.test_rtlog_audit_failures import sale
from apps.store_days.tests.test_store_day_agent import run_with_db
from models import FoundationReference, StoreDay
from sqlalchemy import select

CONFIG = {
    "POS": {"require_day_close": True},
    "Shopify": {
        "enabled": True,
        "store_day_cutoff_time": "23:59",
        "store_day_cutoff_timezone": "UTC",
    },
}
NOON = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
DAY = "2026-12-13"
POS_CLOSED = {
    "events": 1,
    "markers": 1,
    "registers": 1,
    "closed_registers": 1,
    "markers_complete": True,
    "pos_transactions": 5,
    "pos_control": True,
}


def boundary(ingest, *, online_store, now=NOON):
    return source_day_boundary_ready(
        ingest,
        source_settings_by_name=CONFIG,
        business_date=DAY,
        now=now,
        online_store=online_store,
    )


def test_a_physical_store_with_its_pos_day_close_is_not_held_for_shopify():
    ready, detail = boundary({"day_close": POS_CLOSED, "transactions": 5}, online_store=False)
    assert ready is True
    assert detail == "POS Day Close received for all active registers"


def test_the_same_day_for_an_online_store_still_waits_for_the_cutoff():
    ready, detail = boundary({"day_close": POS_CLOSED, "transactions": 5}, online_store=True)
    assert (ready, detail) == (False, "Shopify Store Day cutoff is 23:59 UTC")


def test_callers_that_do_not_know_the_store_keep_the_old_behaviour():
    ready, detail = source_day_boundary_ready(
        {"day_close": POS_CLOSED, "transactions": 5},
        source_settings_by_name=CONFIG,
        business_date=DAY,
        now=NOON,
    )
    assert (ready, detail) == (False, "Shopify Store Day cutoff is 23:59 UTC")


def test_shopify_data_that_arrives_for_a_physical_store_is_still_waited_for():
    ingest = {"day_close": POS_CLOSED, "transactions": 5, "shopify_transactions": 1}
    assert boundary(ingest, online_store=False) == (False, "Shopify Store Day cutoff is 23:59 UTC")
    after = datetime(2026, 12, 14, 0, 5, tzinfo=UTC)
    ready, detail = boundary(ingest, online_store=False, now=after)
    assert ready is True and "Shopify Store Day cutoff reached" in detail


def test_an_online_store_with_no_pos_is_closed_by_its_own_cutoff():
    ingest = {"day_close": {"events": 0}, "transactions": 3, "shopify_transactions": 3}
    assert boundary(ingest, online_store=True)[0] is False
    ready, detail = boundary(
        ingest, online_store=True, now=datetime(2026, 12, 14, 0, 5, tzinfo=UTC)
    )
    assert ready is True and "Shopify Store Day cutoff reached" in detail


def test_readiness_reads_the_online_flag_from_the_store_reference(monkeypatch):
    """Two POS-only stores on a future date, so Shopify's cutoff cannot have passed."""
    future = "2099-01-01"

    def one_sale_day(store):
        text = build(
            (sale(1), None),
            (lambda b: b.head(type="DCLOSE", sub_type="DCLOSE", transaction_number=0), None),
        )
        lines = text.split("\n")
        lines[0] = lines[0].replace("4241", store, 1)
        return "\n".join(lines).replace("20140717", future.replace("-", ""))

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
                FoundationReference(
                    id="s-p",
                    category="Store",
                    code="7001",
                    name="Physical",
                    active=True,
                    attributes={},
                ),
                FoundationReference(
                    id="s-o",
                    category="Store",
                    code="7002",
                    name="Web",
                    active=True,
                    attributes={"online_store": True},
                ),
                FoundationReference(
                    id="i-shirt", category="Item", code="SHIRT", name="Shirt", active=True
                ),
            ]
        )
        await db.flush()
        for store in ("7001", "7002"):
            request = PosLogRequest(format="rtlog", delivery_id=store, content=one_sale_day(store))
            await ingest_pos_log(request, db, {"user": "it", "role": "it"})
            db.add(
                StoreDay(
                    id=f"day-{store}",
                    store_id=store,
                    business_date=future,
                    status="Open",
                    audit_version=0,
                )
            )
        await db.commit()
        days = (
            (await db.execute(select(StoreDay).where(StoreDay.business_date == future)))
            .scalars()
            .all()
        )
        views = await readiness(db, days)
        by_store = {d.store_id: views[d.id] for d in days}
        assert by_store["7001"]["source_boundary"]["ready"] is True, by_store["7001"][
            "source_boundary"
        ]
        assert by_store["7001"]["data_status"] == "Fully Loaded"
        assert by_store["7002"]["source_boundary"]["ready"] is False
        assert "Shopify Store Day cutoff" in by_store["7002"]["source_boundary"]["detail"]

    run_with_db(scenario)


def test_an_informational_case_does_not_make_the_detail_status_differ_from_the_list():
    """The list ignores a case that does not hold the day back; the detail page must agree."""
    from apps.store_days import routes
    from models import Case
    from models import Exception as DBException

    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="s-p", category="Store", code="7001", name="Physical", active=True
                ),
            ]
        )
        await db.flush()
        db.add(
            StoreDay(
                id="day-7001", store_id="7001", business_date=DAY, status="Open", audit_version=0
            )
        )
        db.add(
            Case(
                id="case-info",
                case_number="CASE-INFO",
                case_type="Store day with no orders",
                business_date=DAY,
                store_id="7001",
                status="Open",
                investigation_status="Awaiting Evidence",
                evidence_completeness=0,
            )
        )
        await db.flush()
        db.add(
            DBException(
                id="ex-info",
                case_id="case-info",
                exception_type="NO_ORDERS_DAY",
                exception_family="Non Transactional",
                source_system="Configured Rule",
                detection_origin="Configured Rule",
                detection_rule_id="NSA-TXN-DAY-NO-ORDERS",
                exception_amount=0,
                estimated_exposure=0,
                severity="Medium",
                confidence="High",
                close_impact="No",
            )
        )
        await db.commit()
        day = (await db.execute(select(StoreDay))).scalars().one()
        listed = (await readiness(db, [day]))[day.id]["audit"]
        detail = (
            await routes.get_store_day(
                "7001", DAY, db=db, user={"user": "finance", "role": "finance"}
            )
        )["readiness"]["audit"]
        assert listed["open_cases"] == detail["open_cases"] == 0
        assert listed["state"] == detail["state"]

    run_with_db(scenario)


def test_a_past_day_nothing_arrived_for_is_not_opened_when_a_pos_day_close_is_required():
    """Requiring a POS Day Close made an empty past day read Incomplete, so the next day opened anyway."""
    from datetime import timedelta

    from apps.store_days import automation

    async def scenario(db):
        db.add(SourceSetting(source_system="POS", require_day_close=True))
        db.add(
            FoundationReference(
                id="s-p", category="Store", code="7001", name="Physical", active=True
            )
        )
        await db.commit()
        today = datetime.now(UTC).date()
        two_days_ago = (today - timedelta(days=2)).isoformat()
        # the day after two_days_ago is yesterday: past, with no data at all
        assert await automation.open_following_day(db, "7001", two_days_ago) is False
        # today's day still opens, as its data has yet to arrive
        yesterday = (today - timedelta(days=1)).isoformat()
        assert await automation.open_following_day(db, "7001", yesterday) is True

    run_with_db(scenario)
