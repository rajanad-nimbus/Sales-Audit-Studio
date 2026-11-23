import asyncio
from decimal import Decimal

from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cases.models import Exception as AuditException
from apps.development import correct_demo_rule_cases
from models import Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_only_marked_synthetic_rule_cases_are_updated(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                for identity, marker in [("demo", True), ("ordinary", False)]:
                    db.add(
                        Case(
                            id=identity,
                            case_number=f"DEMO-SC-{identity}",
                            case_type="Scenario demonstration",
                            business_date="2026-10-01",
                            store_id="S1",
                        )
                    )
                    db.add(
                        AuditException(
                            id=f"error-{identity}",
                            case_id=identity,
                            exception_type="CONFIGURED_RULE_VARIANCE",
                            exception_family="Rules",
                            source_system="POS",
                            detection_origin="Demo",
                            detection_rule_id="demo",
                            exception_amount=Decimal("0"),
                            estimated_exposure=Decimal("0"),
                            severity="High",
                            confidence="High",
                            close_impact="No",
                        )
                    )
                    if marker:
                        db.add(
                            AuditEvent(
                                id="marker",
                                event_type="DEMO_SCENARIO_CREATED",
                                actor="demo.seed",
                                object_type="Case",
                                object_id=identity,
                                case_id=identity,
                                action_description="Synthetic",
                            )
                        )
                await db.commit()
            monkeypatch.setattr(correct_demo_rule_cases, "async_session", sessions)
            await correct_demo_rule_cases.main()
            async with sessions() as db:
                assert (await db.get(Case, "demo")).case_type == "Rule breach: Demo demo"
                assert (await db.get(Case, "ordinary")).case_type == "Scenario demonstration"
                assert (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "DEMO_SCENARIO_TYPE_CORRECTED"
                        )
                    )
                ).scalar_one().case_id == "demo"
        finally:
            await engine.dispose()

    asyncio.run(run())
