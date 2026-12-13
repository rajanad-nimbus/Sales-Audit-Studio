"""Shadow-mode report: how often the Investigation agent's verdict agrees with the human decision."""

from collections import defaultdict
from datetime import UTC

from database import get_db
from fastapi import APIRouter, Depends, Request
from integrations.ontology import nimbus
from integrations.ontology.audit_controls import AuditRulesUnavailable
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, llm
from apps.audit.models import AuditEvent
from apps.cases.models import (
    Case,
    HumanDecision,
    Recommendation,
)
from apps.cases.models import (
    Exception as DBException,
)
from apps.security import scope
from apps.security.authentication import require_role
from apps.system.options import automatic_store_day_close_enabled

router = APIRouter(prefix="/api/agent")
MAX_ELIGIBLE_CASES = 100


def agent_supported(result: dict | None) -> bool:
    if not isinstance(result, dict):
        return False
    hypotheses = result.get("hypotheses")
    if not isinstance(hypotheses, list):
        return False
    return any(
        isinstance(hypothesis, dict)
        and hypothesis.get("verdict") == "supported"
        and hypothesis.get("cited_ids")
        for hypothesis in hypotheses
    )


def shadow_report(runs: dict, decisions: dict, types: dict) -> dict:
    """runs: case_id -> agent result|None (latest run); decisions: case_id -> latest human decision;
    types: case_id -> exception_type. Agreement = agent supported a cause and the human approved, or the agent
    did not and the human rejected. 'missed' = agent inconclusive but human approved (too cautious);
    'overconfident' = agent supported but human rejected (the dangerous cell)."""
    out = defaultdict(
        lambda: {"cases": 0, "agree": 0, "missed": 0, "overconfident": 0, "agent_failed": 0}
    )
    for case_id, result in runs.items():
        add_shadow_case(out, decisions.get(case_id), result, types.get(case_id))
    return shadow_report_totals(out)


def add_shadow_case(
    out: dict, decision: str | None, result: dict | None, exception_type: str | None
) -> None:
    """Add one compared case to a bounded aggregate keyed only by exception type."""
    if decision is None:
        return
    row = out[exception_type or "UNKNOWN"]
    row["cases"] += 1
    if result is None:
        row["agent_failed"] += 1
        return
    supported, approved = agent_supported(result), decision == "Approved"
    if supported == approved:
        row["agree"] += 1
    elif approved:
        row["missed"] += 1
    else:
        row["overconfident"] += 1


def shadow_report_totals(out: dict) -> dict:
    """Format incremental shadow counts using the stable report response shape."""
    total = {
        key: sum(row[key] for row in out.values())
        for key in ("cases", "agree", "missed", "overconfident", "agent_failed")
    }
    return {"total": total, "by_exception_type": dict(out)}


@router.get("/shadow")
async def shadow(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("finance", "it", "admin"))
):
    visible_cases = scope.restrict(select(Case.id), _, Case.store_id)
    ranked_runs = (
        select(
            AuditEvent.case_id.label("case_id"),
            AuditEvent.after_state.label("after_state"),
            func.row_number()
            .over(
                partition_by=AuditEvent.case_id,
                order_by=(AuditEvent.created_at.desc(), AuditEvent.id.desc()),
            )
            .label("row_number"),
        )
        .where(
            AuditEvent.event_type == "AGENT_RUN",
            AuditEvent.case_id.in_(visible_cases),
        )
        .subquery()
    )
    ranked_decisions = (
        select(
            HumanDecision.case_id.label("case_id"),
            HumanDecision.decision.label("decision"),
            func.row_number()
            .over(
                partition_by=HumanDecision.case_id,
                order_by=(HumanDecision.created_at.desc(), HumanDecision.id.desc()),
            )
            .label("row_number"),
        )
        .where(HumanDecision.case_id.in_(visible_cases))
        .subquery()
    )
    exception_types = (
        select(
            DBException.case_id.label("case_id"),
            func.min(DBException.exception_type).label("exception_type"),
        )
        .where(DBException.case_id.in_(visible_cases))
        .group_by(DBException.case_id)
        .subquery()
    )
    query = (
        select(
            ranked_runs.c.after_state,
            ranked_decisions.c.decision,
            exception_types.c.exception_type,
        )
        .join(
            ranked_decisions,
            ranked_decisions.c.case_id == ranked_runs.c.case_id,
        )
        .outerjoin(
            exception_types,
            exception_types.c.case_id == ranked_runs.c.case_id,
        )
        .where(
            ranked_runs.c.row_number == 1,
            ranked_decisions.c.row_number == 1,
        )
    )
    result = await db.stream(query.execution_options(yield_per=500))
    counts = defaultdict(
        lambda: {
            "cases": 0,
            "agree": 0,
            "missed": 0,
            "overconfident": 0,
            "agent_failed": 0,
        }
    )
    try:
        async for state, decision, exception_type in result:
            agent_result = state.get("result") if isinstance(state, dict) else None
            add_shadow_case(counts, decision, agent_result, exception_type)
    finally:
        await result.close()
    return shadow_report_totals(counts)


def eligible(case, rec, result) -> bool:
    """Read-only check mirroring the Permit conditions in nimbus.evaluate_policy plus a grounded agent finding.
    It only nominates cases; approval still goes through the finance-role bulk approve and the policy gate."""
    limits = nimbus.policy_limits()
    return bool(
        agent_supported(result)
        and case.status == "In Review"
        and case.evidence_completeness == 100
        and not getattr(case, "amount_needs_review", False)
        and case.currency == limits.limit_currency
        and rec.status == "Proposed"
        and rec.disposition_type == "Timing"
        and rec.financial_impact == 0
        and case.total_exception_amount <= limits.timing_autonomy_limit
    )


def _policy_limit_view() -> dict:
    """Limits shown in agent settings; blank (never a default) while the ontology has none."""
    try:
        limits = nimbus.policy_limits()
    except AuditRulesUnavailable:
        return {"autonomy_limit": None, "timing_autonomy_limit": None, "source": "unavailable"}
    return {
        "autonomy_limit": str(limits.autonomy_limit),
        "timing_autonomy_limit": str(limits.timing_autonomy_limit),
        "source": f"ontology release {limits.release_id}",
    }


@router.get("/eligible")
async def eligible_cases(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("finance", "admin"))
):
    """Cases the agent proposes for one-click batch approval. Nothing is changed here."""
    review_cases = scope.restrict(
        select(Case.id).where(Case.status == "In Review"), _, Case.store_id
    )
    ranked_runs = (
        select(
            AuditEvent.case_id.label("case_id"),
            AuditEvent.after_state.label("after_state"),
            func.row_number()
            .over(
                partition_by=AuditEvent.case_id,
                order_by=(AuditEvent.created_at.desc(), AuditEvent.id.desc()),
            )
            .label("row_number"),
        )
        .where(AuditEvent.event_type == "AGENT_RUN", AuditEvent.case_id.in_(review_cases))
        .subquery()
    )
    ranked_recommendations = (
        select(
            Recommendation.id.label("recommendation_id"),
            Recommendation.case_id.label("case_id"),
            func.row_number()
            .over(
                partition_by=Recommendation.case_id,
                order_by=(Recommendation.created_at.desc(), Recommendation.id.desc()),
            )
            .label("row_number"),
        )
        .where(Recommendation.case_id.in_(review_cases))
        .subquery()
    )
    query = (
        select(Case, Recommendation)
        .join(
            ranked_recommendations,
            (ranked_recommendations.c.case_id == Case.id)
            & (ranked_recommendations.c.row_number == 1),
        )
        .join(Recommendation, Recommendation.id == ranked_recommendations.c.recommendation_id)
        .where(
            Case.status == "In Review",
        )
        .join(
            ranked_runs,
            (ranked_runs.c.case_id == Case.id) & (ranked_runs.c.row_number == 1),
        )
        .add_columns(ranked_runs.c.after_state)
        .order_by(
            Case.total_exposure.desc(),
            Case.id,
        )
    )
    result = await db.stream(
        scope.restrict(query, _, Case.store_id).execution_options(yield_per=500)
    )
    out = []
    eligible_count = 0
    try:
        async for case, recommendation, state in result:
            agent_result = state.get("result") if isinstance(state, dict) else None
            if not eligible(case, recommendation, agent_result):
                continue
            eligible_count += 1
            if len(out) < MAX_ELIGIBLE_CASES:
                supported_finding = next(
                    (
                        hypothesis
                        for hypothesis in (agent_result or {}).get("hypotheses", [])
                        if isinstance(hypothesis, dict)
                        and hypothesis.get("verdict") == "supported"
                        and hypothesis.get("cited_ids")
                    ),
                    {},
                )
                out.append(
                    {
                        "case_id": case.id,
                        "case_number": case.case_number,
                        "case_type": case.case_type,
                        "amount": str(case.total_exception_amount),
                        "exposure": (
                            str(case.total_exposure) if case.total_exposure is not None else None
                        ),
                        "currency": case.currency,
                        "disposition": recommendation.disposition_type,
                        "confidence": recommendation.confidence,
                        "finding": str(supported_finding.get("cause") or "Grounded finding"),
                        "evidence_ids": [
                            str(record_id) for record_id in supported_finding.get("cited_ids", [])
                        ],
                    }
                )
    finally:
        await result.close()
    return {
        "count": eligible_count,
        "cases": out,
        "truncated": eligible_count > len(out),
        "how_to_approve": "POST /api/action-center/bulk with action=approve and these case ids",
    }


AGENT_ACTORS = [
    "reconciliation-engine",
    "investigation-agent",
    "policy-engine",
    "orchestrator",
    "resolution-agent",
    "validation-agent",
    "store-day-agent",
]


def agent_registry(cfg: dict, auto_close: bool = True) -> list[dict]:
    """What each agent is and is allowed to do, derived from live configuration (no secrets)."""

    from integrations.ontology import ontology

    from apps.store_days.duplicates import DUPLICATE_TYPES

    llm_on = llm.credentials() is not None
    agent_on = cfg["investigator_enabled"]
    model = cfg["model"]
    tools = cfg["tools"]
    acting_duplicate_types = [
        exception_type
        for exception_type in DUPLICATE_TYPES
        if nimbus.agent_level(exception_type) == "act"
    ]
    duplicate_resolution_enabled = (
        cfg.get("act_duplicate_enabled", True)
        and cfg.get("act_daily_cap", 200) > 0
        and bool(acting_duplicate_types)
    )
    return [
        {
            "actor": "reconciliation-engine",
            "name": "Reconciliation Agent",
            "kind": "Rules",
            "enabled": True,
            "role": "Compares sales and settlement records. Findings do not block or reopen Store Day close.",
            "can": [
                "Reconcile POS/OMS controls and online day totals after operational close",
                "Match sales transactions to processor activity",
                "Reconcile processor settlements with bank deposits by settlement date",
                "Create cases and exceptions",
                "Set priority and SLA from amount thresholds",
            ],
            "cannot": [
                "Change Store Day lifecycle status",
                "Approve, correct or close anything",
            ],
            "model": None,
            "tools": [],
            "limits": {
                "runs": "Source/sales checks follow Store Day processing in the daily batch, scheduled sweep, or import handoff; bank settlement checks follow Processor/Bank imports, retry recent settlement dates in the periodic sweep, or run by settlement date from an authorized reconciliation route"
            },
        },
        {
            "actor": "investigation-agent",
            "name": "Investigation Agent",
            "kind": "LLM agent" if (agent_on and llm_on) else "Rules + optional narrative",
            "enabled": True,
            "role": "Collects scoped evidence for a case and tests each ontology candidate cause against it.",
            "can": [
                "Read transactions, source records and store-day totals for the case's own store and date",
                "Rank candidate causes as supported, contradicted or inconclusive, citing record ids",
            ],
            "cannot": [
                "Change data",
                "Set confidence, disposition or authority",
                "Cite records it was not shown",
                "Approve or execute anything",
            ],
            "model": model if llm_on else None,
            "tools": tools if agent_on and llm_on else [],
            "mode_note": (
                "AI-assisted review active"
                if agent_on and llm_on
                else "AI review is off. Evidence completeness checks still run"
                + ("; a short AI-generated note is added." if llm_on else " by rules.")
            ),
            "limits": {
                "max_turns": cfg.get(
                    "investigator_max_turns", agent_settings.current("investigator_max_turns")
                ),
                "max_output_tokens": cfg.get(
                    "investigator_max_output_tokens",
                    agent_settings.current("investigator_max_output_tokens"),
                ),
                "timeout_seconds": cfg.get(
                    "investigator_timeout_s", agent_settings.current("investigator_timeout_s")
                ),
                "auto_investigate_after_batch": cfg["auto_investigate"],
            },
        },
        {
            "actor": "policy-engine",
            "name": "Policy Agent",
            "kind": "Rules",
            "enabled": True,
            "role": "Checks source readiness, human approval, and whether policy permits a recommendation.",
            "can": ["Mark Awaiting Source Data", "Require Human", "Permit by policy"],
            "cannot": ["Act on its own result"],
            "model": None,
            "tools": [],
            "limits": {
                "policy_version": nimbus.POLICY_VERSION,
                "ontology_version": ontology.ONTOLOGY_VERSION,
                **_policy_limit_view(),
            },
        },
        {
            "actor": "orchestrator",
            "name": "Orchestrator",
            "kind": "Rules",
            "enabled": True,
            "role": "Starts the workflow for an approved recommendation.",
            "can": ["Create workflows"],
            "cannot": ["Approve recommendations"],
            "model": None,
            "tools": [],
            "limits": {},
        },
        {
            "actor": "resolution-agent",
            "name": "Resolution Agent",
            "kind": "Rules",
            "enabled": True,
            "role": "Records Finance/IT-reported completion of an approved external action and opens validation.",
            "can": ["Record approved action completion", "Open validation obligations"],
            "cannot": [
                "Run without a human approval",
                "Execute external actions",
                "Close cases without fresh evidence",
            ],
            "model": None,
            "tools": [],
            "limits": {},
        },
        {
            "actor": "nimbus-assistant",
            "name": "Nexus",
            "kind": "LLM agent" if llm_on else "Rules + optional narrative",
            "enabled": True,
            "role": "Answers questions about cases, exposure, evidence and policy from the data it is shown.",
            "can": [
                "Explain cases, findings, workflows and approved ontology definitions",
                "Point the user to the control that makes a decision",
            ],
            "cannot": [
                "Approve, execute, validate or change anything",
                "Answer from data outside the context it is given",
                "Give legal, tax or accounting advice",
            ],
            "model": cfg.get("assistant_model", model) if llm_on else None,
            "tools": [],
            "mode_note": (
                "Answers with AI; a rule-based answer is used if AI is unavailable"
                if llm_on
                else "AI answers are unavailable; responses use configured rules"
            ),
            "limits": {
                "chat_history_turns": cfg.get(
                    "chat_history_turns", agent_settings.current("chat_history_turns")
                ),
                "timeout_seconds": cfg.get(
                    "chat_timeout_s", agent_settings.current("chat_timeout_s")
                ),
            },
        },
        {
            "actor": "validation-agent",
            "name": "Validation Agent",
            "kind": "Rules",
            "enabled": True,
            "role": (
                "Closes a case only when fresh source evidence passes an exception-specific linked "
                "verification rule. Unsupported exception types remain Pending Validation until "
                "Finance completes an audited waiver."
            ),
            "can": ["Close cases after a supported, type-specific evidence check passes"],
            "cannot": [
                "Close based on a fresh but unrelated same-day record",
                "Close without fresh evidence",
                "Verify exception types without a linked rule",
            ],
            "model": None,
            "tools": [],
            "limits": {},
        },
        {
            "actor": "store-day-agent",
            "name": "Store Day Agent",
            "kind": "Rules",
            "enabled": True,
            "role": "Opens and totals a store day, then closes it when its POS Day Close event or configured online cutoff has arrived and current totals are available. Reconciliation findings remain follow-up work.",
            "can": [
                "Open store days for stores with transactions",
                "Total store days whose totals are missing or out of date",
                "Exclude exact duplicate copies when the configured duplicate action permits it",
                *(["Close source-complete Store Days with current totals"] if auto_close else []),
            ],
            "cannot": [
                *([] if auto_close else ["Close a store day (automatic close is off)"]),
                "Reconcile source, processor, bank or GL discrepancies",
                "Close a day before its source boundary or with stale/missing totals",
                "Close a day a person reopened",
                "Reopen a store day, change a tolerance or explain a variance",
            ],
            "model": None,
            "tools": [],
            "limits": {
                "runs": "After source processing in the daily batch, scheduled sweep, or import handoff",
                "automatic close": "On" if auto_close else "Off",
                "exact duplicate resolution": "On" if duplicate_resolution_enabled else "Off",
                "duplicate exception types": (
                    ", ".join(acting_duplicate_types) if duplicate_resolution_enabled else "None"
                ),
                "daily duplicate resolution cap": (
                    cfg.get("act_daily_cap", 200) if duplicate_resolution_enabled else 0
                ),
                "configured in": "Settings, Close controls",
            },
        },
    ]


@router.get("/config")
async def agent_config(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("analyst", "finance", "it")),
):
    """Agents as configured, with live activity from the audit trail."""
    from datetime import datetime, timedelta

    from sqlalchemy import func

    since = datetime.now(UTC) - timedelta(hours=24)
    rows = (
        await db.execute(
            select(AuditEvent.actor, func.count(), func.max(AuditEvent.created_at))
            .where(AuditEvent.actor.in_(AGENT_ACTORS))
            .group_by(AuditEvent.actor)
        )
    ).all()
    recent = dict(
        (
            await db.execute(
                select(AuditEvent.actor, func.count())
                .where(AuditEvent.actor.in_(AGENT_ACTORS), AuditEvent.created_at >= since)
                .group_by(AuditEvent.actor)
            )
        ).all()
    )
    total = {a: (n, last) for a, n, last in rows}
    runs = (
        (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type == "AGENT_RUN")
                .order_by(AuditEvent.created_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    failed = sum(1 for r in runs if not (r.after_state or {}).get("result"))
    agents = []
    cfg = await agent_settings.load(db)
    auto_close = await automatic_store_day_close_enabled(db)
    for a in agent_registry(cfg, auto_close):
        n, last = total.get(a["actor"], (0, None))
        agents.append(
            {**a, "events_total": n, "events_24h": recent.get(a["actor"], 0), "last_active": last}
        )
    history = (
        (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type == "AGENT_SETTING_CHANGED")
                .order_by(AuditEvent.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    return {
        "agents": agents,
        "settings": cfg,
        "llm_key_configured": llm.credentials() is not None,
        "llm_auth": llm.credentials(),
        "options": {"models": agent_settings.ALLOWED_MODELS, "tools": agent_settings.TOOL_NAMES},
        "settings_history": [
            {"at": h.created_at, "by": h.actor, **(h.after_state or {})} for h in history
        ],
        "human_in_loop": (
            "Financial approvals and corrections require an authorized person. Exact duplicate "
            "copies may be resolved automatically within the approved exception policy and daily "
            "cap. The Store Day Agent closes only days that pass every operational close check; "
            "other days need a person."
            if auto_close
            else "Financial approvals, corrections and store-day close require an authorized "
            "person. Exact duplicate copies may still be resolved automatically within the "
            "approved exception policy and daily cap."
        ),
        "agent_runs": {
            "recent": len(runs),
            "failed": failed,
            "input_tokens": sum((r.after_state or {}).get("input_tokens", 0) for r in runs),
            "output_tokens": sum((r.after_state or {}).get("output_tokens", 0) for r in runs),
        },
    }


@router.get("/ontology")
async def agent_ontology(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("finance", "it", "admin"))
):
    """Compare active enterprise definitions with actual agent behavior and persistence."""
    from integrations.ontology.ontology_bindings import database_bindings
    from integrations.ontology.ontology_integration import integration

    context = integration.context()
    return {
        "integration": integration.status(),
        "agents": agent_registry(
            await agent_settings.load(db), await automatic_store_day_close_enabled(db)
        ),
        "database_bindings": database_bindings(context),
        "workflows": context["definitions"].get("workflows", []),
        "limitations": [
            "Ontology Studio REST currently omits agent-policy rules and full process definitions.",
            "Agent permissions and financial gates remain enforced by Nimbus code.",
            "Missing definitions can also indicate persona scope restrictions.",
            "Database bindings describe schema, not access to financial records.",
        ],
    }


@router.put("/settings")
async def change_settings(
    changes: dict,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    """IT Admin only. Editable: investigator on/off, auto-investigate, model (allow-list), enabled tools.
    Autonomy limits, policy thresholds and roles are not editable here. Each change is written to the audit trail."""
    if user.get("impersonating"):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Stop impersonating to change agent settings")
    if any(k in agent_settings.MODEL_KEYS for k in changes) and user.get("role") != "admin":
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Only an Admin can change the model an agent uses")
    return await agent_settings.update(db, changes, user["user"] or "admin")
