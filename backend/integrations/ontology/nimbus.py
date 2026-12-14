"""Deterministic policy gate and rule-based Investigation/Resolution/Validation agents."""

import uuid
from decimal import Decimal

from apps.audit.models import AuditEvent
from apps.cases.models import (
    EvidenceConflict,
    EvidenceSnapshot,
    Finding,
    PolicyEvaluation,
    Recommendation,
    ValidationObligation,
    Workflow,
)
from model_base import utcnow

from integrations.ontology import ontology

POLICY_VERSION = "policy-v1.1"


def policy_limits():
    """Autonomy limits from the approved ontology release. Raises AuditRulesUnavailable without one."""
    from integrations.ontology.ontology_integration import integration

    return integration.audit_controls()


def agent_level(exception_type: str) -> str:
    """collect, propose or act for a failure class: the approved release's choice, else the default.

    Without an approved release the documented defaults apply, so the store-day agent keeps working
    on exact duplicates exactly as before; a release that sets a class to a lower level takes effect
    at once.
    """
    from integrations.ontology.audit_controls import AuditRulesUnavailable, default_level

    try:
        return policy_limits().level_for(exception_type)
    except AuditRulesUnavailable:
        return default_level(exception_type)


SLA_HOURS = {"Critical": 4, "High": 24, "Normal": 72}


def sla_due(priority: str):
    from datetime import timedelta

    return utcnow() + timedelta(hours=SLA_HOURS.get(priority, 72))


def audit(
    db,
    event_type,
    case_id,
    object_type,
    object_id,
    description,
    actor="system",
    after=None,
    before=None,
    event_id=None,
):
    from integrations.ontology.ontology_integration import integration

    after = {"ontology_context": integration.provenance(), **(after or {})}
    event = AuditEvent(
        id=event_id or str(uuid.uuid4()),
        event_type=event_type,
        actor=actor,
        object_type=object_type,
        object_id=object_id,
        case_id=case_id,
        action_description=description,
        before_state=before,
        after_state=after,
    )
    db.add(event)
    return event


def investigate(
    db,
    case,
    exceptions,
    evidence_by_requirement,
    narrative=None,
    agent_run_id=None,
    evidence_findings=None,
):
    """Create an evidence-backed investigation from records retrieved by the caller.

    The agent never treats an ontology requirement as evidence by itself. Each
    complete snapshot contains source or configuration identifiers that support it.
    """
    inv_id = f"INV-{uuid.uuid4().hex[:8].upper()}"
    primary = exceptions[0] if exceptions else None
    etype = primary.exception_type if primary else "UNKNOWN"
    od = ontology.get(etype)
    required = od["evidence"] if od else ontology.DEFAULT_EVIDENCE

    complete = 0
    open_conflict_count = 0
    supported_cause_observed = False
    inconclusive_cause_observed = False
    product_code_suppressed_by_pos = False
    suppression_source_ids = set()
    for req in required:
        # A `missing` record explains a gap (e.g. a tax code absent from Foundation data); it is not evidence.
        gaps = [r for r in evidence_by_requirement.get(req, []) if r.get("missing")]
        records = [r for r in evidence_by_requirement.get(req, []) if not r.get("missing")]
        truncated = any(r.get("truncated", False) for r in records)
        stale = any(r.get("stale", False) for r in records)
        incomplete = truncated or stale or bool(gaps)
        status = "Partial" if records and incomplete else "Complete" if records else "Unavailable"
        gap_reason = "; ".join(dict.fromkeys(r["reason"] for r in gaps if r.get("reason")))
        if records and not incomplete:
            complete += 1
        source_details = [
            {
                key: record.get(key)
                for key in (
                    "source_record_id",
                    "transaction_id",
                    "source_type",
                    "payment_reference",
                    "decision",
                    "decision_type",
                    "authority_check",
                    "actor",
                    "decided_at",
                    "rationale",
                )
                if record.get(key) is not None
            }
            for record in records
            if record.get("source_system") == "Reconciliation Match"
        ]
        visible_ids = {
            record[key]
            for record in records
            for key in (
                "source_record_id",
                "transaction_id",
                "record_id",
                "event_id",
                "rule_id",
                "total_id",
            )
            if isinstance(record.get(key), str) and record.get(key)
        }
        linked_findings = []
        for finding in evidence_findings or []:
            if not isinstance(finding, dict):
                continue
            cited_ids = [
                value
                for value in finding.get("cited_ids", [])
                if isinstance(value, str) and value in visible_ids
            ]
            observation = str(finding.get("reasoning", finding.get("observation", ""))).strip()
            if not cited_ids or not observation:
                continue
            verdict = finding.get("verdict")
            if verdict not in {"supported", "contradicted", "inconclusive"}:
                verdict = "inconclusive"
            linked_findings.append(
                {
                    "cause": str(finding.get("cause") or "Unknown cause")[:200],
                    "verdict": verdict,
                    "observation": observation[:2000],
                    "cited_ids": cited_ids,
                    "evidence_type": req,
                    "producer": str(finding.get("producer") or "investigation-agent")[:100],
                    "model": str(finding["model"])[:100]
                    if isinstance(finding.get("model"), str)
                    else None,
                }
            )
        supported_cause_observed = supported_cause_observed or any(
            finding["verdict"] == "supported" for finding in linked_findings
        )
        inconclusive_cause_observed = inconclusive_cause_observed or any(
            finding["verdict"] == "inconclusive" for finding in linked_findings
        )
        if req == "Transaction detail":
            suppression_findings = [
                finding
                for finding in linked_findings
                if finding["cause"]
                in {
                    "POS item status suppressed Product code",
                    "POS status or source mapping suppressed the Product code",
                }
                and finding["verdict"] == "supported"
            ]
            product_code_suppressed_by_pos = bool(suppression_findings)
            suppression_source_ids.update(
                cited_id
                for finding in suppression_findings
                for cited_id in finding["cited_ids"]
            )
        human_assertions = [
            {
                "source_record_id": record["source_record_id"],
                "cause": record["asserted_cause"],
                "verdict": record["asserted_verdict"],
                "observation": record.get("human_observation", ""),
                "reference": record.get("human_reference"),
                "producer": record.get("source_system", "Human reviewer"),
            }
            for record in records
            if record.get("asserted_cause")
            and record.get("asserted_verdict") in {"supported", "contradicted", "inconclusive"}
        ]

        def record_conflict(conflict_type, cause, left, right, requirement=req):
            nonlocal open_conflict_count
            conflict_id = str(uuid.uuid4())
            db.add(
                EvidenceConflict(
                    id=conflict_id,
                    case_id=case.id,
                    investigation_id=inv_id,
                    requirement=requirement,
                    conflict_type=conflict_type,
                    cause=cause,
                    left_evidence=left,
                    right_evidence=right,
                    status="Open",
                    created_at=utcnow(),
                )
            )
            open_conflict_count += 1

        seen_conflicts = set()
        for index, left in enumerate(linked_findings):
            for right in linked_findings[index + 1 :]:
                if (
                    left["cause"].strip().casefold() != right["cause"].strip().casefold()
                    or {left["verdict"], right["verdict"]} != {"supported", "contradicted"}
                    or left["producer"] == right["producer"]
                ):
                    continue
                key = tuple(sorted((left["producer"], right["producer"]))) + (
                    left["cause"].casefold(),
                )
                if key in seen_conflicts:
                    continue
                seen_conflicts.add(key)
                record_conflict("agent_source", left["cause"], left, right)

        for human in human_assertions:
            for agent_finding in linked_findings:
                if (
                    human["cause"].strip().casefold()
                    != agent_finding["cause"].strip().casefold()
                    or human["verdict"] == agent_finding["verdict"]
                ):
                    continue
                key = (
                    "human",
                    human["source_record_id"],
                    agent_finding["producer"],
                    human["cause"].casefold(),
                )
                if key in seen_conflicts:
                    continue
                seen_conflicts.add(key)
                record_conflict("human_agent", human["cause"], agent_finding, human)
        db.add(
            EvidenceSnapshot(
                id=str(uuid.uuid4()),
                case_id=case.id,
                exception_id=primary.id if primary else "",
                evidence_type=req,
                evidence_status=status,
                source_system=records[0]["source_system"] if records else "Unavailable",
                evidence_data={
                    "requirement": req,
                    "retrieved_by": inv_id,
                    "ontology": ontology.ONTOLOGY_VERSION,
                    "source_record_ids": [r["source_record_id"] for r in records],
                    "canonical_transaction_ids": [
                        r["transaction_id"] for r in records if r.get("transaction_id")
                    ],
                    "source_records_truncated": truncated,
                    "source_records_stale": stale,
                    **({"source_details": source_details} if source_details else {}),
                    **({"findings": linked_findings} if linked_findings else {}),
                    **({"human_assertions": human_assertions} if human_assertions else {}),
                    **({"reason": gap_reason} if gap_reason else {}),
                },
                retrieved_at=utcnow(),
            )
        )
    required_count = len(required) + int(product_code_suppressed_by_pos)
    if product_code_suppressed_by_pos:
        db.add(
            EvidenceSnapshot(
                id=str(uuid.uuid4()),
                case_id=case.id,
                exception_id=primary.id if primary else "",
                evidence_type="Recovered POS Product code",
                evidence_status="Partial",
                source_system="POS",
                evidence_data={
                    "requirement": "Recovered POS Product code",
                    "retrieved_by": inv_id,
                    "ontology": ontology.ONTOLOGY_VERSION,
                    "source_record_ids": sorted(suppression_source_ids),
                    "related_source_record_ids": sorted(suppression_source_ids),
                    "reason": "The linked source record confirms the Product code was suppressed.",
                    "next_action": "Wait for the corrected source record to be synchronized, then refresh and revalidate.",
                },
                retrieved_at=utcnow(),
            )
        )
    case.evidence_completeness = int((complete / required_count) * 100) if required_count else 100

    amount = sum((e.exception_amount for e in exceptions), Decimal("0"))
    complete_investigation = complete == required_count
    stale_requirements = [
        req
        for req in required
        if any(r.get("stale", False) for r in evidence_by_requirement.get(req, []))
    ]
    suppression_rationale = (
        "The linked POS record confirms its NOT_FOR_SALE status suppressed the Product code. "
        "Product-table existence and effective status at sale time still need verification. "
        "The POS status or source mapping must be corrected so the synchronized source record "
        "includes the Product code, then refresh and revalidate. Do not set up or replace a Product "
        "until the code is recovered and checked against receipt evidence. If that code is valid but "
        "absent, the Product steward must create it in ERP and sync it; if it conflicts with receipt evidence, propose an approved "
        "line correction. Then re-audit and recalculate Store Day totals."
    )
    suppression_workflow = (
        "Correct the POS status or source mapping so the synchronized source record includes the "
        "Product code -> refresh and revalidate. Do not set up or replace a Product until the code "
        "is recovered and checked against receipt evidence. If the code is valid but absent, the "
        "Product steward must create it in ERP and sync it; if it conflicts with receipt evidence, "
        "propose an approved line correction "
        "-> re-audit and recalculate Store Day totals"
    )
    if complete_investigation and open_conflict_count:
        case.investigation_status, case.status = "Conflict", "In Review"
        rationale = (
            f"{open_conflict_count} current evidence conflict(s) need a reviewer to choose a side."
        )
        conclusion = (
            f"{(od['label'] if od else etype)} has conflicting evidence requiring human review."
        )
        finding_type, confidence = "Evidence Conflict", "Low"
    elif complete_investigation:
        case.investigation_status, case.status = "Ready for Decision", "In Review"
        rationale = narrative or "All required evidence was retrieved from linked source records."
        conclusion = f"{(od['label'] if od else etype)} has {complete} linked evidence items covering {amount}."
        # Evidence completeness is not proof of the suspected cause. The narrative and
        # cited specialist hypotheses carry the actual assessment; this row only summarizes
        # coverage and must not imply a supported conclusion or high causal confidence.
        finding_type, confidence = "Evidence Summary", "Not assessed"
    else:
        case.investigation_status, case.status = "Awaiting Evidence", "Open"
        rationale = (
            suppression_rationale
            if etype == "SKU_NOT_FOUND" and product_code_suppressed_by_pos
            else (
                "Current store-day totals are stale; re-total the store day before disposition."
                if stale_requirements
                else "Required evidence is unavailable or incomplete; the evidence does not support a disposition."
            )
        )
        conclusion = (
            f"{(od['label'] if od else etype)} is awaiting "
            f"{required_count - complete} required evidence item(s)."
        )
        finding_type, confidence = "Evidence Gap", "Low"
    db.add(
        Finding(
            id=str(uuid.uuid4()),
            case_id=case.id,
            investigation_id=inv_id,
            conclusion=conclusion,
            finding_type=finding_type,
            confidence=confidence,
            supporting_rationale=rationale,
        )
    )

    if open_conflict_count:
        disp, aclass, mode, workflow = (
            "Escalation",
            "Manual Review",
            "amount",
            "Resolve conflicting evidence and record the review rationale",
        )
    elif etype == "SKU_NOT_FOUND" and product_code_suppressed_by_pos:
        disp, aclass, mode, workflow = (
            "Awaiting Source Data",
            "Source Sync Recheck",
            "zero",
            suppression_workflow,
        )
    elif not complete_investigation:
        disp, aclass, mode, workflow = (
            "Awaiting Source Data",
            "Source Sync Recheck",
            "zero",
            "Re-total the store day and rerun the comparison"
            if stale_requirements
            else "Await corrected or synchronized source data, then re-evaluate the finding",
        )
    elif od:
        disp, aclass, mode, workflow = od["disposition"]
    else:
        disp, aclass, mode, workflow = (
            "Escalation",
            "Manual Review",
            "amount",
            "Route to specialist team",
        )
    if complete_investigation and agent_level(etype) == "collect":
        # Collect level: the agent has gathered the evidence and stops. It proposes no
        # class-specific resolution, only a hand-off to a person.
        disp, aclass, mode, workflow = (
            "Escalation",
            "Manual Review",
            "amount",
            "Route to specialist team",
        )
    rec = Recommendation(
        id=str(uuid.uuid4()),
        case_id=case.id,
        investigation_id=inv_id,
        disposition_type=disp,
        action_class=aclass,
        expected_workflow=workflow,
        financial_impact=Decimal("0") if mode == "zero" else amount,
        confidence=(
            "High"
            if complete_investigation
            and not (inconclusive_cause_observed and not supported_cause_observed)
            else "Low"
        ),
    )
    db.add(rec)
    audit(
        db,
        "INVESTIGATION_COMPLETED",
        case.id,
        "Case",
        case.id,
        f"Investigation {inv_id} produced {disp} recommendation ({ontology.ONTOLOGY_VERSION})",
        actor="investigation-agent",
        after={
            "investigation_id": inv_id,
            "recommendation_id": rec.id,
            "recommendation_action": rec.action_class,
            "agent_run_id": agent_run_id,
        },
    )
    return rec


def evaluate_policy(db, case, rec, approved_rule_codes=frozenset()):
    """Gate recommendations on source readiness, human approval, or configured permission."""
    reasons = []
    limits = policy_limits()
    if getattr(case, "amount_needs_review", False):
        outcome = "AwaitingSourceData"
        reasons.append("Case amounts require finance review")
    elif case.evidence_completeness < 100:
        outcome = "AwaitingSourceData"
        reasons.append("Required source data is incomplete")
    elif case.currency != limits.limit_currency:
        outcome = "RequireHuman"
        reasons.append(
            f"Autonomy thresholds are defined in {limits.limit_currency}; review cases with other or unknown currencies individually"
        )
    elif (
        rec.disposition_type == "Timing"
        and rec.financial_impact == 0
        and case.total_exception_amount <= limits.timing_autonomy_limit
    ):
        outcome = "Permit"
        reasons.append("Timing classification with no financial movement within autonomy limit")
    elif rec.financial_impact > limits.autonomy_limit or rec.disposition_type == "Correction":
        outcome = "RequireHuman"
        reasons.append("Financial correction or amount above autonomy limit")
    else:
        outcome = "RequireHuman"
        reasons.append("Default: human authorization required")
    applied = sorted(
        set(approved_rule_codes)
        & {
            "NSA-EVIDENCE-REQUIRED",
            "NSA-APPROVAL-BOUND",
            "NSA-VALIDATION-CLOSE",
            "NSA-FINANCIAL-DETERMINISM",
            "NSA-STALE-EVIDENCE",
            "NSA-APPROVAL-AUTHORITY",
        }
    )
    if applied:
        reasons.append(f"Approved ontology control references: {', '.join(applied)}")
    ev = PolicyEvaluation(
        id=str(uuid.uuid4()),
        case_id=case.id,
        recommendation_id=rec.id,
        rule_version=POLICY_VERSION,
        outcome=outcome,
        reasons={"reasons": reasons, "approved_ontology_rules": applied},
    )
    db.add(ev)
    audit(
        db,
        "POLICY_EVALUATED",
        case.id,
        "Recommendation",
        rec.id,
        f"Policy outcome: {outcome}",
        actor="policy-engine",
        after={"reasons": reasons},
    )
    return ev


def start_workflow(db, case, rec):
    wf = Workflow(
        id=str(uuid.uuid4()),
        case_id=case.id,
        recommendation_id=rec.id,
        workflow_type=rec.disposition_type,
        state="Pending",
        definition_version="wf-v1.0",
        current_step="Record approved action completion",
    )
    db.add(wf)
    case.status = "Resolving"
    audit(
        db,
        "WORKFLOW_STARTED",
        case.id,
        "Workflow",
        wf.id,
        f"{rec.disposition_type} workflow dispatched",
        actor="orchestrator",
    )
    return wf


def record_action_completion(db, case, wf, actor="unknown"):
    """Record a user's completed action and open independent validation.

    External actions are not dispatched by this gateway yet. The actor is the
    Finance/IT user attesting that they completed the approved step elsewhere.
    """
    wf.state = "Reported"
    wf.current_step = "Awaiting validation"
    case.status = "Pending Validation"
    ob = ValidationObligation(
        id=str(uuid.uuid4()),
        case_id=case.id,
        workflow_id=wf.id,
        expected_observation=f"{wf.workflow_type} outcome visible in downstream systems",
        due_window_hours=24,
        verification_rule="Fresh evidence matches promised result",
    )
    db.add(ob)
    audit(
        db,
        "ACTION_REPORTED",
        case.id,
        "Workflow",
        wf.id,
        "Approved action completion reported; awaiting independent validation",
        actor=actor,
    )
    return ob


def validate(
    db,
    case,
    wf,
    ob,
    evidence_records,
    rationale: str | None = None,
    actor: str = "validation-agent",
):
    """Close only when a fresh, linked observation is available for verification."""
    if not evidence_records:
        ob.status, ob.verification_result = "Waiting", "EvidenceUnavailable"
        audit(
            db,
            "VALIDATION_WAITING",
            case.id,
            "ValidationObligation",
            ob.id,
            "Validation evidence unavailable; waiting",
            actor="validation-agent",
        )
        return ob
    ob.status, ob.verification_result = "Complete", "Verified"
    wf.state, wf.current_step = "Completed", "Closed"
    case.status, case.investigation_status = "Closed", "Resolved"
    after = {"source_record_ids": [r["source_record_id"] for r in evidence_records]}
    if rationale:
        after["rationale"] = rationale
    audit(
        db,
        "VALIDATION_VERIFIED",
        case.id,
        "ValidationObligation",
        ob.id,
        "Outcome verified from fresh linked source evidence",
        actor=actor,
        after=after,
    )
    return ob


def waive_validation(db, case, wf, ob, rationale: str, actor: str):
    """Auditor override: close the case without fresh evidence, recording who and why."""
    ob.status, ob.verification_result = "Complete", "Waived"
    wf.state, wf.current_step = "Completed", "Closed"
    case.status, case.investigation_status = "Closed", "Resolved"
    audit(
        db,
        "VALIDATION_WAIVED",
        case.id,
        "ValidationObligation",
        ob.id,
        "Validation waived by auditor override without fresh source evidence",
        actor=actor,
        after={"rationale": rationale, "waived": True},
    )
    return ob
