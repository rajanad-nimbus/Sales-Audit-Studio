"""HTTP endpoints for the read-only, grounded assistant."""

import time
from typing import Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology import nimbus
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import llm, prompts
from apps.assistant import chat
from apps.assistant.responses import answer_with_model_or_rules
from apps.security.authentication import require_role

router = APIRouter()


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(max_length=4000)
    case_id: str | None = Field(default=None, max_length=36)
    persona: str = Field(default="", max_length=100)
    history: list[ChatMessage] = Field(default_factory=list, max_length=10)


@router.post("/api/chat")
async def chat_endpoint(
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "analyst")),
):
    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Empty message")
    ctx = await chat.build_context(db, req.case_id, msg, user)
    base = chat.rule_answer(msg, ctx, req.persona)
    history = [message.model_dump() for message in req.history]
    started = time.monotonic()
    text, meta = await llm.chat_with_meta(ctx, history, msg, req.persona)
    # The run is recorded without the question or the answer; only what ran and how it went.
    # Recording is best effort: an answer is never withheld because the record could not be written.
    try:
        nimbus.audit(
            db,
            "CHAT_RUN",
            None,
            "Assistant",
            req.case_id or "none",
            "Nimbus Assistant answered" + ("" if text else " from rules (no model answer)"),
            actor="nimbus-assistant",
            after={
                **meta,
                "ok": bool(text),
                "latency_ms": round((time.monotonic() - started) * 1000),
                "history_turns": len(history),
                "case_scoped": bool(req.case_id),
                "prompt_versions": prompts.active_versions(),
            },
        )
        await db.commit()
    except Exception:
        await db.rollback()
    return answer_with_model_or_rules(base, text)
