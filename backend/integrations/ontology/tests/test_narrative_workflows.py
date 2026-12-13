"""Narrative workflows through investigate() and the policy gate, with the narratives' figures."""

from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from integrations.ontology import audit_controls, nimbus, ontology


class FakeDb:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


def work(exception_type, amount, *, complete, monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    needed = ontology.get(exception_type)["evidence"]
    given = needed if complete else needed[:1]
    evidence = {
        req: [{"source_system": "POS", "source_record_id": "r", "transaction_id": "t"}]
        for req in given
    }
    case = NS(
        id="c",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal(amount),
        currency="USD",
    )
    exception = NS(id="e", exception_type=exception_type, exception_amount=Decimal(amount))
    db = FakeDb()
    rec = nimbus.investigate(db, case, [exception], evidence)
    case.evidence_completeness = 100 if complete else 60
    return case, rec, nimbus.evaluate_policy(db, case, rec)


def test_duplicate_sales_guidance_preserves_sales_until_authorized_confirmation():
    workflow = ontology.get("DUPLICATE_SALES")["disposition"][3]

    assert "Keep both sales in Store Day totals while identity is uncertain" in workflow
    assert "If evidence confirms a duplicate, apply the approved disposition" in workflow
    assert "refresh audit" in workflow
    assert "re-total the Store Day" in workflow
    assert "ledger" not in workflow.lower()
    assert "GL" not in workflow


def test_amount_mismatch_guidance_stops_at_audited_store_day_totals():
    workflow = ontology.get("AMOUNT_MISMATCH")["disposition"][3]

    assert "unique payment reference and currency" in workflow
    assert "payment settlement owner" in workflow
    assert "Correct source data only after evidence and approval" in workflow
    assert "refresh audit" in workflow
    assert "recalculate Store Day totals" in workflow
    assert "ledger" not in workflow.lower()
    assert "GL" not in workflow


def test_no_sale_candidates_do_not_accuse_or_attribute_motive():
    causes = ontology.get("NOSALE_EXCESS")["known_causes"]

    assert causes == [
        "Recorded operational reason (requires corroboration)",
        "Unexplained repeated drawer openings (requires human review)",
    ]
    assert all(term not in " ".join(causes).lower() for term in ("theft", "fraud", "training"))


def test_missing_tender_requires_payment_detail_before_case_evidence_is_complete():
    assert ontology.get("TENDER_MISSING")["evidence"] == [
        "POS journal",
        "Transaction detail",
        "Tender/payment evidence",
    ]


def test_scenario_1_timing_difference_above_the_limit_goes_to_a_person(monkeypatch):
    _, rec, policy = work("TIMING_DIFFERENCE", "550", complete=True, monkeypatch=monkeypatch)
    assert rec.disposition_type == "Timing"
    assert policy.outcome == "RequireHuman"


def test_scenario_1_timing_difference_within_the_limit_is_permitted(monkeypatch):
    _, rec, policy = work("TIMING_DIFFERENCE", "100", complete=True, monkeypatch=monkeypatch)
    assert rec.disposition_type == "Timing"
    assert policy.outcome == "Permit"


def test_missing_refund_confirmation_keeps_policy_from_approving(monkeypatch):
    _, _, policy = work("MISSING_REFUND", "94.22", complete=False, monkeypatch=monkeypatch)
    assert policy.outcome == "AwaitingSourceData"


@pytest.mark.parametrize(
    "exception_type",
    [
        "FUTURE_DATED_TRANSACTION",
        "RETURN_LINK_UNRESOLVED",
        "TENDER_MISSING",
        "DISCOUNT_EXCEEDS_TRANSACTION",
        "NEGATIVE_SELLING_PRICE",
    ],
)
def test_source_correction_workflows_describe_sync_without_evidence_requests(exception_type):
    workflow = ontology.get(exception_type)["disposition"][3].lower()

    assert "request" not in workflow
    assert "source" in workflow
    assert "sync" in workflow or "synchronized" in workflow


@pytest.mark.parametrize("exception_type", ["GL_VARIANCE", "MISSING_GL_POSTING"])
def test_finance_posting_references_are_handoffs_not_sales_audit_adjustments(exception_type):
    definition = ontology.get(exception_type)

    assert definition["label"] == "Finance Posting Reference"
    assert definition["family"] == "Finance Handoff"
    assert definition["exposure"] == "zero"
    assert definition["known_causes"] == []
    assert "Audited totals export reference" in definition["evidence"]
    assert definition["disposition"][:3] == ["Escalation", "Manual Review", "zero"]
    assert "Finance confirms ledger posting" in definition["disposition"][3]
    assert "re-export" not in definition["disposition"][3].lower()
    assert audit_controls.default_level(exception_type) == "collect"


def test_truncated_source_evidence_remains_partial_and_waits_for_source_data(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    exception_type = "UNMATCHED_SALE"
    needed = ontology.get(exception_type)["evidence"]
    evidence = {
        requirement: [
            {
                "source_system": "Processor"
                if "Processor" in requirement or "Authorization" in requirement
                else "POS",
                "source_record_id": f"record-{index}",
                "transaction_id": f"transaction-{index}",
                "truncated": index == 0,
            }
        ]
        for index, requirement in enumerate(needed)
    }
    case = NS(
        id="truncated-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("20"),
        currency="USD",
    )
    exception = NS(
        id="truncated-exception",
        exception_type=exception_type,
        exception_amount=Decimal("20"),
    )
    db = FakeDb()

    recommendation = nimbus.investigate(db, case, [exception], evidence)

    assert case.investigation_status == "Awaiting Evidence"
    assert case.status == "Open"
    assert case.evidence_completeness < 100
    assert recommendation.disposition_type == "Awaiting Source Data"
    partial = next(row for row in db.added if getattr(row, "evidence_status", None) == "Partial")
    assert partial.evidence_data["source_records_truncated"] is True


def test_missing_product_pos_suppression_recommends_revalidation_without_closing_case(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    evidence = {
        "Transaction detail": [
            {
                "source_system": "POS",
                "source_record_id": "pos-source-1",
                "transaction_id": "transaction-1",
            }
        ]
    }
    case = NS(
        id="missing-product-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("24.50"),
        currency="USD",
    )
    exception = NS(
        id="missing-product-exception",
        exception_type="SKU_NOT_FOUND",
        exception_amount=Decimal("24.50"),
    )
    db = FakeDb()

    recommendation = nimbus.investigate(
        db,
        case,
        [exception],
        evidence,
        evidence_findings=[
            {
                "cause": "POS status or source mapping suppressed the Product code",
                "verdict": "supported",
                "reasoning": "POS marked the item NOT_FOR_SALE and omitted its Product code.",
                "cited_ids": ["pos-source-1"],
                "producer": "evidence-validation-fallback",
            }
        ],
    )

    assert case.investigation_status == "Awaiting Evidence"
    assert case.status == "Open"
    assert case.evidence_completeness < 100
    assert recommendation.disposition_type == "Awaiting Source Data"
    workflow = recommendation.expected_workflow.lower()
    assert "correct the pos status or source mapping" in workflow
    assert "synchronized source record includes the product code" in workflow
    assert "do not set up or replace a product until the code is recovered" in workflow
    assert "product steward must create it in erp and sync it" in workflow
    assert "request" not in workflow
    assert "if it conflicts with receipt evidence, propose an approved line correction" in workflow
    assert "create it in the product table" not in workflow
    assert (
        "re-audit and recalculate Store Day totals".lower()
        in workflow
    )
    finding = next(row for row in db.added if getattr(row, "finding_type", None) == "Evidence Gap")
    assert "Product-table existence" in finding.supporting_rationale
    assert (
        "do not set up or replace a product until the code is recovered"
        in finding.supporting_rationale.lower()
    )
    snapshot = next(
        row for row in db.added if getattr(row, "evidence_type", None) == "Transaction detail"
    )
    assert snapshot.evidence_data["findings"][0]["cited_ids"] == ["pos-source-1"]


def test_pos_suppression_stays_incomplete_even_when_all_base_evidence_was_retrieved(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    evidence = {
        requirement: [
            {
                "source_system": "POS" if requirement == "Transaction detail" else "ERP",
                "source_record_id": (
                    "pos-source-1" if requirement == "Transaction detail" else "catalog-snapshot-1"
                ),
                "transaction_id": "transaction-1",
            }
        ]
        for requirement in ontology.get("SKU_NOT_FOUND")["evidence"]
    }
    case = NS(
        id="suppressed-code-complete-base-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("24.50"),
        currency="USD",
    )
    exception = NS(
        id="suppressed-code-complete-base-exception",
        exception_type="SKU_NOT_FOUND",
        exception_amount=Decimal("24.50"),
    )
    db = FakeDb()

    recommendation = nimbus.investigate(
        db,
        case,
        [exception],
        evidence,
        evidence_findings=[
            {
                "cause": "POS status or source mapping suppressed the Product code",
                "verdict": "supported",
                "reasoning": "POS marked the item NOT_FOR_SALE and omitted its Product code.",
                "cited_ids": ["pos-source-1"],
                "producer": "evidence-validation-fallback",
            }
        ],
    )

    assert case.investigation_status == "Awaiting Evidence"
    assert case.status == "Open"
    assert case.evidence_completeness < 100
    assert recommendation.disposition_type == "Awaiting Source Data"
    assert recommendation.confidence == "Low"
    assert "do not set up or replace a product until the code is recovered" in (
        recommendation.expected_workflow.lower()
    )
    missing = next(
        row
        for row in db.added
        if getattr(row, "evidence_type", None) == "Recovered POS Product code"
    )
    assert missing.evidence_status == "Partial"
    assert missing.evidence_data["source_record_ids"] == ["pos-source-1"]


def test_complete_product_evidence_with_inconclusive_cause_is_only_an_evidence_summary(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    required = ontology.get("SKU_NOT_FOUND")["evidence"]
    evidence = {
        requirement: [
            {
                "source_system": "POS" if requirement == "Transaction detail" else "ERP",
                "source_record_id": f"source-{index}",
                "transaction_id": "transaction-1",
            }
        ]
        for index, requirement in enumerate(required)
    }
    case = NS(
        id="product-inconclusive-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("50"),
        currency="USD",
    )
    exception = NS(
        id="product-inconclusive-exception",
        exception_type="SKU_NOT_FOUND",
        exception_amount=Decimal("50"),
    )
    db = FakeDb()

    recommendation = nimbus.investigate(
        db,
        case,
        [exception],
        evidence,
        narrative=(
            "Product absence remains inconclusive because the source Product code and "
            "sale-date status have not been verified."
        ),
        evidence_findings=[
            {
                "cause": "Product missing from the Product table",
                "verdict": "inconclusive",
                "reasoning": "The ERP snapshot does not establish Product status on the sale date.",
                "cited_ids": ["source-1"],
                "producer": "specialist:item_master",
            }
        ],
    )

    finding = next(row for row in db.added if isinstance(row, nimbus.Finding))
    assert case.investigation_status == "Ready for Decision"
    assert finding.finding_type == "Evidence Summary"
    assert finding.confidence == "Not assessed"
    assert "2 linked evidence items covering 50" in finding.conclusion
    assert "inconclusive" in finding.supporting_rationale
    assert recommendation.confidence == "Low"


def test_completed_investigation_audit_links_exact_agent_run_and_recommendation(monkeypatch):
    audit_events = []
    monkeypatch.setattr(
        nimbus,
        "audit",
        lambda *args, **kwargs: audit_events.append((args, kwargs)),
    )
    needed = ontology.get("TIMING_DIFFERENCE")["evidence"]
    evidence = {
        requirement: [
            {"source_system": "Processor", "source_record_id": f"r-{i}", "transaction_id": f"t-{i}"}
        ]
        for i, requirement in enumerate(needed)
    }
    case = NS(
        id="linked-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("10"),
        currency="USD",
    )
    exception = NS(
        id="linked-exception", exception_type="TIMING_DIFFERENCE", exception_amount=Decimal("10")
    )
    rec = nimbus.investigate(FakeDb(), case, [exception], evidence, agent_run_id="agent-run-exact")

    completed = next(call for call in audit_events if call[0][1] == "INVESTIGATION_COMPLETED")
    assert completed[1]["after"] == {
        "investigation_id": rec.investigation_id,
        "recommendation_id": rec.id,
        "recommendation_action": rec.action_class,
        "agent_run_id": "agent-run-exact",
    }


def test_agent_observations_attach_only_to_the_evidence_snapshot_they_cite(monkeypatch):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    required = ontology.get("TIMING_DIFFERENCE")["evidence"]
    evidence = {
        required[0]: [{"source_system": "POS", "source_record_id": "pos-source"}],
        required[1]: [{"source_system": "Processor", "source_record_id": "processor-source"}],
    }
    case = NS(
        id="c",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("10"),
        currency="USD",
    )
    exception = NS(id="e", exception_type="TIMING_DIFFERENCE", exception_amount=Decimal("10"))

    db = FakeDb()
    nimbus.investigate(
        db,
        case,
        [exception],
        evidence,
        evidence_findings=[
            {
                "cause": "Processor delay",
                "verdict": "supported",
                "reasoning": "The processor event is delayed.",
                "cited_ids": ["processor-source", "unrelated-id"],
                "producer": "specialist:payment_settlement",
                "model": "test-model",
            }
        ],
    )
    snapshots = {row.evidence_type: row for row in db.added if hasattr(row, "evidence_type")}
    assert "findings" not in snapshots[required[0]].evidence_data
    assert snapshots[required[1]].evidence_data["findings"] == [
        {
            "cause": "Processor delay",
            "verdict": "supported",
            "observation": "The processor event is delayed.",
            "cited_ids": ["processor-source"],
            "evidence_type": required[1],
            "producer": "specialist:payment_settlement",
            "model": "test-model",
        }
    ]


@pytest.mark.parametrize(
    ("human_verdict", "expected_status", "expected_conflicts"),
    [
        ("contradicted", "Conflict", 1),
        ("inconclusive", "Conflict", 1),
        ("supported", "Ready for Decision", 0),
    ],
)
def test_human_assessment_conflicts_with_a_different_agent_verdict(
    monkeypatch, human_verdict, expected_status, expected_conflicts
):
    monkeypatch.setattr(nimbus, "audit", lambda *args, **kwargs: None)
    required = ontology.get("TIMING_DIFFERENCE")["evidence"]
    evidence = {
        requirement: [{"source_system": "Processor", "source_record_id": f"source-{index}"}]
        for index, requirement in enumerate(required)
    }
    evidence[required[0]].append(
        {
            "source_system": "Human review",
            "source_record_id": "human-item-1",
            "human_observation": "Reviewed the settlement detail.",
            "asserted_cause": "Processor delay",
            "asserted_verdict": human_verdict,
        }
    )
    case = NS(
        id="conflict-case",
        evidence_completeness=0,
        investigation_status="",
        status="",
        total_exception_amount=Decimal("10"),
        currency="USD",
    )
    exception = NS(
        id="conflict-exception", exception_type="TIMING_DIFFERENCE", exception_amount=Decimal("10")
    )
    db = FakeDb()

    recommendation = nimbus.investigate(
        db,
        case,
        [exception],
        evidence,
        evidence_findings=[
            {
                "cause": "Processor delay",
                "verdict": "supported",
                "reasoning": "The cited settlement is still pending.",
                "cited_ids": ["human-item-1"],
                "producer": "specialist:payment_settlement",
            }
        ],
    )

    conflicts = [row for row in db.added if isinstance(row, nimbus.EvidenceConflict)]
    assert len(conflicts) == expected_conflicts
    assert case.investigation_status == expected_status
    assert case.evidence_completeness == 100
    assert recommendation.disposition_type == ("Escalation" if expected_conflicts else "Timing")
    if human_verdict == "inconclusive":
        assert conflicts[0].conflict_type == "human_agent"
        assert conflicts[0].left_evidence["verdict"] == "supported"
        assert conflicts[0].right_evidence["verdict"] == "inconclusive"


@pytest.mark.parametrize("etype", ["MISSING_REFUND", "TIMING_DIFFERENCE"])
def test_complete_evidence_never_asks_for_more(etype, monkeypatch):
    _, _, policy = work(etype, "94.22", complete=True, monkeypatch=monkeypatch)
    assert policy.outcome != "RequestEvidence"
