"""API for approval policies: list with bypass offers, request automatic handling, approve, disable, review what ran."""

from database import get_db
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, approval_policies
from apps.agents.judgment_routes import READERS, WRITERS, actor_of
from apps.agents.models import ApprovalPolicy, ApprovalPolicyUse
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/agent/approval-policies")


class PolicyChange(BaseModel):
    exception_type: str = Field(min_length=1, max_length=64)
    scope: dict = Field(default_factory=dict)
    mode: str
    max_amount: float | None = None
    daily_cap: int | None = None


class Disable(BaseModel):
    reason: str = Field(min_length=1)


def describe(policy: ApprovalPolicy) -> dict:
    return {
        "id": policy.id,
        "scenario_key": policy.scenario_key,
        "exception_type": policy.exception_type,
        "scope": policy.scope,
        "mode": policy.mode,
        "max_amount": None if policy.max_amount is None else str(policy.max_amount),
        "daily_cap": policy.daily_cap,
        "pending_request": policy.requested_mode == "auto",
        "requested_by": policy.requested_by,
        "approved_by": policy.approved_by,
        "disabled_reason": policy.disabled_reason,
    }


@router.get("")
async def list_policies(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*READERS))
):
    settings = await agent_settings.load(db)
    policies = (
        (
            await db.execute(
                select(ApprovalPolicy).order_by(ApprovalPolicy.exception_type, ApprovalPolicy.id)
            )
        )
        .scalars()
        .all()
    )
    return {
        "bypass_enabled": bool(settings["approval_bypass_enabled"]),
        "policies": [describe(p) for p in policies],
        "offers": await approval_policies.offers(db, settings),
    }


@router.post("")
async def change_policy(
    body: PolicyChange,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    policy = await approval_policies.set_policy(
        db,
        exception_type=body.exception_type,
        scope=body.scope,
        mode=body.mode,
        max_amount=body.max_amount,
        daily_cap=body.daily_cap,
        actor=actor_of(user),
        settings=await agent_settings.load(db),
    )
    await db.commit()
    return describe(policy)


@router.post("/{policy_id}/approve")
async def approve(
    policy_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*WRITERS))
):
    policy = await approval_policies.approve_request(
        db, policy_id, actor_of(user), await agent_settings.load(db)
    )
    await db.commit()
    return describe(policy)


@router.post("/{policy_id}/disable")
async def disable(
    policy_id: str,
    body: Disable,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    policy = await approval_policies.disable_policy(
        db, policy_id, actor_of(user), body.reason.strip()
    )
    await db.commit()
    return describe(policy)


class Undo(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/undo/{case_id}")
async def undo(
    case_id: str,
    body: Undo,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    use = await approval_policies.undo_auto(db, case_id, actor_of(user), body.reason.strip())
    await db.commit()
    return {"case_id": use.case_id, "undone_at": use.undone_at, "undone_by": use.undone_by}


@router.get("/auto-handled")
async def auto_handled(
    limit: int = 100, db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*READERS))
):
    rows = (
        (
            await db.execute(
                select(ApprovalPolicyUse)
                .order_by(ApprovalPolicyUse.used_at.desc())
                .limit(max(1, min(limit, 500)))
            )
        )
        .scalars()
        .all()
    )
    return {
        "uses": [
            {
                "policy_id": u.policy_id,
                "case_id": u.case_id,
                "recommendation_id": u.recommendation_id,
                "amount": str(u.amount),
                "used_at": u.used_at,
                "undone_at": u.undone_at,
                "undone_by": u.undone_by,
            }
            for u in rows
        ]
    }
