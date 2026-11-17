"""Agent settings an admin may change at runtime. Environment variables are the defaults; stored values override.

Deliberately NOT settable here: autonomy limits, policy thresholds, roles. Those remain code/config changes.
"""

import os
import re

from fastapi import HTTPException
from integrations.ontology import nimbus
from sqlalchemy import select

from apps.agents import prompt_store, prompts
from apps.agents.agent_tools import TOOL_SPECS
from apps.agents.models import AgentSetting

ALLOWED_MODELS = [
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-fable-5-1",
    "claude-haiku-4-5-20251001",
]
TOOL_NAMES = [t["name"] for t in TOOL_SPECS]
INT_RANGES = {
    "investigator_max_turns": (1, 20),
    "investigator_max_output_tokens": (200, 8000),
    "investigator_timeout_s": (10, 600),
    "specialist_max_per_case": (1, 6),
    "specialist_max_turns": (1, 10),
    "specialist_max_output_tokens": (100, 4000),
    "chat_timeout_s": (10, 300),
    "narration_max_tokens": (50, 1000),
    "rationale_word_limit": (10, 200),
    "summary_max_sentences": (1, 10),
    "answer_word_limit": (30, 1000),
    "narration_sentences": (1, 6),
    "chat_history_turns": (0, 50),
    "distill_min_support": (2, 1000),
    "distill_window_days": (7, 730),
    "rule_contradiction_min": (1, 1000),
    "bypass_offer_min_approvals": (2, 10000),
    "bypass_offer_window_days": (7, 365),
}
MODEL_KEYS = ("model", "specialist_model", "assistant_model", "narration_model")
TEXT_FIELDS = ("organization_name", "audit_domain", "reviewer_audience")
RATIO_RANGES = {
    "investigator_max_cost_usd": (0.01, 10.0),
    "specialist_budget_share": (0.05, 1.0),
    "auto_review_sample_rate": (0.0, 1.0),
    "distill_min_agreement": (0.5, 1.0),
    "rule_contradiction_ratio": (0.05, 1.0),
}


_current: dict = {}


def current(key: str):
    """The live value of a setting for code that runs without a database session (limits, timeouts)."""
    return _current[key] if key in _current else defaults()[key]


def defaults() -> dict:
    return {
        "investigator_enabled": os.getenv("NIMBUS_AGENT_INVESTIGATOR", "1")
        != "0",  # LLM-driven unless explicitly turned off
        "auto_investigate": os.getenv("NIMBUS_AUTO_INVESTIGATE", "1") == "1",
        # Act-level guardrails: the agent resolves exact duplicates without a person only while on.
        "act_duplicate_enabled": os.getenv("NIMBUS_ACT_DUPLICATE", "1") != "0",
        "act_daily_cap": int(os.getenv("NIMBUS_ACT_DAILY_CAP", "200")),
        # Judgment rules: guidance learned from auditor decisions. Off until a person turns it on.
        "judgment_rules_enabled": False,
        # Approval policy: every scenario needs a person unless it is switched to auto and this master switch is on.
        "approval_bypass_enabled": False,
        "bypass_requires_second_approver": True,
        "bypass_offer_min_approvals": 10,  # unchanged approvals, with no override, before a bypass is offered
        "bypass_offer_window_days": 30,
        "auto_review_sample_rate": 0.1,  # share of automatic cases sent to a person anyway, as a spot check
        "distill_min_support": 5,  # approved decisions a pattern needs before it becomes a Candidate
        "distill_min_agreement": 0.8,  # share of the group's decisions that must agree
        "distill_window_days": 90,
        "rule_contradiction_ratio": 0.3,  # overrides over uses that flag an Active rule for review
        "rule_contradiction_min": 3,  # and the fewest contradictions before it can be flagged
        # Investigation agent limits per case.
        "investigator_max_turns": 8,
        "investigator_max_output_tokens": 1200,
        "investigator_timeout_s": 90,  # the Agent SDK starts a CLI process, so allow for startup
        "investigator_max_cost_usd": float(os.getenv("NIMBUS_AGENT_MAX_COST_USD", "0.50")),
        # Specialist fan-out per case.
        "specialist_max_per_case": 3,
        "specialist_budget_share": 0.4,  # share of the case budget the specialists may spend together
        "specialist_max_turns": 5,
        "specialist_max_output_tokens": 600,
        # Assistant and narration.
        "chat_timeout_s": 60,
        "narration_max_tokens": 250,
        # Prompt wording and limits: nothing the agents are told is fixed in code.
        "organization_name": "Nimbus",
        "audit_domain": "retail sales audit",
        "reviewer_audience": "finance reviewer",
        "rationale_word_limit": 45,
        "summary_max_sentences": 3,
        "answer_word_limit": 150,
        "narration_sentences": 2,
        "chat_history_turns": 10,
        "model": os.getenv("NIMBUS_LLM_MODEL", ALLOWED_MODELS[0]),  # the investigation agent
        # Each agent can run on its own model. Agents themselves are fixed; only the model is switchable.
        "specialist_model": os.getenv("NIMBUS_LLM_MODEL", ALLOWED_MODELS[0]),
        "assistant_model": os.getenv(
            "NIMBUS_CHAT_MODEL", os.getenv("NIMBUS_LLM_MODEL", ALLOWED_MODELS[0])
        ),
        "narration_model": os.getenv("NIMBUS_LLM_MODEL", ALLOWED_MODELS[0]),
        "tools": list(TOOL_NAMES),
    }


async def load(db) -> dict:
    out = defaults()
    for row in (await db.execute(select(AgentSetting))).scalars().all():
        if row.key in out:
            out[row.key] = row.value.get("v")
    prompts.configure(
        out
    )  # every prompt the agents render follows the settings that were just read
    _current.update(out)
    await prompt_store.refresh(db)  # and the active prompt versions
    return out


def validate(changes: dict) -> dict:
    clean = {}
    for k, v in changes.items():
        if k in (
            "investigator_enabled",
            "auto_investigate",
            "act_duplicate_enabled",
            "judgment_rules_enabled",
            "approval_bypass_enabled",
            "bypass_requires_second_approver",
        ):
            if not isinstance(v, bool):
                raise HTTPException(422, f"{k} must be true or false")
        elif k == "act_daily_cap":
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10000:
                raise HTTPException(422, "act_daily_cap must be a whole number from 0 to 10000")
        elif k in INT_RANGES:
            low, high = INT_RANGES[k]
            if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
                raise HTTPException(422, f"{k} must be a whole number from {low} to {high}")
        elif k in RATIO_RANGES:
            low, high = RATIO_RANGES[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
                raise HTTPException(422, f"{k} must be a number from {low} to {high}")
            v = float(v)
        elif k in TEXT_FIELDS:
            if not isinstance(v, str) or not v.strip() or len(v) > 80 or re.search(r"[{}\n]", v):
                raise HTTPException(
                    422, f"{k} must be 1 to 80 characters on one line, without braces"
                )
            v = v.strip()
        elif k in MODEL_KEYS:
            if v not in ALLOWED_MODELS:
                raise HTTPException(422, f"{k} must be one of {ALLOWED_MODELS}")
        elif k == "tools":
            if not isinstance(v, list) or not v or any(t not in TOOL_NAMES for t in v):
                raise HTTPException(422, f"tools must be a non-empty subset of {TOOL_NAMES}")
            v = [t for t in TOOL_NAMES if t in v]
        else:
            raise HTTPException(422, f"{k} is not an editable setting")
        clean[k] = v
    return clean


async def update(db, changes: dict, user: str) -> dict:
    clean = validate(changes)
    current = await load(db)
    for k, v in clean.items():
        if current[k] == v:
            continue
        row = (
            await db.execute(select(AgentSetting).where(AgentSetting.key == k))
        ).scalar_one_or_none()
        if row:
            row.value, row.updated_by = {"v": v}, user
        else:
            db.add(AgentSetting(key=k, value={"v": v}, updated_by=user))
        nimbus.audit(
            db,
            "AGENT_SETTING_CHANGED",
            None,
            "AgentSetting",
            k,
            f"{k} changed by {user}",
            actor=user,
            after={"setting": k, "before": current[k], "after": v},
        )
    await db.commit()
    return await load(db)
