"""Keep the optional Ontology Studio draft aligned with live Sales Audit boundaries."""

import ast
from pathlib import Path


EXTENSION = Path(__file__).resolve().parents[4] / "ontology" / "extend_sales_audit.py"


def _literal(name: str):
    tree = ast.parse(EXTENSION.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not defined in {EXTENSION}")


def test_ontology_draft_uses_only_current_business_roles_and_fallbacks():
    personas = _literal("PERSONAS")
    roles = {persona[2] for persona in personas if persona[3] == "human"}

    assert roles == {"finance", "analyst", "viewer", "it", "admin"}
    assert {persona[1] for persona in personas if persona[3] == "human"} == {
        "Finance",
        "Sales Auditor",
        "Viewer (read-only fallback)",
        "IT Admin",
        "Platform Administrator",
    }


def test_evidence_gap_process_waits_for_source_sync_without_manual_request_actions():
    processes = _literal("PROCESSES")
    evidence_flow = next(process for process in processes if process[0] == "EVIDENCE")
    label, target, steps = evidence_flow[1:]

    assert label == "Re-evaluate after source data sync"
    assert target == "SourceRecord"
    assert [actor for actor, _ in steps] == [
        "NSA-INGESTOR",
        "NSA-RECONCILIATION",
        "NSA-INVESTIGATOR",
        "NSA-ANALYST",
    ]
    assert not any(
        "request the missing evidence" in step.lower()
        or "provide or reject evidence" in step.lower()
        for _, step in steps
    )
    assert "No manual evidence request or evidence provision actions" in next(
        persona[4] for persona in _literal("PERSONAS") if persona[0] == "NSA-ANALYST"
    )
    policy = next(persona for persona in _literal("PERSONAS") if persona[0] == "NSA-POLICY")
    assert "awaiting source data" in policy[4].lower()
    assert "RequestEvidence" not in policy[4]


def test_ontology_draft_keeps_erp_foundation_data_out_of_direct_sales_audit_edits():
    it_admin = next(persona for persona in _literal("PERSONAS") if persona[0] == "NSA-IT")
    duties = it_admin[4]

    assert "reviewed batch or upload sync" in duties
    assert "do not directly edit Product or Store records" in duties
