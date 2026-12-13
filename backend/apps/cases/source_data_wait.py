"""Shared guard for recommendations that must wait for synchronized source data."""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.models import Recommendation

SOURCE_WAIT_ACTIONS = ("Source Sync Recheck", "Evidence Retrieval")
SOURCE_WAIT_DISPOSITIONS = ("Awaiting Source Data", "Request Evidence")


def is_source_data_wait_recommendation(recommendation: Recommendation) -> bool:
    return recommendation.status == "Proposed" and (
        recommendation.action_class in SOURCE_WAIT_ACTIONS
        or recommendation.disposition_type in SOURCE_WAIT_DISPOSITIONS
    )


async def case_has_source_data_wait(db: AsyncSession, case_id: str) -> bool:
    result = await db.execute(
        select(Recommendation.id)
        .where(
            Recommendation.case_id == case_id,
            Recommendation.status == "Proposed",
            or_(
                Recommendation.action_class.in_(SOURCE_WAIT_ACTIONS),
                Recommendation.disposition_type.in_(SOURCE_WAIT_DISPOSITIONS),
            ),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None
