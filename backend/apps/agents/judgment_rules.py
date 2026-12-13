"""Judgment rules: guidance learned from auditor decisions that steers an agent's recommendation.

A judgment rule never opens a case (audit rules do that), never decides one, and never skips the policy gate.
A learned rule starts as a Candidate; only a person makes it Active. States: Candidate, Active, Review, Retired.
"""

import hashlib
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException
from integrations.ontology import nimbus
from sqlalchemy import select

from apps.agents.models import (
    DecisionSignal,
    JudgmentRule,
    JudgmentRuleApplication,
    JudgmentRuleEvidence,
    JudgmentRuleVersion,
)

STATES = ("Candidate", "Active", "Review", "Retired")
# Amount bands the distiller scopes a pattern to: (minimum, maximum) in the case currency; None means open-ended.
BANDS = ((Decimal("0"), Decimal("10")), (Decimal("10"), Decimal("100")), (Decimal("100"), None))

Drafter = Callable[[dict], Awaitable[str | None]]


def band_of(amount: Decimal) -> tuple[Decimal, Decimal | None]:
    amount = abs(Decimal(amount or 0))
    for low, high in BANDS:
        if amount >= low and (high is None or amount < high):
            return low, high
    return BANDS[-1]


def scope_for_band(band: tuple[Decimal, Decimal | None]) -> dict:
    low, high = band
    return {"amount_min": float(low), "amount_max": None if high is None else float(high)}


def scope_matches(
    scope: dict, *, amount: Decimal, currency: str | None, store_id: str | None
) -> bool:
    """Does a case fall inside a rule's scope? A missing condition matches everything."""
    amount = abs(Decimal(amount or 0))
    if scope.get("amount_min") is not None and amount < Decimal(str(scope["amount_min"])):
        return False
    if scope.get("amount_max") is not None and amount >= Decimal(str(scope["amount_max"])):
        return False
    if scope.get("currencies") and currency not in scope["currencies"]:
        return False
    return not (scope.get("store_ids") and store_id not in scope["store_ids"])


def template_text(group: dict) -> str:
    low, high = group["band"]
    amounts = f"{low:g} and above" if high is None else f"{low:g} to under {high:g}"
    return (
        f"For {group['exception_type']} cases of {amounts}, auditors usually approve "
        f"{group['disposition_type']} ({group['action_class']}): {group['support']} of "
        f"{group['total']} recent decisions agreed."
    )


def rule_key(exception_type: str, scope: dict, guidance: dict) -> str:
    raw = "|".join(
        [
            exception_type,
            str(scope.get("amount_min")),
            str(scope.get("amount_max")),
            str(guidance.get("proposed_disposition")),
            str(guidance.get("proposed_action_class")),
        ]
    )
    return "J-" + hashlib.sha1(raw.encode()).hexdigest()[:10].upper()  # noqa: S324 - an identifier, not a secret


def _audit(db, action: str, rule: JudgmentRule, actor: str, description: str, **after) -> None:
    nimbus.audit(
        db,
        action,
        None,
        "JudgmentRule",
        rule.id,
        description,
        actor=actor,
        after={"state": rule.state, **after},
    )


async def create_rule(
    db,
    *,
    exception_type: str,
    scope: dict,
    guidance: dict,
    text: str,
    actor: str,
    origin: str = "manual",
) -> JudgmentRule:
    text = (text or "").strip()
    if not text:
        raise HTTPException(422, "A rule needs a readable statement")
    key = rule_key(exception_type, scope, guidance)
    if (
        await db.execute(select(JudgmentRule).where(JudgmentRule.rule_key == key))
    ).scalar_one_or_none():
        raise HTTPException(409, "A rule with this scope and guidance already exists")
    rule = JudgmentRule(
        id=str(uuid.uuid4()),
        rule_key=key,
        exception_type=exception_type,
        origin=origin,
        state="Candidate",
        created_by=actor,
    )
    db.add(rule)
    await db.flush()
    db.add(
        JudgmentRuleVersion(
            id=str(uuid.uuid4()),
            rule_id=rule.id,
            version=1,
            scope=scope,
            guidance=guidance,
            text=text,
            edited_by=actor,
        )
    )
    _audit(db, "JUDGMENT_RULE_CREATED", rule, actor, f"{origin} rule {key} created by {actor}")
    await db.flush()
    return rule


async def get_rule(db, rule_id: str) -> JudgmentRule:
    rule = (
        await db.execute(select(JudgmentRule).where(JudgmentRule.id == rule_id).with_for_update())
    ).scalar_one_or_none()
    if rule is None:
        raise HTTPException(404, "Rule not found")
    return rule


async def current_version(db, rule: JudgmentRule) -> JudgmentRuleVersion:
    return (
        await db.execute(
            select(JudgmentRuleVersion).where(
                JudgmentRuleVersion.rule_id == rule.id,
                JudgmentRuleVersion.version == rule.current_version,
            )
        )
    ).scalar_one()


async def edit_rule(
    db,
    rule_id: str,
    *,
    scope: dict | None,
    guidance: dict | None,
    text: str | None,
    note: str | None,
    actor: str,
) -> JudgmentRule:
    """An edit adds a version; older versions never change. A promoted rule must be promoted again to take effect."""
    rule = await get_rule(db, rule_id)
    if rule.state == "Retired":
        raise HTTPException(409, "A retired rule cannot be edited")
    before = await current_version(db, rule)
    new_text = (text if text is not None else before.text).strip()
    if not new_text:
        raise HTTPException(422, "A rule needs a readable statement")
    rule.current_version += 1
    db.add(
        JudgmentRuleVersion(
            id=str(uuid.uuid4()),
            rule_id=rule.id,
            version=rule.current_version,
            scope=before.scope if scope is None else scope,
            guidance=before.guidance if guidance is None else guidance,
            text=new_text,
            change_note=note,
            edited_by=actor,
        )
    )
    if rule.state in ("Active", "Review"):
        rule.state = "Candidate"
        rule.promoted_by = rule.promoted_at = None
    _audit(
        db,
        "JUDGMENT_RULE_EDITED",
        rule,
        actor,
        f"rule {rule.rule_key} edited to v{rule.current_version} by {actor}",
    )
    await db.flush()
    return rule


async def promote_rule(db, rule_id: str, actor: str) -> JudgmentRule:
    rule = await get_rule(db, rule_id)
    if rule.state not in ("Candidate", "Review"):
        raise HTTPException(409, f"A {rule.state} rule cannot be promoted")
    rule.state, rule.promoted_by, rule.promoted_at = "Active", actor, datetime.now(UTC)
    _audit(
        db, "JUDGMENT_RULE_PROMOTED", rule, actor, f"rule {rule.rule_key} made Active by {actor}"
    )
    await db.flush()
    return rule


async def retire_rule(db, rule_id: str, actor: str) -> JudgmentRule:
    rule = await get_rule(db, rule_id)
    if rule.state == "Retired":
        raise HTTPException(409, "The rule is already retired")
    rule.state, rule.retired_by, rule.retired_at = "Retired", actor, datetime.now(UTC)
    _audit(db, "JUDGMENT_RULE_RETIRED", rule, actor, f"rule {rule.rule_key} retired by {actor}")
    await db.flush()
    return rule


async def distill(
    db, settings: dict, *, drafter: Drafter | None = None, now: datetime | None = None
) -> list[JudgmentRule]:
    """Turn repeated, agreeing decisions into Candidate rules. Counting decides; a drafter only words the rule.

    Groups recent decisions by exception type and amount band. The dominant approved (disposition, action) becomes a
    Candidate when enough decisions back it and enough of the group agrees. Existing rules are never changed here,
    except that matching decisions are linked to them as evidence.
    """
    now = now or datetime.now(UTC)
    since = now - timedelta(days=int(settings["distill_window_days"]))
    signals = (
        (
            await db.execute(
                select(DecisionSignal)
                .where(DecisionSignal.decided_at >= since)
                .order_by(DecisionSignal.id)
            )
        )
        .scalars()
        .all()
    )
    groups: dict[tuple, list[DecisionSignal]] = defaultdict(list)
    for signal in signals:
        if signal.decision in ("Approved", "Rejected"):
            groups[(signal.exception_type, band_of(signal.amount))].append(signal)
    created = []
    for (exception_type, band), members in sorted(
        groups.items(), key=lambda item: (item[0][0], str(item[0][1]))
    ):
        approved = defaultdict(list)
        for signal in members:
            if signal.decision == "Approved":
                approved[(signal.disposition_type, signal.action_class)].append(signal)
        if not approved:
            continue
        (disposition, action), backing = max(
            approved.items(), key=lambda item: (len(item[1]), item[0])
        )
        support, total = len(backing), len(members)
        scope = scope_for_band(band)
        guidance = {"proposed_disposition": disposition, "proposed_action_class": action}
        workflows = [signal.expected_workflow for signal in backing if signal.expected_workflow]
        if workflows:  # the wording most of the backing decisions shared
            guidance["proposed_workflow"] = max(sorted(set(workflows)), key=workflows.count)
        if (
            support < settings["distill_min_support"]
            or support / total < settings["distill_min_agreement"]
        ):
            continue
        key = rule_key(exception_type, scope, guidance)
        rule = (
            await db.execute(select(JudgmentRule).where(JudgmentRule.rule_key == key))
        ).scalar_one_or_none()
        if rule is None:
            group = {
                "exception_type": exception_type,
                "band": band,
                "disposition_type": disposition,
                "action_class": action,
                "support": support,
                "total": total,
            }
            text = (await drafter(group) if drafter else None) or template_text(group)
            rule = await create_rule(
                db,
                exception_type=exception_type,
                scope=scope,
                guidance=guidance,
                text=text,
                actor="distiller",
                origin="learned",
            )
            created.append(rule)
        for signal in members:
            relation = (
                "supports"
                if (signal.decision, signal.disposition_type, signal.action_class)
                == (
                    "Approved",
                    disposition,
                    action,
                )
                else "contradicts"
            )
            await add_evidence(db, rule, signal, relation)
    await db.flush()
    return created


async def add_evidence(db, rule: JudgmentRule, signal: DecisionSignal, relation: str) -> bool:
    exists = (
        await db.execute(
            select(JudgmentRuleEvidence.id).where(
                JudgmentRuleEvidence.rule_id == rule.id,
                JudgmentRuleEvidence.decision_signal_id == signal.id,
            )
        )
    ).first()
    if exists:
        return False
    db.add(
        JudgmentRuleEvidence(
            id=str(uuid.uuid4()),
            rule_id=rule.id,
            decision_signal_id=signal.id,
            case_id=signal.case_id,
            relation=relation,
        )
    )
    return True


async def match_rules(
    db, case, exception_type: str
) -> list[tuple[JudgmentRule, JudgmentRuleVersion]]:
    """Active rules whose exception type and scope fit the case. Deterministic, newest promotion first."""
    rules = (
        (
            await db.execute(
                select(JudgmentRule)
                .where(
                    JudgmentRule.exception_type == exception_type, JudgmentRule.state == "Active"
                )
                .order_by(JudgmentRule.promoted_at.desc(), JudgmentRule.id)
            )
        )
        .scalars()
        .all()
    )
    matched = []
    for rule in rules:
        version = await current_version(db, rule)
        if scope_matches(
            version.scope,
            amount=case.total_exception_amount,
            currency=case.currency,
            store_id=case.store_id,
        ):
            matched.append((rule, version))
    return matched


async def record_application(
    db, rule, version, case_id: str, recommendation_id: str, effect: str
) -> JudgmentRuleApplication:
    application = JudgmentRuleApplication(
        id=str(uuid.uuid4()),
        rule_id=rule.id,
        rule_version=version.version,
        case_id=case_id,
        recommendation_id=recommendation_id,
        effect=effect,
    )
    db.add(application)
    await db.flush()
    return application


async def record_outcome(
    db, recommendation_id: str, decision: str, signal: DecisionSignal | None, settings: dict
) -> None:
    """A person decided a recommendation some rules shaped: record how it went, and flag a rule that keeps losing."""
    applications = (
        (
            await db.execute(
                select(JudgmentRuleApplication).where(
                    JudgmentRuleApplication.recommendation_id == recommendation_id,
                    JudgmentRuleApplication.outcome.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    outcome = {"Approved": "accepted", "Rejected": "rejected"}.get(decision, "overridden")
    for application in applications:
        application.outcome, application.decided_at = outcome, datetime.now(UTC)
        rule = (
            await db.execute(select(JudgmentRule).where(JudgmentRule.id == application.rule_id))
        ).scalar_one()
        if signal is not None:
            await add_evidence(
                db, rule, signal, "supports" if outcome == "accepted" else "contradicts"
            )
        await db.flush()
        await flag_if_losing(db, rule, settings)


async def flag_if_losing(db, rule: JudgmentRule, settings: dict) -> bool:
    """Move an Active rule to Review when its contradictions pass both the configured count and ratio."""
    if rule.state != "Active":
        return False
    rows = (
        (
            await db.execute(
                select(JudgmentRuleEvidence.relation).where(JudgmentRuleEvidence.rule_id == rule.id)
            )
        )
        .scalars()
        .all()
    )
    contradicts = sum(1 for relation in rows if relation == "contradicts")
    if (
        rows
        and contradicts >= settings["rule_contradiction_min"]
        and contradicts / len(rows) >= settings["rule_contradiction_ratio"]
    ):
        rule.state = "Review"
        _audit(
            db,
            "JUDGMENT_RULE_FLAGGED",
            rule,
            "system",
            f"rule {rule.rule_key} flagged for review: {contradicts} of {len(rows)} decisions contradict it",
            contradicts=contradicts,
            total=len(rows),
        )
        return True
    return False


HANDOFF = ("Escalation", "Manual Review", "Route to specialist team")
# A recommendation in one of these states is the agent saying it is not ready; a rule never talks it out of that.
NOT_READY = ("Awaiting Source Data", "Request Evidence", "Escalation")


async def apply_to_recommendation(
    db, case, exception_type: str, rec, settings: dict
) -> list[JudgmentRuleApplication]:
    """Let matching Active rules steer a freshly proposed recommendation, and record each use so it can be cited.

    A rule only ever makes the agent prefer an outcome the evidence already allows. It does nothing when judgment rules
    are off, the investigation is not complete, the agent is configured only to collect evidence, or the agent already
    asked for evidence or a person. A handoff rule is always allowed because it only adds caution. The deterministic
    policy gate still runs when a person decides.
    """
    if (
        not settings.get("judgment_rules_enabled")
        or rec.confidence != "High"
        or rec.disposition_type in NOT_READY
    ):
        return []
    if nimbus.agent_level(exception_type) == "collect":
        return []
    applications = []
    changed = False
    for rule, version in await match_rules(db, case, exception_type):
        guidance = version.guidance or {}
        if guidance.get("handoff"):
            if not changed:
                rec.disposition_type, rec.action_class, rec.expected_workflow = HANDOFF
                changed = True
                effect = "handoff"
            else:
                effect = "superseded"
        else:
            proposal = (guidance.get("proposed_disposition"), guidance.get("proposed_action_class"))
            workflow = guidance.get("proposed_workflow")
            if None in proposal or not workflow:
                effect = "no_effect"
            elif proposal == (rec.disposition_type, rec.action_class):
                effect = "agrees"
            elif changed:
                effect = "superseded"
            else:
                rec.disposition_type, rec.action_class = proposal
                rec.expected_workflow = workflow
                changed = True
                effect = "proposed_action"
        applications.append(await record_application(db, rule, version, case.id, rec.id, effect))
    if applications:
        nimbus.audit(
            db,
            "JUDGMENT_RULES_APPLIED",
            case.id,
            "Recommendation",
            rec.id,
            f"{len(applications)} judgment rule(s) applied to the recommendation",
            actor="investigation-agent",
            after={
                "rules": [
                    {"rule_id": a.rule_id, "version": a.rule_version, "effect": a.effect}
                    for a in applications
                ]
            },
        )
    return applications
