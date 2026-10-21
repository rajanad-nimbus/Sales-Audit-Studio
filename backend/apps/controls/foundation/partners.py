"""Oracle partner-ID identity rules for foundation-data writes."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference
from apps.system.options import partner_id_unique_across_types_enabled


def partner_id(attributes: dict | None) -> str | None:
    """Read the Oracle partner ID from the canonical attribute or its CSV header form."""
    if not isinstance(attributes, dict):
        return None
    value = attributes.get("oracle_partner_id") or attributes.get("attr_oracle_partner_id")
    normalized = str(value).strip().upper() if value is not None else ""
    return normalized or None


async def duplicate_partner_ids(
    db: AsyncSession,
    proposed_rows: list[dict] | None = None,
    *,
    excluded_codes: set[str] | None = None,
) -> dict[str, list[str]]:
    """Return duplicate partner IDs after overlaying proposed rows by Partner code."""
    references = (
        (
            await db.execute(
                select(FoundationReference).where(FoundationReference.category == "Partner")
            )
        )
        .scalars()
        .all()
    )
    by_code = {
        row.code: row.attributes or {}
        for row in references
        if row.code not in (excluded_codes or set())
    }
    for row in proposed_rows or []:
        if row.get("category") == "Partner":
            by_code[row["code"]] = row.get("attributes") or {}

    codes_by_id: dict[str, list[str]] = defaultdict(list)
    for code, attributes in by_code.items():
        value = partner_id(attributes)
        if value:
            codes_by_id[value].append(code)
    return {
        value: sorted(codes)
        for value, codes in codes_by_id.items()
        if len(codes) > 1
    }


async def partner_id_uniqueness_errors(
    db: AsyncSession,
    proposed_rows: list[dict],
    *,
    excluded_codes: set[str] | None = None,
) -> list[dict]:
    """Validate proposed Partner rows when the Oracle uniqueness option is enabled."""
    if not await partner_id_unique_across_types_enabled(db):
        return []
    target_codes = {
        row["code"] for row in proposed_rows if row.get("category") == "Partner"
    }
    if not target_codes:
        return []
    conflicts = await duplicate_partner_ids(db, proposed_rows, excluded_codes=excluded_codes)
    return [
        {
            "row": 1,
            "message": f"Oracle Partner ID {value} is duplicated across partner codes: {', '.join(codes)}.",
        }
        for value, codes in conflicts.items()
        if target_codes.intersection(codes)
    ]
