"""Oracle transaction context derived from governed store references."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference


async def store_banner_ids(db: AsyncSession, store_ids: set[str]) -> dict[str, str]:
    """Return configured Oracle banner IDs only for active, known stores."""
    if not store_ids:
        return {}
    active_stores = set(
        (
            await db.scalars(
                select(FoundationReference.code).where(
                    FoundationReference.category == "Store",
                    FoundationReference.active.is_(True),
                    FoundationReference.code.in_(store_ids),
                )
            )
        ).all()
    )
    if not active_stores:
        return {}
    rows = (
        await db.execute(
            select(FoundationReference.code, FoundationReference.attributes).where(
                FoundationReference.category == "StoreBanner",
                FoundationReference.active.is_(True),
                FoundationReference.code.in_(active_stores),
            )
        )
    ).all()
    result = {}
    for store_id, attributes in rows:
        banner_id = attributes.get("oracle_banner_id") if isinstance(attributes, dict) else None
        if isinstance(banner_id, str) and banner_id.strip():
            result[store_id] = banner_id.strip()
    return result
