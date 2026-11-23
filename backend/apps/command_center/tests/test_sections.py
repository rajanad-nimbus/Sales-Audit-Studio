import asyncio

from apps.command_center.routes import section


class FakeDb:
    rolled_back = False

    async def rollback(self):
        self.rolled_back = True


def run(coro):
    return asyncio.run(coro)


async def ok(_db, _user):
    return {"fine": True}


async def boom(_db, _user):
    raise RuntimeError("bad")


def test_role_without_access_gets_null():
    assert run(section(FakeDb(), {"role": "analyst"}, ("finance",), ok)) is None


def test_scoped_user_does_not_get_system_wide_section():
    user = {"role": "finance", "store_scoped": True, "stores": ["S1"]}
    assert run(section(FakeDb(), user, ("finance",), ok, system_wide=True)) is None


def test_failing_section_reports_error_and_rolls_back():
    db = FakeDb()
    result = run(section(db, {"role": "finance"}, ("finance",), boom))
    assert "error" in result and db.rolled_back


def test_allowed_section_returns_data():
    assert run(section(FakeDb(), {"role": "finance"}, ("finance",), ok)) == {"fine": True}


def test_endpoint_builds_every_section_on_an_empty_database():
    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.command_center.routes import command_center

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                user = {"role": "admin", "user": "tester", "name": "Tester"}
                return await command_center(db=db, user=user)
        finally:
            await engine.dispose()

    result = run(go())
    assert result["work"]["hotspots"] == {"stores": [], "types": []}
    assert result["work"]["queue"] == [] and "mine" not in result["work"]
    assert result["cash"]["declarations"] == 0
    assert result["activity"]["events"] == []
    errors = {k: v for k, v in result.items() if isinstance(v, dict) and "error" in v}
    # system_health and feeds read database metadata sqlite cannot answer; everything else must work.
    assert set(errors) <= {"health", "feeds"}, errors


def test_finance_posting_references_are_excluded_from_sales_audit_command_center_work():
    from models import Base, Case
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.agents.action_center_filters import is_finance_posting_reference
    from apps.command_center.routes import hotspots, queue

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        Case(
                            id="finance-reference",
                            case_number="FIN-1",
                            case_type="GL Variance",
                            business_date="2026-10-01",
                            store_id="S1",
                            assigned_to="finance@example.test",
                        ),
                        Case(
                            id="audit-case",
                            case_number="AUDIT-1",
                            case_type="Item Not Found",
                            business_date="2026-10-01",
                            store_id="S1",
                            assigned_to="finance@example.test",
                        ),
                    ]
                )
                await db.commit()
                user = {"role": "finance", "user": "finance@example.test"}
                return await queue(db, user), await hotspots(db, user)
        finally:
            await engine.dispose()

    queue_rows, groups = run(go())
    assert [item["case_number"] for item in queue_rows] == ["AUDIT-1"]
    assert groups["types"] == [{"name": "Item Not Found", "open": 1, "past_sla": 0}]
    assert is_finance_posting_reference(" GL Posting Variance ") is True


def test_close_counts_closed_and_blocked_days_and_lists_failed_exports():
    from datetime import UTC, datetime, timedelta

    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.command_center.routes import command_center
    from apps.exports.models import ExportBatch, ExportDestination
    from apps.store_days.models import StoreDay

    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(id="d1", store_id="S1", business_date=yesterday, status="Closed"),
                        StoreDay(id="d2", store_id="S2", business_date=yesterday, status="Open"),
                        ExportDestination(id="x", name="GL", kind="webhook", config={}),
                        ExportBatch(
                            id="b1",
                            destination_id="x",
                            dataset="gl",
                            status="Failed",
                            idempotency_key="k1",
                            error="HTTP 503",
                            created_by="tester",
                        ),
                    ]
                )
                await db.commit()
                return await command_center(db=db, user={"role": "admin", "user": "t"})
        finally:
            await engine.dispose()

    result = run(go())
    close = result["close"]
    assert close["business_date"] == yesterday
    assert (close["opened"], close["closed"], close["ready"], close["blocked"]) == (2, 1, 0, 1)
    assert close["blocked_examples"][0]["store_id"] == "S2"
    assert close["blocked_reasons"], close
    assert close["export"] == {"Not exported": 1}
    failed = result["exports"]["failed_batches"]
    assert [(b["id"], b["destination"], b["error"]) for b in failed] == [("b1", "GL", "HTTP 503")]


def test_kpis_report_accuracy_exception_rate_and_timeliness():
    from datetime import UTC, datetime, timedelta

    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.cases.models import Case
    from apps.cases.models import Exception as ExceptionRow
    from apps.command_center.routes import kpis
    from apps.store_days.models import StoreDay
    from apps.transactions.models import CanonicalTransaction

    now = datetime.now(UTC)
    old = (now.date() - timedelta(days=10)).isoformat()
    cut = (now - timedelta(days=10)).replace(hour=12)

    def sale(i):
        return CanonicalTransaction(
            reconciliation_status="Exception" if i == 0 else "Matched",
            id=f"t{i}",
            business_date=old,
            transaction_date=cut,
            event_timestamp=cut,
            processing_timestamp=cut,
            settlement_date=old,
            transaction_type="Sale",
            source_lineage="test",
            signed_amount=10,
            store_id="S1",
            channel_id="pos",
        )

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        *[sale(i) for i in range(4)],
                        Case(
                            id="c1",
                            case_number="C1",
                            case_type="Audit",
                            business_date=old,
                            store_id="S1",
                        ),
                        ExceptionRow(
                            id="e1",
                            case_id="c1",
                            exception_type="X",
                            exception_family="F",
                            source_system="s",
                            detection_origin="o",
                            detection_rule_id="r",
                            exception_amount=1,
                            estimated_exposure=1,
                            severity="Low",
                            confidence="High",
                            close_impact="None",
                        ),
                        # Closed the day after its business date: on time. Closed a week late: not.
                        StoreDay(
                            id="d1",
                            store_id="S1",
                            business_date=old,
                            status="Closed",
                            closed_at=cut + timedelta(days=1),
                        ),
                        StoreDay(
                            id="d2",
                            store_id="S2",
                            business_date=old,
                            status="Closed",
                            closed_at=cut + timedelta(days=7),
                        ),
                        StoreDay(id="d3", store_id="S3", business_date=old, status="Open"),
                    ]
                )
                await db.commit()
                return await kpis(db, {"role": "admin", "user": "t"})
        finally:
            await engine.dispose()

    result = run(go())
    assert (result["transactions"], result["exceptions"]) == (4, 1)
    assert (
        result["exception_rate"] == 250.0
        and result["flagged_transactions"] == 1
        and result["accuracy"] == 75.0
    )
    assert (result["due_store_days"], result["closed_on_time"], result["timeliness"]) == (
        3,
        1,
        33.3,
    )


def test_agents_section_is_for_agent_roles_and_not_store_scoped_users():
    from apps.command_center.routes import AGENT_ROLES, agents

    assert agents and "analyst" not in AGENT_ROLES
    assert run(section(FakeDb(), {"role": "analyst"}, AGENT_ROLES, ok)) is None
    scoped = {"role": "finance", "store_scoped": True, "stores": ["S1"]}
    assert run(section(FakeDb(), scoped, AGENT_ROLES, ok, system_wide=True)) is None
