"""HTTP endpoints for the read-only, grounded assistant."""

import time
from typing import Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology import nimbus
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import llm, prompts
from apps.assistant import chat, deep_dive, knowledge
from apps.assistant.responses import answer_with_model_or_rules, cached_reply, doc_sources
from apps.security.authentication import require_role, role_allowed

router = APIRouter()


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(max_length=4000)
    case_id: str | None = Field(default=None, max_length=36)
    history: list[ChatMessage] = Field(default_factory=list, max_length=10)


def proposed_actions(ctx: dict, user: dict) -> list[dict]:
    """Actions Nexus may suggest. It never runs them: the user approves each one, and approving
    calls the same endpoint under that user's own role and store scope."""
    case = ctx.get("selected_case")
    if not case:
        return []
    actions = []
    path = f"/api/cases/{case['id']}/investigate"
    if (
        case["status"] not in ("Resolving", "Pending Validation", "Closed")
        and case["exceptions"]
        and role_allowed(user["role"], ("finance", "it"), "POST", path)
    ):
        actions.append(
            {
                "id": "investigate",
                "label": "Run investigation",
                "description": f"Run the Investigation agent on {case['case_number']} and "
                "record a new recommendation. Nothing is approved or changed in your source systems.",
                "method": "POST",
                "path": path,
                "href": f"/cases/{case['id']}",
            }
        )
    return actions


async def _audit_run(db: AsyncSession, req: ChatRequest, after: dict, description: str) -> None:
    """Record a run without the question or the answer; only what ran and how it went.

    Best effort: an answer is never withheld because the record could not be written."""
    try:
        nimbus.audit(
            db,
            "CHAT_RUN",
            None,
            "Assistant",
            req.case_id or "none",
            description,
            actor="nimbus-assistant",
            after=after,
        )
        await db.commit()
    except Exception:
        await db.rollback()


@router.post("/api/chat")
async def chat_endpoint(
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "analyst")),
):
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Empty message")
    if (cached := cached_reply(msg)) is not None:
        # Plain small talk gets a fixed answer: no model call, no context assembly.
        await _audit_run(
            db,
            req,
            {
                "via": "cache",
                "ok": True,
                "history_turns": len(req.history),
                "case_scoped": bool(req.case_id),
            },
            "Nexus answered from a saved reply",
        )
        return {**cached, "proposed_actions": []}
    ctx = await chat.build_context(db, req.case_id, msg, user)
    hits = knowledge.search(msg)
    if hits:
        ctx["documentation"] = [
            {
                "id": h["id"],
                "kind": h["kind"],
                "title": h["title"],
                "url": h["url"],
                "text": knowledge.excerpt(h),
            }
            for h in hits
        ]
    # Nexus speaks to the user's own role; it is never chosen in the request.
    persona = user.get("role") if user.get("role") in ("finance", "it") else ""
    base = chat.rule_answer(msg, ctx, persona)
    history = [message.model_dump() for message in req.history]
    started = time.monotonic()
    readers, text, meta = 0, None, {}
    if deep_dive.wants_deep_dive(msg):
        wide = [] if ctx.get("selected_case") else await deep_dive.wide_cases(db, user)
        text, meta, readers = await deep_dive.run(ctx, wide, history, msg, persona)
    if readers == 0:
        text, meta = await llm.chat_with_meta(ctx, history, msg, persona)
    # A deep dive that found no answer is not retried as a single call: the model is already struggling,
    # and a retry would double the cost. The rule answer is used instead.
    if not text:
        readers_used = 0
    else:
        readers_used = readers
    await _audit_run(
        db,
        req,
        {
            **meta,
            "ok": bool(text),
            "latency_ms": round((time.monotonic() - started) * 1000),
            "history_turns": len(history),
            "case_scoped": bool(req.case_id),
            "deep_dive_attempted_readers": readers,
            "deep_dive_readers": readers_used,
            "prompt_versions": prompts.active_versions(),
        },
        "Nexus answered" + ("" if text else " from rules (no model answer)"),
    )
    asked = [m.content for m in req.history if m.role == "user"] + [msg]
    result = answer_with_model_or_rules(base, text, asked)
    if result["source"] == "llm" and not result["sources"]:
        result = {**result, "sources": doc_sources(ctx)}
    return {
        **result,
        "proposed_actions": proposed_actions(ctx, user),
        **(
            {"deep_dive": {"readers": readers_used}}
            if readers_used and result["source"] == "llm"
            else {}
        ),
    }
