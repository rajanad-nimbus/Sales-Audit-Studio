"""Normalize the four retailer-defined transaction reference slots."""

from __future__ import annotations

import re

REFERENCE_FIELDS = tuple(f"reference_{number}" for number in range(1, 5))
MAX_REFERENCE_LENGTH = 255
REFERENCE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def is_reference_field_code(value: object) -> bool:
    """Whether a reference key is one of the legacy slots or a configured stable code."""
    return isinstance(value, str) and (
        value in REFERENCE_FIELDS or REFERENCE_CODE.fullmatch(value) is not None
    )


def normalize_reference_key(value: object) -> str:
    """Keep numbered RTLOG fields stable while accepting configured upper-case identifiers."""
    if type(value) is int:
        if 1 <= value <= len(REFERENCE_FIELDS):
            return REFERENCE_FIELDS[value - 1]
        raise ValueError("user_references field must be a number from 1 to 4")
    if is_reference_field_code(value):
        return value
    raise ValueError("user_references field must be a configured uppercase field code")


def normalize_user_references(value: object) -> dict[str, str] | None:
    """Accept RTLOG's numbered list or a field map and return bounded non-empty reference slots."""
    if value in (None, [], {}):
        return None
    if isinstance(value, list):
        references: dict[str, str] = {}
        for row in value:
            if not isinstance(row, dict):
                raise ValueError("user_references entries must be objects")
            key = normalize_reference_key(row.get("field"))
            if key in references:
                raise ValueError(f"duplicate user_references field {key}")
            references[key] = validate_reference(row.get("value"), key)
    elif isinstance(value, dict):
        invalid_fields = set(value) - {key for key in value if is_reference_field_code(key)}
        if invalid_fields:
            raise ValueError("user_references keys must be legacy slots or configured field codes")
        references = {key: validate_reference(item, key) for key, item in value.items()}
    else:
        raise ValueError("user_references must be a numbered list or reference field map")
    non_empty = {key: item for key, item in references.items() if item}
    return non_empty or None


def validate_reference(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    if len(value) > MAX_REFERENCE_LENGTH:
        raise ValueError(f"{field} exceeds {MAX_REFERENCE_LENGTH} characters")
    return value.strip()
