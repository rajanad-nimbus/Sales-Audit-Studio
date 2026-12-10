"""What each audit job kind does. Store-day kinds are added as the pipeline moves onto jobs."""

from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs.models import AuditJob
from apps.jobs.queue import Handler
from apps.jobs.store_day_jobs import (
    AUDIT,
    BANK_SETTLEMENT,
    INTRADAY_AUDIT,
    POLL,
    RETURN_REAUDIT,
    SETTLE,
    run_audit,
    run_bank_settlement,
    run_intraday_audit,
    run_poll,
    run_return_reaudit,
    run_settle,
)

DEMO = "demo"


async def run_demo(_db: AsyncSession, _job: AuditJob) -> None:
    """Does nothing: proves a job travels from enqueue to Done across workers."""


HANDLERS: dict[str, Handler] = {
    DEMO: run_demo,
    SETTLE: run_settle,
    AUDIT: run_audit,
    RETURN_REAUDIT: run_return_reaudit,
    BANK_SETTLEMENT: run_bank_settlement,
    POLL: run_poll,
    INTRADAY_AUDIT: run_intraday_audit,
}


async def unknown_kind(_db: AsyncSession, job: AuditJob) -> None:
    raise ValueError(f"No handler for audit job kind {job.kind}")
