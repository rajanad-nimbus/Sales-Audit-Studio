"""What each audit job kind does. Store-day kinds are added as the pipeline moves onto jobs."""

from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs.models import AuditJob
from apps.jobs.queue import Handler
from apps.jobs.store_day_jobs import AUDIT, SETTLE, run_audit, run_settle

DEMO = "demo"


async def run_demo(_db: AsyncSession, _job: AuditJob) -> None:
    """Does nothing: proves a job travels from enqueue to Done across workers."""


HANDLERS: dict[str, Handler] = {DEMO: run_demo, SETTLE: run_settle, AUDIT: run_audit}


async def unknown_kind(_db: AsyncSession, job: AuditJob) -> None:
    raise ValueError(f"No handler for audit job kind {job.kind}")
