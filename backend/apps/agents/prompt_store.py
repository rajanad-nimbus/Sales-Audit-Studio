"""Versioned storage for agent prompts. The YAML files are the built-in defaults that seed version 1;
after that the database is the source. A change never takes effect directly: an administrator proposes it
with a reason, and a different administrator approves it. Approval creates a new version or restores one."""

import uuid
from datetime import UTC, datetime

from integrations.ontology import nimbus
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import prompts
from apps.agents.models import PromptProposal, PromptVersion

SEED_AUTHOR = "system"


async def refresh(db: AsyncSession) -> dict[str, str]:
    """Give the renderer the active text of every prompt. Read-only: a prompt with no saved version uses its default."""
    rows = (
        (await db.execute(select(PromptVersion).where(PromptVersion.is_active.is_(True))))
        .scalars()
        .all()
    )
    active = {r.name: r.text for r in rows}
    prompts.set_active(active, {r.name: r.version for r in rows})
    return active


async def seed(db: AsyncSession) -> None:
    """Save the built-in default of every prompt that has no version yet as version 1. Called by the prompt API."""
    have = set((await db.execute(select(PromptVersion.name).distinct())).scalars().all())
    added = False
    for name, spec in prompts.PROMPTS.items():
        if name in have:
            continue
        db.add(
            PromptVersion(
                id=str(uuid.uuid4()),
                name=name,
                version=1,
                text=spec.default,
                note="Built-in default",
                is_active=True,
                created_by=SEED_AUTHOR,
            )
        )
        added = True
    if added:
        await db.commit()
    await refresh(db)


def _summary(
    name: str, active: PromptVersion | None, count: int, pending: PromptProposal | None = None
) -> dict:
    spec = prompts.PROMPTS[name]
    return {
        "name": name,
        "label": spec.label,
        "description": spec.description,
        "group": prompts.group_of(name),
        "placeholders": sorted(set(prompts.STYLE_FIELDS) | set(spec.fields)),
        "required": list(spec.required),
        "active_version": active.version if active else None,
        "versions": count,
        "text": active.text if active else spec.default,
        "preview": prompts.preview(active.text if active else spec.default),
        "default": spec.default,
        "modified": bool(active and active.text != spec.default),
        "updated_by": active.created_by if active else None,
        "updated_at": active.created_at if active else None,
        "pending_proposal": pending.id if pending else None,
    }


async def list_prompts(db: AsyncSession) -> list[dict]:
    await seed(db)
    versions = (await db.execute(select(PromptVersion))).scalars().all()
    active = {v.name: v for v in versions if v.is_active}
    counts: dict[str, int] = {}
    for v in versions:
        counts[v.name] = counts.get(v.name, 0) + 1
    pending = {p.name: p for p in await _proposals(db, status="Pending")}
    return [_summary(n, active.get(n), counts.get(n, 0), pending.get(n)) for n in prompts.PROMPTS]


async def detail(db: AsyncSession, name: str) -> dict:
    await seed(db)
    rows = (
        (
            await db.execute(
                select(PromptVersion)
                .where(PromptVersion.name == name)
                .order_by(PromptVersion.version.desc())
            )
        )
        .scalars()
        .all()
    )
    active = next((r for r in rows if r.is_active), None)
    proposals = await _proposals(db, name=name)
    pending = next((p for p in proposals if p.status == "Pending"), None)
    return {
        **_summary(name, active, len(rows), pending),
        "proposals": [describe(p) for p in proposals[:20]],
        "history": [
            {
                "version": r.version,
                "text": r.text,
                "note": r.note,
                "active": r.is_active,
                "created_by": r.created_by,
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


def _now() -> datetime:
    return datetime.now(UTC)


async def _proposals(
    db: AsyncSession, name: str | None = None, status: str | None = None
) -> list[PromptProposal]:
    query = select(PromptProposal).order_by(PromptProposal.proposed_at.desc())
    if name:
        query = query.where(PromptProposal.name == name)
    if status:
        query = query.where(PromptProposal.status == status)
    return list((await db.execute(query)).scalars().all())


async def _active(db: AsyncSession, name: str) -> PromptVersion | None:
    return (
        await db.execute(
            select(PromptVersion).where(
                PromptVersion.name == name, PromptVersion.is_active.is_(True)
            )
        )
    ).scalar_one_or_none()


def describe(p: PromptProposal) -> dict:
    spec = prompts.PROMPTS.get(p.name)
    return {
        "id": p.id,
        "name": p.name,
        "label": spec.label if spec else p.name,
        "kind": p.kind,
        "text": p.text,
        "preview": prompts.preview(p.text),
        "restore_version": p.restore_version,
        "base_version": p.base_version,
        "reason": p.reason,
        "status": p.status,
        "proposed_by": p.proposed_by,
        "proposed_at": p.proposed_at,
        "decided_by": p.decided_by,
        "decided_at": p.decided_at,
        "decision_note": p.decision_note,
        "resulting_version": p.resulting_version,
    }


class Conflict(Exception):
    """The request cannot be applied in the prompt's current state."""


class NotAllowed(Exception):
    """This person may not take this step."""


async def pending(db: AsyncSession) -> list[dict]:
    """Every proposal waiting for a decision, newest first."""
    return [describe(p) for p in await _proposals(db, status="Pending")]


async def recent_decisions(db: AsyncSession, limit: int = 10) -> list[dict]:
    """The latest approved, rejected or withdrawn proposals across all prompts."""
    rows = (
        (
            await db.execute(
                select(PromptProposal)
                .where(PromptProposal.status != "Pending")
                .order_by(PromptProposal.decided_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [describe(p) for p in rows]


async def propose(
    db: AsyncSession,
    name: str,
    user: str,
    reason: str,
    text: str | None = None,
    restore_version: int | None = None,
) -> dict:
    """Record a proposed change. Exactly one of text (new wording) or restore_version is given."""
    await seed(db)
    reason = reason.strip()
    if len(reason) < 10:
        raise ValueError("Give a reason of at least 10 characters")
    if await _proposals(db, name=name, status="Pending"):
        raise Conflict("This prompt already has a change waiting for approval")
    current = await _active(db, name)
    if restore_version is not None:
        target = (
            await db.execute(
                select(PromptVersion).where(
                    PromptVersion.name == name, PromptVersion.version == restore_version
                )
            )
        ).scalar_one_or_none()
        if not target:
            raise LookupError(f"{name} has no version {restore_version}")
        if target.is_active:
            raise ValueError(f"v{restore_version} is already active")
        kind, text = "restore", target.text
    else:
        prompts.validate_text(name, text)
        if current and current.text == text:
            raise ValueError("This text is the same as the active version")
        kind = "edit"
    proposal = PromptProposal(
        id=str(uuid.uuid4()),
        name=name,
        kind=kind,
        text=text,
        restore_version=restore_version,
        base_version=current.version if current else None,
        reason=reason,
        status="Pending",
        proposed_by=user,
        proposed_at=_now(),
    )
    db.add(proposal)
    change = f"restore of v{restore_version}" if kind == "restore" else "new wording"
    nimbus.audit(
        db,
        "AGENT_PROMPT_PROPOSED",
        None,
        "AgentPrompt",
        name,
        f"{change} for {name} proposed by {user}: {reason}",
        actor=user,
        after={
            "prompt": name,
            "proposal": proposal.id,
            "kind": kind,
            "base_version": proposal.base_version,
        },
    )
    await db.commit()
    return describe(proposal)


async def _get(db: AsyncSession, proposal_id: str) -> PromptProposal:
    proposal = await db.get(PromptProposal, proposal_id)
    if not proposal:
        raise LookupError("No such prompt proposal")
    if proposal.status != "Pending":
        raise Conflict(f"This proposal is already {proposal.status.lower()}")
    return proposal


async def approve(db: AsyncSession, proposal_id: str, user: str, note: str = "") -> dict:
    """A different administrator approves: the change takes effect for the agents now."""
    proposal = await _get(db, proposal_id)
    if proposal.proposed_by == user:
        raise NotAllowed("A different administrator must approve a change you proposed")
    name = proposal.name
    current = await _active(db, name)
    if (current.version if current else None) != proposal.base_version:
        raise Conflict(
            "The active version changed after this was proposed. Reject it and propose again."
        )
    if proposal.kind == "restore":
        target = (
            await db.execute(
                select(PromptVersion).where(
                    PromptVersion.name == name, PromptVersion.version == proposal.restore_version
                )
            )
        ).scalar_one()
        version = target.version
    else:
        prompts.validate_text(name, proposal.text)  # placeholders may have changed since
        version = (
            await db.execute(
                select(func.max(PromptVersion.version)).where(PromptVersion.name == name)
            )
        ).scalar() or 0
        version += 1
        target = PromptVersion(
            id=str(uuid.uuid4()),
            name=name,
            version=version,
            text=proposal.text,
            note=proposal.reason[:300],
            is_active=False,
            created_by=proposal.proposed_by,
        )
        db.add(target)
    await db.execute(
        update(PromptVersion).where(PromptVersion.name == name).values(is_active=False)
    )
    target.is_active = True
    proposal.status = "Approved"
    proposal.decided_by = user
    proposal.decided_at = _now()
    proposal.decision_note = note.strip() or None
    proposal.resulting_version = version
    nimbus.audit(
        db,
        "AGENT_PROMPT_CHANGED",
        None,
        "AgentPrompt",
        name,
        f"{name} v{version} active: proposed by {proposal.proposed_by}, approved by {user}",
        actor=user,
        after={
            "prompt": name,
            "version": version,
            "from_version": proposal.base_version,
            "proposal": proposal.id,
            "proposed_by": proposal.proposed_by,
            "restored": proposal.kind == "restore",
        },
    )
    await db.commit()
    await refresh(db)
    return await detail(db, name)


async def reject(db: AsyncSession, proposal_id: str, user: str, note: str) -> dict:
    """Another administrator declines the change, with a reason the proposer can act on."""
    note = note.strip()
    if len(note) < 10:
        raise ValueError("Give a reason of at least 10 characters")
    proposal = await _get(db, proposal_id)
    if proposal.proposed_by == user:
        raise NotAllowed("Withdraw your own proposal instead of rejecting it")
    return await _close(db, proposal, "Rejected", user, note, "AGENT_PROMPT_REJECTED")


async def withdraw(db: AsyncSession, proposal_id: str, user: str) -> dict:
    """The proposer takes the change back."""
    proposal = await _get(db, proposal_id)
    if proposal.proposed_by != user:
        raise NotAllowed("Only the person who proposed this change can withdraw it")
    return await _close(db, proposal, "Withdrawn", user, None, "AGENT_PROMPT_WITHDRAWN")


async def _close(
    db: AsyncSession, proposal: PromptProposal, status: str, user: str, note: str | None, event: str
) -> dict:
    proposal.status = status
    proposal.decided_by = user
    proposal.decided_at = _now()
    proposal.decision_note = note
    nimbus.audit(
        db,
        event,
        None,
        "AgentPrompt",
        proposal.name,
        f"Proposed change to {proposal.name} {status.lower()} by {user}"
        + (f": {note}" if note else ""),
        actor=user,
        after={"prompt": proposal.name, "proposal": proposal.id},
    )
    await db.commit()
    return await detail(db, proposal.name)
