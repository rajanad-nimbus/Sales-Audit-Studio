"""Mark synthetic configured-total cases with the application's rule-case type."""

import asyncio
import uuid

from database import async_session
from sqlalchemy import select

from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cases.models import Exception as AuditException


async def main():
    async with async_session() as db:
        query = (
            select(Case)
            .join(AuditException, AuditException.case_id == Case.id)
            .join(AuditEvent, AuditEvent.case_id == Case.id)
            .where(
                Case.case_number.like("DEMO-SC-%"),
                Case.case_type == "Scenario demonstration",
                AuditException.exception_type == "CONFIGURED_RULE_VARIANCE",
                AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
                AuditEvent.actor == "demo.seed",
            )
            .with_for_update(of=Case)
        )
        cases = (await db.execute(query)).scalars().all()
        for case in cases:
            previous = case.case_type
            case.case_type = f"Rule breach: Demo {case.case_number.removeprefix('DEMO-SC-')}"
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="DEMO_SCENARIO_TYPE_CORRECTED",
                    actor="demo.seed",
                    object_type="Case",
                    object_id=case.id,
                    case_id=case.id,
                    action_description="Synthetic configured-total case enabled for the rule review workflow",
                    before_state={"case_type": previous},
                    after_state={"case_type": case.case_type, "synthetic": True},
                )
            )
        await db.commit()
        print(f"Updated {len(cases)} synthetic configured-total cases")


if __name__ == "__main__":
    asyncio.run(main())
