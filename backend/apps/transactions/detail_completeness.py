"""Helpers for comparing canonical item lines with explicit source expectations."""

import json


def expected_line_count_from_source_payload(payload: bytes | str) -> int | None:
    """Read only an explicit, nonnegative expected_line_count from a stored POS/OMS payload."""
    try:
        record = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    expected = record.get("expected_line_count")
    nested_payload = record.get("payload")
    if expected is None and isinstance(nested_payload, dict):
        expected = nested_payload.get("expected_line_count")
    if isinstance(expected, str) and expected.strip().isdigit():
        expected = int(expected.strip())
    return expected if type(expected) is int and expected >= 0 else None
