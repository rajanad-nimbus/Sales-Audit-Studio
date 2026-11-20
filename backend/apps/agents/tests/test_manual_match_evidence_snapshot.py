"""Manual reconciliation evidence stays inspectable after an agent investigation."""

from decimal import Decimal
from types import SimpleNamespace as NS

from integrations.ontology import nimbus, ontology


class FakeDb:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


def test_investigation_snapshot_preserves_manual_match_decision_details(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(nimbus, "agent_level", lambda _exception_type: "propose")
    exception_type = "SHOPIFY_REFUND_MANUAL_REVIEW"
    required = ontology.get(exception_type)["evidence"]
    evidence = {
        requirement: [
            {
                "source_system": "Reconciliation Match",
                "source_record_id": "match-1",
                "transaction_id": "shopify-order-1",
                "source_type": "Reconciliation Match",
                "payment_reference": "ORDER-1024",
                "decision": "Approved",
                "decision_type": "Shopify to POS",
                "authority_check": "FinanceApproval",
                "actor": "finance.reviewer@example.test",
                "decided_at": "2026-12-01T10:30:00+00:00",
                "rationale": "The source order matched the POS sale.",
            }
        ]
        if requirement == "Manual reconciliation decision"
        else [
            {
                "source_system": "Shopify",
                "source_record_id": f"source-{index}",
                "transaction_id": f"transaction-{index}",
            }
        ]
        for index, requirement in enumerate(required)
    }
    case = NS(
        id="case-1",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("25.00"),
        currency="USD",
    )
    exception = NS(
        id="exception-1",
        exception_type=exception_type,
        exception_amount=Decimal("25.00"),
    )
    db = FakeDb()

    nimbus.investigate(db, case, [exception], evidence)

    snapshot = next(
        row
        for row in db.added
        if getattr(row, "evidence_type", None) == "Manual reconciliation decision"
    )
    assert snapshot.evidence_data["source_record_ids"] == ["match-1"]
    assert snapshot.evidence_data["source_details"] == [
        {
            "source_record_id": "match-1",
            "transaction_id": "shopify-order-1",
            "source_type": "Reconciliation Match",
            "payment_reference": "ORDER-1024",
            "decision": "Approved",
            "decision_type": "Shopify to POS",
            "authority_check": "FinanceApproval",
            "actor": "finance.reviewer@example.test",
            "decided_at": "2026-12-01T10:30:00+00:00",
            "rationale": "The source order matched the POS sale.",
        }
    ]
