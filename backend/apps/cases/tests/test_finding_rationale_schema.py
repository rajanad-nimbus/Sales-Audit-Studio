from datetime import UTC, datetime
from types import SimpleNamespace

from apps.cases.schemas import Finding, FindingCreate


def test_finding_response_keeps_the_stored_supporting_rationale():
    rationale = "POS-101 declares 115.00 USD; CAP-88 records 100.00 USD."
    row = SimpleNamespace(
        id="finding-1",
        case_id="case-1",
        investigation_id="investigation-1",
        conclusion="The tender totals differ.",
        finding_type="Supported Finding",
        confidence="High",
        supporting_rationale=rationale,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
    )

    assert Finding.model_validate(row).supporting_rationale == rationale


def test_finding_create_defaults_rationale_for_legacy_manual_creation():
    finding = FindingCreate(
        case_id="case-1",
        investigation_id="investigation-1",
        conclusion="A reviewer recorded a finding.",
        finding_type="Operational Note",
        confidence="Low",
    )

    assert finding.supporting_rationale == ""
