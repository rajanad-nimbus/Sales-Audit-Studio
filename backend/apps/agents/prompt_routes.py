"""API for agent prompts. Anyone with agent access may read them. Changing one is a two-person step:
an IT Admin proposes new wording or a restore, with a reason; a different IT Admin approves or rejects it."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import prompt_store, prompts
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/agent/prompts")
READERS = ("analyst", "finance", "it", "admin")


class EditProposal(BaseModel):
    text: str
    reason: str = Field(max_length=500)


class RestoreProposal(BaseModel):
    version: int = Field(ge=1)
    reason: str = Field(max_length=500)


class Decision(BaseModel):
    note: str = Field(default="", max_length=500)


def _admin(user: dict) -> str:
    if user.get("impersonating"):
        raise HTTPException(403, "Stop impersonating to change agent prompts")
    return user["user"] or "admin"


def _known(name: str) -> None:
    if not prompts.known(name):
        raise HTTPException(404, f"{name} is not an agent prompt")


async def _run(step):
    try:
        return await step
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except prompt_store.NotAllowed as exc:
        raise HTTPException(403, str(exc)) from exc
    except prompt_store.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
async def list_prompts(
    db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*READERS))
):
    return {
        "prompts": await prompt_store.list_prompts(db),
        "pending": await prompt_store.pending(db),
        "recent": await prompt_store.recent_decisions(db),
    }


@router.post("/proposals/{proposal_id}/approve")
async def approve(
    proposal_id: str,
    body: Decision,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    """A different IT Admin approves. The change takes effect for the agents now."""
    return await _run(prompt_store.approve(db, proposal_id, _admin(user), body.note))


@router.post("/proposals/{proposal_id}/reject")
async def reject(
    proposal_id: str,
    body: Decision,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    return await _run(prompt_store.reject(db, proposal_id, _admin(user), body.note))


@router.post("/proposals/{proposal_id}/withdraw")
async def withdraw(
    proposal_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    return await _run(prompt_store.withdraw(db, proposal_id, _admin(user)))


@router.get("/{name}")
async def get_prompt(
    name: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*READERS))
):
    _known(name)
    return await prompt_store.detail(db, name)


@router.post("/{name}/proposals")
async def propose_edit(
    name: str,
    body: EditProposal,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    """IT Admin only. Records new wording for approval; active wording stays in force until approval."""
    _known(name)
    return await _run(prompt_store.propose(db, name, _admin(user), body.reason, text=body.text))


@router.post("/{name}/proposals/restore")
async def propose_restore(
    name: str,
    body: RestoreProposal,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    """IT Admin only. Asks to make an earlier version active again; needs the same approval."""
    _known(name)
    return await _run(
        prompt_store.propose(db, name, _admin(user), body.reason, restore_version=body.version)
    )
