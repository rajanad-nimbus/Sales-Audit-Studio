"""Approval policy: which scenarios a person must approve, and which the agent may handle itself.

Every scenario needs a person by default. Moving one to auto is a request that a different person approves, it carries
limits (an amount per case and a daily cap), and it is ignored whenever the evidence is not clean. Narrowing a policy
takes effect immediately. The deterministic policy gate (`evaluate_policy`) is separate and always still runs.
"""

import hashlib
import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException
from integrations.ontology import nimbus
from sqlalchemy import func, select

from apps.agents.judgment_rules import NOT_READY, band_of, scope_for_band, scope_matches
from apps.agents.models import ApprovalPolicy, ApprovalPolicyUse, DecisionSignal
from apps.cases.models import Case, EvidenceConflict, HumanDecision, Recommendation, Workflow

MODES = ("needs_approval", "auto")


def scenario_key(exception_type: str, scope: dict) -> str:
    raw = exception_type + "|" + json.dumps(scope or {}, sort_keys=True)
    return "P-" + hashlib.sha1(raw.encode()).hexdigest()[:10].upper()  # noqa: S324 - an identifier, not a secret


def _audit(db, action: str, policy: ApprovalPolicy, actor: str, description: str, **after) -> None:
    nimbus.audit(
        db,
        action,
        None,
        "ApprovalPolicy",
        policy.id,
        description,
        actor=actor,
        after={"mode": policy.mode, "requested_mode": policy.requested_mode, **after},
    )


async def get_policy(db, policy_id: str) -> ApprovalPolicy:
    policy = (
        await db.execute(
            select(ApprovalPolicy).where(ApprovalPolicy.id == policy_id).with_for_update()
        )
    ).scalar_one_or_none()
    if policy is None:
        raise HTTPException(404, "Policy not found")
    return policy


async def set_policy(
    db,
    *,
    exception_type: str,
    scope: dict,
    mode: str,
    max_amount,
    daily_cap: int | None,
    actor: str,
    settings: dict,
) -> ApprovalPolicy:
    """Create or change a scenario's policy. Needs approval applies at once; auto waits for a second person."""
    if mode not in MODES:
        raise HTTPException(422, f"mode must be one of {MODES}")
    if mode == "auto" and (max_amount is None or daily_cap is None):
        raise HTTPException(
            422, "An automatic policy needs a maximum amount per case and a daily cap"
        )
    if max_amount is not None and Decimal(str(max_amount)) < 0:
        raise HTTPException(422, "The maximum amount cannot be negative")
    if daily_cap is not None and daily_cap < 0:
        raise HTTPException(422, "The daily cap cannot be negative")
    key = scenario_key(exception_type, scope)
    policy = (
        await db.execute(
            select(ApprovalPolicy).where(ApprovalPolicy.scenario_key == key).with_for_update()
        )
    ).scalar_one_or_none()
    if policy is None:
        policy = ApprovalPolicy(
            id=str(uuid.uuid4()),
            scenario_key=key,
            exception_type=exception_type,
            scope=scope or {},
            updated_by=actor,
        )
        db.add(policy)
    limits = {
        "max_amount": None if max_amount is None else Decimal(str(max_amount)),
        "daily_cap": daily_cap,
    }
    widening = policy.mode == "auto" and (
        (limits["max_amount"] or Decimal("0")) > (policy.max_amount or Decimal("0"))
        or (limits["daily_cap"] or 0) > (policy.daily_cap or 0)
    )
    policy.updated_by = actor
    if mode == "needs_approval":
        policy.mode, policy.requested_mode, policy.requested_by, policy.requested_at = (
            "needs_approval",
            None,
            None,
            None,
        )
        policy.max_amount, policy.daily_cap = limits["max_amount"], limits["daily_cap"]
        _audit(
            db,
            "APPROVAL_POLICY_NARROWED",
            policy,
            actor,
            f"scenario {key} set to needs approval by {actor}",
        )
    elif policy.mode == "auto" and not widening:
        policy.max_amount, policy.daily_cap = limits["max_amount"], limits["daily_cap"]
        _audit(
            db,
            "APPROVAL_POLICY_LIMITS_NARROWED",
            policy,
            actor,
            f"scenario {key} limits lowered by {actor}",
        )
    else:
        # Widening autonomy: remember the requested limits and wait for a different person.
        policy.max_amount, policy.daily_cap = limits["max_amount"], limits["daily_cap"]
        if widening:
            policy.mode = "needs_approval"
        policy.requested_mode, policy.requested_by, policy.requested_at = (
            "auto",
            actor,
            datetime.now(UTC),
        )
        _audit(
            db,
            "APPROVAL_POLICY_AUTO_REQUESTED",
            policy,
            actor,
            f"scenario {key} auto-handling requested by {actor}",
            **limits_for_audit(limits),
        )
        if not settings.get("bypass_requires_second_approver", True):
            await approve_request(db, policy.id, actor, settings, same_person_ok=True)
    await db.flush()
    return policy


def limits_for_audit(limits: dict) -> dict:
    return {
        "max_amount": None if limits["max_amount"] is None else str(limits["max_amount"]),
        "daily_cap": limits["daily_cap"],
    }


async def approve_request(
    db, policy_id: str, actor: str, settings: dict, *, same_person_ok: bool = False
) -> ApprovalPolicy:
    policy = await get_policy(db, policy_id)
    if policy.requested_mode != "auto":
        raise HTTPException(409, "There is no pending request for this scenario")
    if actor == policy.requested_by and not same_person_ok:
        raise HTTPException(403, "A different person must approve automatic handling")
    policy.mode, policy.requested_mode = "auto", None
    policy.approved_by, policy.approved_at, policy.disabled_reason = actor, datetime.now(UTC), None
    _audit(
        db,
        "APPROVAL_POLICY_AUTO_APPROVED",
        policy,
        actor,
        f"scenario {policy.scenario_key} auto-handling approved by {actor}",
    )
    await db.flush()
    return policy


async def disable_policy(db, policy_id: str, actor: str, reason: str) -> ApprovalPolicy:
    """Back to needs approval at once. Anyone who may change policies may do this, and no second person is needed."""
    policy = await get_policy(db, policy_id)
    policy.mode, policy.requested_mode, policy.requested_by, policy.requested_at = (
        "needs_approval",
        None,
        None,
        None,
    )
    policy.disabled_reason, policy.updated_by = reason, actor
    _audit(
        db,
        "APPROVAL_POLICY_DISABLED",
        policy,
        actor,
        f"scenario {policy.scenario_key} back to needs approval: {reason}",
    )
    await db.flush()
    return policy


async def _auto_uses_today(db, policy: ApprovalPolicy, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (
        await db.execute(
            select(func.count())
            .select_from(ApprovalPolicyUse)
            .where(ApprovalPolicyUse.policy_id == policy.id, ApprovalPolicyUse.used_at >= start)
        )
    ).scalar_one()


async def evaluate(
    db, case, exception_type: str, rec, settings: dict, *, now: datetime | None = None
) -> dict:
    """Decide how a recommendation is approved. Returns {mode, reasons, policy_id}; never changes anything."""
    now = now or datetime.now(UTC)
    reasons: list[str] = []
    policies = (
        (
            await db.execute(
                select(ApprovalPolicy).where(
                    ApprovalPolicy.exception_type == exception_type, ApprovalPolicy.mode == "auto"
                )
            )
        )
        .scalars()
        .all()
    )
    policy = next(
        (
            p
            for p in policies
            if scope_matches(
                p.scope or {},
                amount=case.total_exception_amount,
                currency=case.currency,
                store_id=case.store_id,
            )
        ),
        None,
    )
    if policy is None:
        return {
            "mode": "needs_approval",
            "reasons": ["No automatic policy covers this scenario"],
            "policy_id": None,
        }
    if not settings.get("approval_bypass_enabled"):
        reasons.append("Automatic handling is switched off")
    amount = abs(Decimal(case.total_exception_amount or 0))
    if policy.max_amount is not None and amount > policy.max_amount:
        reasons.append(f"Amount {amount} is above the {policy.max_amount} limit")
    if policy.daily_cap is not None and await _auto_uses_today(db, policy, now) >= policy.daily_cap:
        reasons.append("The daily cap has been reached")
    if rec.confidence != "High":
        reasons.append("The investigation is not high confidence")
    if rec.disposition_type in NOT_READY:
        reasons.append("The agent is asking for evidence or a person")
    if getattr(case, "investigation_status", None) != "Ready for Decision":
        reasons.append("The investigation is not ready for a decision")
    if getattr(case, "evidence_completeness", 0) < 100:
        reasons.append("Required evidence is incomplete")
    if getattr(case, "amount_needs_review", False):
        reasons.append("Case amounts need review")
    open_conflicts = (
        await db.execute(
            select(func.count())
            .select_from(EvidenceConflict)
            .where(EvidenceConflict.case_id == case.id, EvidenceConflict.status == "Open")
        )
    ).scalar_one()
    if open_conflicts:
        reasons.append("Evidence sources conflict")
    rate = float(settings.get("auto_review_sample_rate") or 0)
    if rate and int(hashlib.sha256(str(case.id).encode()).hexdigest(), 16) % 10000 < rate * 10000:
        reasons.append("Picked for a spot check")
    if reasons:
        return {"mode": "needs_approval", "reasons": reasons, "policy_id": policy.id}
    return {"mode": "auto", "reasons": [], "policy_id": policy.id}


async def record_use(db, policy_id: str, case, rec) -> ApprovalPolicyUse:
    use = ApprovalPolicyUse(
        id=str(uuid.uuid4()),
        policy_id=policy_id,
        case_id=case.id,
        recommendation_id=rec.id,
        amount=abs(Decimal(case.total_exception_amount or 0)),
    )
    db.add(use)
    nimbus.audit(
        db,
        "APPROVAL_POLICY_AUTO_HANDLED",
        case.id,
        "Recommendation",
        rec.id,
        f"Recommendation handled automatically under policy {policy_id}",
        actor="investigation-agent",
        after={"policy_id": policy_id},
    )
    await db.flush()
    return use


async def offers(db, settings: dict, *, now: datetime | None = None) -> list[dict]:
    """Scenarios approved enough times, unchanged, with no override, that might be handled automatically."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=int(settings["bypass_offer_window_days"]))
    signals = (
        (await db.execute(select(DecisionSignal).where(DecisionSignal.decided_at >= since)))
        .scalars()
        .all()
    )
    groups: dict[tuple, list[DecisionSignal]] = defaultdict(list)
    for signal in signals:
        groups[(signal.exception_type, band_of(signal.amount))].append(signal)
    existing = {
        p.scenario_key
        for p in (
            await db.execute(select(ApprovalPolicy).where(ApprovalPolicy.mode == "auto"))
        ).scalars()
    }
    found = []
    for (exception_type, band), members in sorted(
        groups.items(), key=lambda item: (item[0][0], str(item[0][1]))
    ):
        scope = scope_for_band(band)
        if scenario_key(exception_type, scope) in existing:
            continue
        outcomes = {
            (s.disposition_type, s.action_class) for s in members if s.decision == "Approved"
        }
        clean = all(s.decision == "Approved" for s in members) and len(outcomes) == 1
        if clean and len(members) >= settings["bypass_offer_min_approvals"]:
            (disposition, action) = next(iter(outcomes))
            found.append(
                {
                    "exception_type": exception_type,
                    "scope": scope,
                    "approvals": len(members),
                    "disposition": disposition,
                    "action_class": action,
                    "largest_amount": str(max(abs(s.amount) for s in members)),
                }
            )
    return found


AUTO_ACTOR = "approval-policy"


async def auto_handle(
    db, case, exception_type: str, rec, settings: dict
) -> ApprovalPolicyUse | None:
    """Approve a recommendation without a person when an approved policy allows it and the evidence is clean.

    It does what a person's approval does: the deterministic policy gate runs, the recommendation is approved and a
    workflow is opened. The step outside the system (the correction itself) is still reported by a person, so an
    automatic approval stays reversible until then. A gate result of AwaitingSourceData always stops it.
    """
    if rec.status != "Proposed":
        return None
    verdict = await evaluate(db, case, exception_type, rec, settings)
    if verdict["mode"] != "auto":
        return None
    from integrations.ontology.ontology_integration import integration as ontology_integration

    gate = nimbus.evaluate_policy(db, case, rec, await ontology_integration.refresh())
    if gate.outcome in ("AwaitingSourceData", "RequestEvidence", "Block"):
        return None
    decision = HumanDecision(
        id=str(uuid.uuid4()),
        case_id=case.id,
        recommendation_id=rec.id,
        decision_type="Recommendation",
        decision="Approved",
        actor=AUTO_ACTOR,
        override_reason=f"Handled automatically under policy {verdict['policy_id']}",
        authority_check=gate.outcome,
    )
    db.add(decision)
    rec.status = "Approved"
    nimbus.start_workflow(db, case, rec)
    await db.flush()
    # No decision signal: a decision the agent made itself must never count as auditor evidence for learning.
    return await record_use(db, verdict["policy_id"], case, rec)


async def undo_auto(db, case_id: str, actor: str, reason: str) -> ApprovalPolicyUse:
    """Reverse an automatic approval while its workflow has not started: the case returns to the auditor."""
    use = (
        await db.execute(
            select(ApprovalPolicyUse)
            .where(ApprovalPolicyUse.case_id == case_id, ApprovalPolicyUse.undone_at.is_(None))
            .order_by(ApprovalPolicyUse.used_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if use is None:
        raise HTTPException(404, "No automatic handling to undo for this case")
    workflow = (
        await db.execute(
            select(Workflow).where(Workflow.recommendation_id == use.recommendation_id)
        )
    ).scalar_one_or_none()
    if workflow is None or workflow.state != "Pending":
        raise HTTPException(
            409, "The action has already been reported, so it can no longer be undone"
        )
    rec = await db.get(Recommendation, use.recommendation_id)
    case = await db.get(Case, case_id)
    rec.status = "Proposed"
    workflow.state = "Cancelled"
    workflow.current_step = "Undone by a person"
    case.status = "Open"
    use.undone_at = datetime.now(UTC)
    use.undone_by = actor
    use.undo_reason = reason
    nimbus.audit(
        db,
        "APPROVAL_POLICY_AUTO_UNDONE",
        case.id,
        "Recommendation",
        rec.id,
        f"Automatic handling undone by {actor}: {reason}",
        actor=actor,
        after={"policy_id": use.policy_id},
    )
    await db.flush()
    return use
