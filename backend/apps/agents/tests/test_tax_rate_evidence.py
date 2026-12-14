"""A tax case's "Tax rates" evidence comes from Foundation tax codes and names any code it lacks."""

from decimal import Decimal
from types import SimpleNamespace as NS

from apps.agents.investigation_service import (
    CaseSourceRows,
    evidence_for_requirement,
    tax_rate_evidence,
)
from integrations.ontology import nimbus, ontology


def lookup(*tax_codes):
    return {"business_date": "2026-12-07", "tax_codes": list(tax_codes)}


def known(code="STANDARD", reference_id="ref-standard"):
    return {
        "tax_code": code,
        "status": "active",
        "reference_id": reference_id,
        "configuration": {"rate": "0.0500"},
        "rate_status": "present",
        "effective_date_status": "applicable",
    }


def undated(code="TX", reference_id="ref-tx"):
    return {**known(code, reference_id), "effective_date_status": "not_recorded"}


def unknown(code="DSTRCT"):
    return {
        "tax_code": code,
        "status": "not_found_in_available_references",
        "reference_id": None,
        "configuration": {},
        "rate_status": "not_recorded",
        "effective_date_status": "not_recorded",
    }


def test_a_known_tax_code_with_a_rate_is_evidence():
    assert tax_rate_evidence(lookup(known())) == [
        {
            "source_record_id": "ref-standard",
            "source_system": "Foundation tax codes",
            "tax_code": "STANDARD",
            "rate": "0.0500",
        }
    ]


def test_each_unusable_tax_code_is_named_and_not_counted_as_evidence():
    inactive = {**known("OLD", "ref-old"), "status": "inactive"}
    no_rate = {**known("NORATE", "ref-norate"), "configuration": {}, "rate_status": "not_recorded"}
    expired = {**known("EXPIRED", "ref-expired"), "effective_date_status": "not_applicable"}
    records = tax_rate_evidence(lookup(unknown(), inactive, no_rate, expired))
    assert all(record["missing"] for record in records)
    assert tax_rate_evidence(lookup(undated()))[0]["reason"] == (
        "Tax code TX has no effective dates in Foundation data, so its rate on 2026-12-07 "
        "is not established"
    )
    assert [record["reason"] for record in records] == [
        "Tax code DSTRCT is not in Foundation data",
        "Tax code OLD is inactive in Foundation data",
        "Tax code NORATE has no rate in Foundation data",
        "Tax code EXPIRED is not effective on 2026-12-07",
    ]


def test_the_tax_rates_requirement_reads_foundation_tax_codes():
    assert ontology.EVIDENCE_SOURCES["Tax rates"] == {"tax_code_references": True}
    rows = CaseSourceRows((), tax_code_references=lookup(known()))
    assert [r["source_record_id"] for r in evidence_for_requirement("Tax rates", rows)] == [
        "ref-standard"
    ]
    assert evidence_for_requirement("Tax rates", CaseSourceRows(())) == []
    assert tax_rate_evidence({"error": "list_transactions first"}) == []


class FakeDb:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


def investigate_tax_case(monkeypatch, tax_records):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(nimbus, "agent_level", lambda _exception_type: "propose")
    required = ontology.get("TAX_MISMATCH")["evidence"]
    evidence = {
        requirement: tax_records
        if requirement == "Tax rates"
        else [{"source_system": "POS", "source_record_id": f"pos-{index}", "transaction_id": "t1"}]
        for index, requirement in enumerate(required)
    }
    case = NS(
        id="case-1",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("0.80"),
        currency="USD",
    )
    exception = NS(
        id="exception-1", exception_type="TAX_MISMATCH", exception_amount=Decimal("0.80")
    )
    db = FakeDb()
    nimbus.investigate(db, case, [exception], evidence)
    snapshot = next(r for r in db.added if getattr(r, "evidence_type", None) == "Tax rates")
    return snapshot, case


def test_a_missing_tax_code_makes_the_snapshot_say_which_reference_to_load(monkeypatch):
    snapshot, case = investigate_tax_case(monkeypatch, tax_rate_evidence(lookup(unknown())))
    assert snapshot.evidence_status == "Unavailable"
    assert snapshot.evidence_data["reason"] == "Tax code DSTRCT is not in Foundation data"
    assert snapshot.evidence_data["source_record_ids"] == []
    assert case.evidence_completeness < 100


def test_one_missing_code_among_known_ones_leaves_the_evidence_partial(monkeypatch):
    records = tax_rate_evidence(lookup(known(), unknown()))
    snapshot, _case = investigate_tax_case(monkeypatch, records)
    assert snapshot.evidence_status == "Partial"
    assert snapshot.evidence_data["source_record_ids"] == ["ref-standard"]
    assert snapshot.evidence_data["reason"] == "Tax code DSTRCT is not in Foundation data"


def test_known_tax_codes_complete_the_requirement(monkeypatch):
    snapshot, case = investigate_tax_case(monkeypatch, tax_rate_evidence(lookup(known())))
    assert snapshot.evidence_status == "Complete"
    assert "reason" not in snapshot.evidence_data
    assert case.evidence_completeness == 100
