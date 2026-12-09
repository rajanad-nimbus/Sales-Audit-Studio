"""Check the Sales Audit scenario index for duplicate IDs and stale local links."""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "documents" / "SALES_AUDIT_E2E_APPLICABILITY.md"
SCENARIO_ROW = re.compile(r"^\| (SA-[0-9]{3}[A-Z0-9]*)\s*\|")
MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def scenario_rows(text: str) -> list[tuple[int, str, str]]:
    """Return (line number, scenario ID, row) for the 50-case business matrix."""
    rows = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = SCENARIO_ROW.match(line)
        if match:
            rows.append((line_number, match.group(1), line))
    return rows


def validate_ledger(
    text: str, ledger_path: Path = LEDGER, expected_scenarios: int = 50
) -> list[str]:
    """Return validation errors without treating deliberately shared links as duplicates."""
    errors: list[str] = []
    rows = scenario_rows(text)
    seen: dict[str, int] = {}
    for line_number, scenario_id, row in rows:
        if scenario_id in seen:
            errors.append(
                f"line {line_number}: duplicate {scenario_id} (first listed on line {seen[scenario_id]})"
            )
        else:
            seen[scenario_id] = line_number

        for label, target in MARKDOWN_LINK.findall(row):
            if target.startswith(("https://", "http://", "mailto:", "#")):
                continue
            relative_path = unquote(target.split("#", maxsplit=1)[0])
            if not relative_path:
                continue
            resolved_path = (ledger_path.parent / relative_path).resolve()
            if not resolved_path.exists():
                errors.append(
                    f"line {line_number}: {scenario_id} link {label!r} points to missing {relative_path}"
                )
    if len(rows) != expected_scenarios:
        errors.append(f"expected {expected_scenarios} business scenarios, found {len(rows)}")
    return errors


def local_reference_count(text: str) -> int:
    """Count local file references in business scenario rows."""
    count = 0
    for _, _, row in scenario_rows(text):
        for _, target in MARKDOWN_LINK.findall(row):
            if target.startswith(("https://", "http://", "mailto:", "#")):
                continue
            if unquote(target.split("#", maxsplit=1)[0]):
                count += 1
    return count


def shared_evidence_references(text: str) -> dict[tuple[str, str], list[str]]:
    """List named references intentionally shared by multiple scenario rows."""
    references: dict[tuple[str, str], set[str]] = defaultdict(set)
    for _, scenario_id, row in scenario_rows(text):
        for label, target in MARKDOWN_LINK.findall(row):
            references[(label, target)].add(scenario_id)
    return {
        reference: sorted(scenario_ids)
        for reference, scenario_ids in references.items()
        if len(scenario_ids) > 1
    }


def main() -> int:
    text = LEDGER.read_text(encoding="utf-8")
    rows = scenario_rows(text)
    errors = validate_ledger(text, LEDGER)
    if errors:
        print("Sales Audit scenario ledger check failed:")
        print("\n".join(f"- {error}" for error in errors))
        return 1
    print(
        f"Sales Audit scenario ledger check passed: {len(rows)} unique IDs, "
        f"{local_reference_count(text)} local references checked."
    )
    shared = shared_evidence_references(text)
    if shared:
        print(f"Shared evidence references for reviewer awareness ({len(shared)}):")
        for (label, target), scenario_ids in sorted(shared.items()):
            print(f"- {label} -> {', '.join(scenario_ids)} ({target})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
