"""The organized review pack for one case: why it opened, what the agent concluded, which learned rules shaped the
recommendation, and whether the approval policy would let it run without a person."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, approval_policies, judgment_rules
from apps.agents.decision_signals import exception_type_of
from apps.agents.judgment_routes import READERS
from apps.agents.models import ApprovalPolicyUse, JudgmentRule, JudgmentRuleApplication
from apps.cases.models import Case, EvidenceConflict, Finding, Recommendation
from apps.cases.models import Exception as CaseException
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/agent/case-pack")


@router.get("/{case_id}")
async def case_pack(
    case_id: str, db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*READERS))
):
    case = await db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "Case not found")
    exception_type = await exception_type_of(db, case)
    exceptions = (
        (await db.execute(select(CaseException).where(CaseException.case_id == case_id)))
        .scalars()
        .all()
    )
    findings = (
        (
            await db.execute(
                select(Finding).where(Finding.case_id == case_id).order_by(Finding.created_at)
            )
        )
        .scalars()
        .all()
    )
    rec = (
        await db.execute(
            select(Recommendation)
            .where(Recommendation.case_id == case_id)
            .order_by(Recommendation.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    conflicts = (
        (
            await db.execute(
                select(EvidenceConflict).where(
                    EvidenceConflict.case_id == case_id, EvidenceConflict.status == "Open"
                )
            )
        )
        .scalars()
        .all()
    )
    applied = []
    if rec is not None:
        for app in (
            await db.execute(
                select(JudgmentRuleApplication).where(
                    JudgmentRuleApplication.recommendation_id == rec.id
                )
            )
        ).scalars():
            rule = await db.get(JudgmentRule, app.rule_id)
            version = await judgment_rules.current_version(db, rule)
            applied.append(
                {
                    "rule_id": rule.id,
                    "version": app.rule_version,
                    "effect": app.effect,
                    "outcome": app.outcome,
                    "text": version.text,
                }
            )
    approval = None
    auto_use = None
    if rec is not None:
        approval = await approval_policies.evaluate(
            db, case, exception_type, rec, await agent_settings.load(db)
        )
        auto_use = (
            await db.execute(
                select(ApprovalPolicyUse).where(ApprovalPolicyUse.recommendation_id == rec.id)
            )
        ).scalar_one_or_none()
    return {
        "case_id": case_id,
        "exception_type": exception_type,
        "rule_checks": [
            {
                "rule_id": e.detection_rule_id,
                "rule_name": e.detection_rule_name,
                "amount": str(e.exception_amount),
                "severity": e.severity,
                "status": e.status,
            }
            for e in exceptions
        ],
        "findings": [
            {
                "conclusion": f.conclusion,
                "confidence": f.confidence,
                "rationale": f.supporting_rationale,
            }
            for f in findings
        ],
        "recommendation": rec
        and {
            "id": rec.id,
            "disposition": rec.disposition_type,
            "action_class": rec.action_class,
            "workflow": rec.expected_workflow,
            "confidence": rec.confidence,
            "status": rec.status,
        },
        "evidence": {
            "completeness": case.evidence_completeness,
            "open_conflicts": [{"requirement": c.requirement, "cause": c.cause} for c in conflicts],
        },
        "learned_rules": applied,
        "approval": approval,
        "handled_automatically": auto_use is not None,
    }
