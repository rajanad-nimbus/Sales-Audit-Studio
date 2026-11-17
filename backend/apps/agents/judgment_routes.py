"""API for judgment rules: list, read, write by hand, edit, promote, retire, and run the distiller."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, judgment_rules
from apps.agents.models import (
    JudgmentRule,
    JudgmentRuleApplication,
    JudgmentRuleEvidence,
    JudgmentRuleVersion,
)
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/agent/judgment-rules")
READERS = ("analyst", "finance", "it", "admin")
WRITERS = (
    "analyst",
    "admin",
)  # the Sales Auditor decides what the agents learn


class Guidance(BaseModel):
    proposed_disposition: str | None = None
    proposed_action_class: str | None = None
    proposed_workflow: str | None = None
    preferred_cause: str | None = None
    required_evidence: list[str] = Field(default_factory=list)
    handoff: bool = False


class RuleCreate(BaseModel):
    exception_type: str = Field(min_length=1, max_length=64)
    scope: dict = Field(default_factory=dict)
    guidance: Guidance
    text: str


class RuleEdit(BaseModel):
    scope: dict | None = None
    guidance: Guidance | None = None
    text: str | None = None
    change_note: str | None = None


def actor_of(user: dict) -> str:
    return user.get("user") or user.get("role") or "unknown"


async def describe(db, rule: JudgmentRule, *, detail: bool = False) -> dict:
    version = await judgment_rules.current_version(db, rule)
    counts = dict(
        (
            await db.execute(
                select(JudgmentRuleEvidence.relation, func.count())
                .where(JudgmentRuleEvidence.rule_id == rule.id)
                .group_by(JudgmentRuleEvidence.relation)
            )
        ).all()
    )
    out = {
        "id": rule.id,
        "rule_key": rule.rule_key,
        "exception_type": rule.exception_type,
        "state": rule.state,
        "origin": rule.origin,
        "version": rule.current_version,
        "scope": version.scope,
        "guidance": version.guidance,
        "text": version.text,
        "supports": counts.get("supports", 0),
        "contradicts": counts.get("contradicts", 0),
        "created_by": rule.created_by,
        "promoted_by": rule.promoted_by,
        "promoted_at": rule.promoted_at,
    }
    if detail:
        out["versions"] = [
            {
                "version": v.version,
                "text": v.text,
                "edited_by": v.edited_by,
                "edited_at": v.edited_at,
                "note": v.change_note,
            }
            for v in (
                await db.execute(
                    select(JudgmentRuleVersion)
                    .where(JudgmentRuleVersion.rule_id == rule.id)
                    .order_by(JudgmentRuleVersion.version)
                )
            ).scalars()
        ]
        out["cases"] = [
            {"case_id": e.case_id, "relation": e.relation}
            for e in (
                await db.execute(
                    select(JudgmentRuleEvidence)
                    .where(JudgmentRuleEvidence.rule_id == rule.id)
                    .order_by(JudgmentRuleEvidence.recorded_at)
                )
            ).scalars()
        ]
        out["applications"] = [
            {
                "case_id": a.case_id,
                "version": a.rule_version,
                "effect": a.effect,
                "outcome": a.outcome,
            }
            for a in (
                await db.execute(
                    select(JudgmentRuleApplication)
                    .where(JudgmentRuleApplication.rule_id == rule.id)
                    .order_by(JudgmentRuleApplication.applied_at)
                )
            ).scalars()
        ]
    return out


@router.get("")
async def list_rules(
    state: str | None = None,
    exception_type: str | None = None,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role(*READERS)),
):
    if state is not None and state not in judgment_rules.STATES:
        raise HTTPException(422, f"state must be one of {judgment_rules.STATES}")
    query = select(JudgmentRule).order_by(JudgmentRule.created_at.desc(), JudgmentRule.id)
    if state:
        query = query.where(JudgmentRule.state == state)
    if exception_type:
        query = query.where(JudgmentRule.exception_type == exception_type)
    rules = (await db.execute(query.limit(500))).scalars().all()
    totals = dict(
        (
            await db.execute(select(JudgmentRule.state, func.count()).group_by(JudgmentRule.state))
        ).all()
    )
    return {
        "totals": {s: totals.get(s, 0) for s in judgment_rules.STATES},
        "rules": [await describe(db, r) for r in rules],
    }


@router.get("/{rule_id}")
async def read_rule(
    rule_id: str, db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*READERS))
):
    return await describe(db, await judgment_rules.get_rule(db, rule_id), detail=True)


@router.post("")
async def create_rule(
    body: RuleCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    rule = await judgment_rules.create_rule(
        db,
        exception_type=body.exception_type,
        scope=body.scope,
        guidance=body.guidance.model_dump(),
        text=body.text,
        actor=actor_of(user),
    )
    await db.commit()
    return await describe(db, rule, detail=True)


@router.post("/{rule_id}/versions")
async def edit_rule(
    rule_id: str,
    body: RuleEdit,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    rule = await judgment_rules.edit_rule(
        db,
        rule_id,
        scope=body.scope,
        guidance=None if body.guidance is None else body.guidance.model_dump(),
        text=body.text,
        note=body.change_note,
        actor=actor_of(user),
    )
    await db.commit()
    return await describe(db, rule, detail=True)


@router.post("/{rule_id}/promote")
async def promote_rule(
    rule_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*WRITERS))
):
    rule = await judgment_rules.promote_rule(db, rule_id, actor_of(user))
    await db.commit()
    return await describe(db, rule, detail=True)


@router.post("/{rule_id}/retire")
async def retire_rule(
    rule_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*WRITERS))
):
    rule = await judgment_rules.retire_rule(db, rule_id, actor_of(user))
    await db.commit()
    return await describe(db, rule, detail=True)


@router.post("/distill/run")
async def run_distiller(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*WRITERS))
):
    created = await judgment_rules.distill(db, await agent_settings.load(db))
    await db.commit()
    return {"created": [await describe(db, r) for r in created]}
