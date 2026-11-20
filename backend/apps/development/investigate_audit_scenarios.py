"""Run real investigations for pending synthetic scenario cases with bounded concurrency."""

import asyncio
import os
import sys
from pathlib import Path

from database import async_session
from sqlalchemy import select

from apps.agents.investigation_service import run_investigation
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.cases.models import Exception as AuditException
from apps.development.export_demo_activity import main as export_activity


async def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    async with async_session() as db:
        ids = (
            (
                await db.execute(
                    select(Case.id)
                    .where(
                        Case.case_number.like("DEMO-SC-%"),
                        select(AuditEvent.id)
                        .where(
                            AuditEvent.case_id == Case.id,
                            AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
                            AuditEvent.actor == "demo.seed",
                        )
                        .exists(),
                        Case.investigation_status == "Pending",
                    )
                    .order_by(Case.case_number)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
    limit_active = asyncio.Semaphore(1)
    export_lock = asyncio.Lock()
    export_dir = os.getenv("NIMBUS_EXPORT_DIR")
    if export_dir:
        drain_file = Path(export_dir) / ".demo-agent-drain"
    else:
        drain_file = Path(__file__).parents[3] / "exports" / ".demo-agent-drain"
    if not ids:
        print("No pending synthetic demo cases; no agent runs were started.", flush=True)

    async def investigate(case_id):
        async with limit_active:
            if drain_file.exists():
                return
            async with async_session() as db:
                case = (await db.execute(select(Case).where(Case.id == case_id))).scalar_one()
                if case.investigation_status != "Pending":
                    return
                exceptions = (
                    (
                        await db.execute(
                            select(AuditException).where(AuditException.case_id == case_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                case_number = case.case_number
                print(f"START {case_number}", flush=True)
                try:
                    await run_investigation(db, case, exceptions, use_agent=True)
                    await db.commit()
                    print(f"FINISHED {case_number} {case.investigation_status}", flush=True)
                    try:
                        async with export_lock:
                            await export_activity()
                    except Exception as error:
                        print(f"EXPORT FAILED {type(error).__name__}: {error}", flush=True)
                except Exception as error:
                    await db.rollback()
                    print(f"FAILED {case_number} {type(error).__name__}: {error}", flush=True)

    await asyncio.gather(*(investigate(case_id) for case_id in ids))
    if drain_file.exists():
        print("Demo investigation queue drained after active cases finished.", flush=True)
    async with export_lock:
        await export_activity()


if __name__ == "__main__":
    asyncio.run(main())
