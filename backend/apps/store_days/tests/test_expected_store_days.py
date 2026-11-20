"""Expected Store Day calendar openings are idempotent and honor ordered processing."""

import asyncio
from datetime import UTC, datetime

from apps.controls.foundation.models import FoundationReference
from apps.store_days import automation
from apps.system.models import SystemOption
from apps.system.options import STORE_DAY_ORDER_KEY
from model_base import utcnow
from models import AuditEvent, Base, PeriodClose, StoreDay
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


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


def store(code, *, active=True):
    return FoundationReference(
        id=f"store-{code}",
        category="Store",
        code=code,
        name=f"Store {code}",
        active=active,
        attributes={"sales_audit_imports": ["POS"]},
    )


def test_opens_expected_store_days_for_active_stores_and_is_idempotent(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all([store("S1"), store("S2"), store("S3", active=False)])
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")
        assert result == {"status": "Succeeded", "opened": 2, "already_open": 0, "detail": None}
        days = (
            await db.execute(select(StoreDay).order_by(StoreDay.store_id))
        ).scalars().all()
        assert [(day.store_id, day.business_date, day.status) for day in days] == [
            ("S1", "2026-11-30", "Open"),
            ("S2", "2026-11-30", "Open"),
        ]
        first_events = await db.scalar(select(AuditEvent.id).limit(1))
        assert first_events is not None

        repeat = await automation.open_next_business_day(db, "2026-11-29")
        assert repeat["opened"] == 0 and repeat["already_open"] == 2
        assert await db.scalar(select(func.count()).select_from(StoreDay)) == 2

    run_with_db(scenario)


def test_sastdycr_retry_keeps_committed_store_units_and_opens_the_rest(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [store("S1"), store("S2"), store("S3"), store("S4"),
             SystemOption(
                 key="sastdycr_commit_interval", value="2", updated_at=utcnow()
             )]
        )
        await db.commit()
        await db.execute(
            text(
                "CREATE TRIGGER fail_sastdycr_store_s3 BEFORE INSERT ON store_days "
                "WHEN NEW.store_id = 'S3' BEGIN SELECT RAISE(ABORT, 'simulated store failure'); END"
            )
        )
        await db.commit()

        try:
            await automation.open_next_business_day(db, "2026-11-29")
            await db.commit()
        except Exception:
            await db.rollback()
        else:
            raise AssertionError("the injected store failure should stop this opening run")

        committed = list((await db.execute(select(StoreDay.store_id).order_by(StoreDay.store_id))).scalars())
        assert committed == ["S1", "S2"]
        assert await db.scalar(select(func.count(AuditEvent.id))) == 2

        await db.execute(text("DROP TRIGGER fail_sastdycr_store_s3"))
        await db.commit()
        resumed = await automation.open_next_business_day(db, "2026-11-29")

        assert resumed["opened"] == 2
        assert resumed["already_open"] == 2
        assert await db.scalar(select(func.count(StoreDay.id))) == 4
        assert await db.scalar(select(func.count(AuditEvent.id))) == 4

    run_with_db(scenario)


def test_expected_days_only_open_for_stores_with_sales_audit_import_setup(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [
                FoundationReference(
                    id="configured-pos",
                    category="Store",
                    code="POS-1",
                    name="POS store",
                    active=True,
                    attributes={"sales_audit_imports": ["POS"]},
                ),
                FoundationReference(
                    id="unconfigured",
                    category="Store",
                    code="NO-IMPORT",
                    name="No sales import configured",
                    active=True,
                    attributes={"sales_audit_imports": []},
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay))).scalars().all()
        assert result["opened"] == 1
        assert [(day.store_id, day.business_date) for day in days] == [("POS-1", "2026-11-30")]

    run_with_db(scenario)


def test_ordered_store_days_hold_stores_with_an_earlier_unclosed_day(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [
                store("S1"),
                store("S2"),
                StoreDay(id="old-s1", store_id="S1", business_date="2026-11-29", status="Open"),
                StoreDay(id="old-s2", store_id="S2", business_date="2026-11-29", status="Closed"),
                SystemOption(
                    key=STORE_DAY_ORDER_KEY,
                    value="true",
                    updated_by="it",
                    updated_at=datetime.now(UTC),
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        assert result["opened"] == 1
        assert result["already_open"] == 0
        days = (
            await db.execute(select(StoreDay).order_by(StoreDay.store_id, StoreDay.business_date))
        ).scalars().all()
        assert [(day.store_id, day.business_date) for day in days] == [
            ("S1", "2026-11-29"),
            ("S2", "2026-11-29"),
            ("S2", "2026-11-30"),
        ]

    run_with_db(scenario)


def test_skips_next_day_creation_when_scheduled_date_is_not_today(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add(store("S1"))
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-28")

        assert result["status"] == "Skipped"
        assert result["opened"] == 0
        assert await db.scalar(select(StoreDay.id)) is None

    run_with_db(scenario)


def test_skips_expected_store_day_when_finance_period_is_closed_through_target_date(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [
                store("S1"),
                PeriodClose(
                    id="period",
                    period_end="2026-11-30",
                    status="Closed",
                    closed_by="finance",
                    reason="Month end",
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        assert result == {
            "status": "Skipped",
            "opened": 0,
            "already_open": 0,
            "detail": "Accounting period is closed through 2026-11-30",
        }
        assert await db.scalar(select(StoreDay.id)) is None

    run_with_db(scenario)


def test_business_calendar_closures_and_store_open_exceptions_control_expected_days(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [
                store("S1"),
                store("S2"),
                store("S3"),
                FoundationReference(
                    id="company-closure",
                    category="BusinessCalendar",
                    code="2026-11-30",
                    name="Company holiday",
                    active=True,
                    attributes={
                        "business_date": "2026-11-30",
                        "store_id": None,
                        "is_open": False,
                    },
                ),
                FoundationReference(
                    id="store-open-exception",
                    category="BusinessCalendar",
                    code="S1|2026-11-30",
                    name="S1 open exception",
                    active=True,
                    attributes={
                        "business_date": "2026-11-30",
                        "store_id": "S1",
                        "is_open": True,
                    },
                ),
                FoundationReference(
                    id="inactive-store-open",
                    category="BusinessCalendar",
                    code="S2|2026-11-30",
                    name="Inactive override",
                    active=False,
                    attributes={
                        "business_date": "2026-11-30",
                        "store_id": "S2",
                        "is_open": True,
                    },
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay))).scalars().all()
        assert result["opened"] == 1
        assert [(day.store_id, day.business_date) for day in days] == [("S1", "2026-11-30")]

    run_with_db(scenario)


def test_store_closure_without_company_entry_only_skips_that_store(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        db.add_all(
            [
                store("S1"),
                store("S2"),
                FoundationReference(
                    id="store-closure",
                    category="BusinessCalendar",
                    code="S1|2026-11-30",
                    name="S1 closed",
                    active=True,
                    attributes={
                        "business_date": "2026-11-30",
                        "store_id": "S1",
                        "is_open": False,
                    },
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay))).scalars().all()
        assert result["opened"] == 1
        assert [(day.store_id, day.business_date) for day in days] == [("S2", "2026-11-30")]

    run_with_db(scenario)


def test_two_day_lead_advances_online_stores_only_and_respects_future_calendar(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        monkeypatch.setattr(automation, "create_store_day_prior", lambda _db: asyncio.sleep(0, result=2))
        db.add_all(
            [
                store("PHYSICAL"),
                FoundationReference(
                    id="online", category="Store", code="ONLINE", name="Online", active=True,
                    attributes={"online_store": True, "sales_audit_imports": ["OMS"]},
                ),
                FoundationReference(
                    id="online-closed", category="BusinessCalendar", code="ONLINE|2026-12-01",
                    name="Online closed tomorrow", active=True,
                    attributes={"business_date": "2026-12-01", "store_id": "ONLINE", "is_open": False},
                ),
            ]
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay).order_by(StoreDay.store_id, StoreDay.business_date))).scalars().all()
        assert result["opened"] == 2
        assert [(day.store_id, day.business_date) for day in days] == [
            ("ONLINE", "2026-11-30"),
            ("PHYSICAL", "2026-11-30"),
        ]

    run_with_db(scenario)


def test_two_day_lead_opens_future_online_day_when_trading(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())
        async def two_day_lead(_db):
            return 2
        monkeypatch.setattr(automation, "create_store_day_prior", two_day_lead)
        db.add_all([
            store("PHYSICAL"),
            FoundationReference(
                id="online", category="Store", code="ONLINE", name="Online", active=True,
                attributes={"online_store": True, "sales_audit_imports": ["OMS"]},
            ),
        ])
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay).order_by(StoreDay.store_id, StoreDay.business_date))).scalars().all()
        assert result["opened"] == 3
        assert [(day.store_id, day.business_date) for day in days] == [
            ("ONLINE", "2026-11-30"),
            ("ONLINE", "2026-12-01"),
            ("PHYSICAL", "2026-11-30"),
        ]
        events = (await db.execute(select(AuditEvent).where(AuditEvent.event_type == "STORE_DAY_OPENED"))).scalars().all()
        future = next(event for event in events if event.after_state["business_date"] == "2026-12-01")
        assert future.after_state["trigger"] == "online_advance"

    run_with_db(scenario)


def test_two_day_online_advance_requires_oms_import_configuration(monkeypatch):
    async def scenario(db):
        monkeypatch.setattr(automation, "datetime_today_utc", lambda: datetime(2026, 11, 30).date())

        async def two_day_lead(_db):
            return 2

        monkeypatch.setattr(automation, "create_store_day_prior", two_day_lead)
        db.add(
            FoundationReference(
                id="online-pos-only",
                category="Store",
                code="ONLINE-POS",
                name="Online store with POS import only",
                active=True,
                attributes={"online_store": True, "sales_audit_imports": ["POS"]},
            )
        )
        await db.commit()

        result = await automation.open_next_business_day(db, "2026-11-29")

        days = (await db.execute(select(StoreDay))).scalars().all()
        assert result["opened"] == 1
        assert [(day.store_id, day.business_date) for day in days] == [
            ("ONLINE-POS", "2026-11-30")
        ]

    run_with_db(scenario)
