"""Optional LLM narrator. Facts, amounts and authority stay deterministic; the model only drafts prose."""

import logging
import os

from apps.agents import agent_settings, prompts

logger = logging.getLogger(__name__)


def credentials() -> str | None:
    """Which Claude credential is configured: 'sdk' (Claude Code OAuth token, preferred), 'api' (API key) or None."""
    if os.getenv("CLAUDE_CODE_OAUTH_TOKEN"):
        return "sdk"
    return "api" if os.getenv("ANTHROPIC_API_KEY") else None


async def narrate(
    exception_label: str, amount: str, evidence: list[str], known_causes: list[str]
) -> str | None:
    prompt = prompts.render(
        "narration",
        exception_label=exception_label,
        amount=amount,
        evidence=", ".join(evidence),
        known_causes=", ".join(known_causes),
    )
    if credentials() == "sdk":
        text = await chat_via_agent_sdk(prompts.render("narration_system"), [], prompt)
        if text:
            return text
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        import anthropic

        async with anthropic.AsyncAnthropic(
            api_key=key, timeout=agent_settings.current("chat_timeout_s")
        ) as client:
            msg = await client.messages.create(
                model=agent_settings.current("narration_model"),
                max_tokens=agent_settings.current("narration_max_tokens"),
                messages=[{"role": "user", "content": prompt}],
            )
        return (
            "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip() or None
        )
    except Exception as exc:
        logger.warning("Optional LLM narration failed (%s)", type(exc).__name__)
        return None


CHAT_TIMEOUT_S = 60


async def chat_via_agent_sdk(
    system: str, history: list[dict], message: str, query_fn=None
) -> str | None:
    """Chat through the Claude Agent SDK, authenticated with a Claude Code OAuth token.

    The assistant is read-only and grounded in the supplied context, so every built-in tool is disabled, no
    settings files are loaded, and it is limited to a single turn.
    """
    token = os.getenv("CLAUDE_CODE_OAUTH_TOKEN")
    if not token:
        return None
    try:
        import asyncio

        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            ResultMessage,
            TextBlock,
            query,
        )

        options = ClaudeAgentOptions(
            system_prompt=system,
            model=agent_settings.current("assistant_model"),
            max_turns=1,
            tools=[],
            allowed_tools=[],
            setting_sources=[],
            permission_mode="dontAsk",
            env={"CLAUDE_CODE_OAUTH_TOKEN": token},
        )
        transcript = "".join(
            f"{h['role'].capitalize()}: {h['content']}\n"
            for h in history[-prompts.history_turns(10) :]
            if h.get("role") in ("user", "assistant")
        )
        prompt = (
            f"<conversation_so_far>\n{transcript}</conversation_so_far>\n\n" if transcript else ""
        ) + f"User: {message}"

        async def collect():
            parts, final = [], None
            async for m in (query_fn or query)(prompt=prompt, options=options):
                if isinstance(m, AssistantMessage):
                    parts += [b.text for b in m.content if isinstance(b, TextBlock)]
                elif isinstance(m, ResultMessage):
                    final = None if m.is_error else m.result
            return (final or "".join(parts)).strip() or None

        return await asyncio.wait_for(collect(), agent_settings.current("chat_timeout_s"))
    except Exception as exc:
        logger.warning("Optional Agent SDK chat failed (%s)", type(exc).__name__)
        return None


async def chat_with_meta(
    context: dict, history: list[dict], message: str, persona: str = ""
) -> tuple[str | None, dict]:
    """Prefer the Agent SDK with an OAuth token; otherwise the Messages API with an API key.

    Returns the answer and what ran (route, model, token use) for the agent run record."""
    import json

    system = prompts.render(
        "assistant_system",
        persona=prompts.render_persona(persona),
        context=json.dumps(context, default=str),
    )
    model = agent_settings.current("assistant_model")
    meta: dict = {
        "model": model,
        "via": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "usage_recorded": False,
    }
    if os.getenv("CLAUDE_CODE_OAUTH_TOKEN"):
        text = await chat_via_agent_sdk(system, history, message)
        if text:
            return text, {**meta, "via": "claude-agent-sdk"}
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None, meta
    try:
        import anthropic

        msgs = [
            {"role": h["role"], "content": h["content"]}
            for h in history[-prompts.history_turns(10) :]
            if h.get("role") in ("user", "assistant")
        ]
        msgs.append({"role": "user", "content": message})
        async with anthropic.AsyncAnthropic(
            api_key=key, timeout=agent_settings.current("chat_timeout_s")
        ) as client:
            r = await client.messages.create(
                model=model,
                max_tokens=600,
                system=system,
                messages=msgs,
            )
        usage = getattr(r, "usage", None)
        meta.update(
            via="anthropic-api",
            usage_recorded=usage is not None,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
        )
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip()
        return text or None, meta
    except Exception as exc:
        logger.warning("Optional LLM chat failed (%s)", type(exc).__name__)
        return None, {**meta, "error": type(exc).__name__}


async def chat(context: dict, history: list[dict], message: str, persona: str = "") -> str | None:
    return (await chat_with_meta(context, history, message, persona))[0]
