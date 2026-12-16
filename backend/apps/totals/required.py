"""Totals the system needs before it is used in production (Oracle's required totals).

OVRSHT_S is the store-level over/short total and is always required. OVRSHT_B is the balancing-level
over/short total and is required once system balancing is Register or Cashier.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.system.options import balancing_level
from apps.totals.calculation import UNUSED_STATUSES
from apps.totals.models import AuditTotalDefinition

STORE_LEVEL_REQUIRED = "OVRSHT_S"
BALANCING_LEVEL_REQUIRED = "OVRSHT_B"
SYSTEM_REQUIRED_NAMES = frozenset({STORE_LEVEL_REQUIRED, BALANCING_LEVEL_REQUIRED})


async def required_total_is_live(db: AsyncSession, name: str) -> bool:
    """Whether today's effective revision of a total is active, approved and system-required."""
    today = datetime.now(UTC).date().isoformat()
    latest = (
        select(
            AuditTotalDefinition.name,
            func.max(AuditTotalDefinition.revision).label("revision"),
        )
        .where(
            AuditTotalDefinition.name == name,
            AuditTotalDefinition.status.not_in(UNUSED_STATUSES),
            (AuditTotalDefinition.start_date.is_(None))
            | (AuditTotalDefinition.start_date <= today),
            (AuditTotalDefinition.end_date.is_(None)) | (AuditTotalDefinition.end_date >= today),
        )
        .group_by(AuditTotalDefinition.name)
        .subquery()
    )
    definition = (
        await db.execute(
            select(AuditTotalDefinition)
            .join(
                latest,
                (AuditTotalDefinition.name == latest.c.name)
                & (AuditTotalDefinition.revision == latest.c.revision),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return bool(
        definition is not None
        and definition.active
        and definition.status == "Active"
        and definition.required_by_system
    )


async def required_total_problems(db: AsyncSession, level: str | None = None) -> list[str]:
    """What is missing before production use; empty when every required total is live."""
    level = level or await balancing_level(db)
    problems = []
    if not await required_total_is_live(db, STORE_LEVEL_REQUIRED):
        problems.append(
            "An effective active OVRSHT_S total is required before the system is used in production."
        )
    if level != "Store" and not await required_total_is_live(db, BALANCING_LEVEL_REQUIRED):
        problems.append(
            f"An effective active OVRSHT_B total is required for {level} system balancing."
        )
    return problems
