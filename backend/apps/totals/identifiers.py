"""Helpers for stable 10-character ReSA total identifiers."""

import hashlib
import re


def derive_total_id(name: str) -> str:
    """Create a readable, deterministic default when a user does not provide an ID."""
    compact = re.sub(r"[^A-Z0-9]", "", name.upper()) or "TOTAL"
    if len(compact) > 10:
        digest = hashlib.sha256(name.casefold().encode()).hexdigest()[:4].upper()
        compact = f"{compact[:6]}{digest}"
    return compact[:10]


def total_id_from_insert(context) -> str:
    """SQLAlchemy column default for direct seed/import inserts."""
    return derive_total_id(context.get_current_parameters()["name"])
