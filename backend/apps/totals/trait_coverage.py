"""Whether location traits on live totals actually reach the stores they are meant for.

A total limited to a trait is calculated only for stores carrying that trait. Two mistakes are easy
to make and silent: naming a trait no store has, and limiting a system-required total (such as
Over/Short) so some store never gets it. This reports both.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference
from apps.totals.calculation import UNUSED_STATUSES
from apps.totals.models import AuditTotalDefinition

SAMPLE = 20


async def live_trait_limited_totals(db: AsyncSession) -> list[AuditTotalDefinition]:
    latest = (
        select(AuditTotalDefinition.name, func.max(AuditTotalDefinition.revision).label("revision"))
        .where(AuditTotalDefinition.status.not_in(UNUSED_STATUSES))
        .group_by(AuditTotalDefinition.name)
        .subquery()
    )
    rows = (
        (
            await db.execute(
                select(AuditTotalDefinition).join(
                    latest,
                    (AuditTotalDefinition.name == latest.c.name)
                    & (AuditTotalDefinition.revision == latest.c.revision),
                )
            )
        )
        .scalars()
        .all()
    )
    return [row for row in rows if row.active and row.status == "Active" and row.location_traits]


async def store_traits(db: AsyncSession) -> dict[str, set[str]]:
    stores = (
        await db.execute(
            select(FoundationReference.code, FoundationReference.attributes).where(
                FoundationReference.category == "Store", FoundationReference.active.is_(True)
            )
        )
    ).all()
    result: dict[str, set[str]] = {}
    for code, attributes in stores:
        traits = attributes.get("location_traits", []) if isinstance(attributes, dict) else []
        result[code] = {t.strip() for t in traits if isinstance(t, str) and t.strip()}
    return result


async def trait_coverage_problems(db: AsyncSession) -> list[str]:
    totals = await live_trait_limited_totals(db)
    if not totals:
        return []
    traits_by_store = await store_traits(db)
    known = set().union(*traits_by_store.values()) if traits_by_store else set()
    problems = []
    for total in sorted(totals, key=lambda row: row.name):
        wanted = set(total.location_traits)
        unknown = sorted(wanted - known)
        if unknown:
            problems.append(f"{total.name} names trait(s) no store has: {', '.join(unknown)}.")
        if total.required_by_system and traits_by_store:
            missed = sorted(code for code, held in traits_by_store.items() if not wanted & held)
            if missed:
                shown = ", ".join(missed[:SAMPLE]) + (" ..." if len(missed) > SAMPLE else "")
                problems.append(
                    f"{total.name} is required by the system but does not reach "
                    f"{len(missed)} store(s): {shown}."
                )
    return problems
