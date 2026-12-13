"""Domain-specialist routing for read-only case investigation.

Specialists are bounded evidence analysts. They return cited findings to the case orchestrator;
resolution permissions and all source/financial writes remain in existing policy workflows.
"""

from collections.abc import Callable
from dataclasses import dataclass

from integrations.ontology import ontology

from apps.agents import agent_settings, prompts
from apps.agents.agent_tools import TOOL_SPECS


@dataclass(frozen=True, slots=True)
class Specialist:
    key: str
    label: str
    exception_types: tuple[str, ...]
    tools: tuple[str, ...]
    instructions: str


TRANSACTION_TOOLS = (
    "list_related_cases",
    "list_transactions",
    "list_transaction_details",
    "get_source_record",
    "list_register_events",
    "list_control_manifests",
)
PAYMENT_TOOLS = (
    "list_related_cases",
    "list_transactions",
    "list_transaction_details",
    "get_source_record",
    "get_store_day_totals",
)

SPECIALISTS = (
    Specialist(
        "pos_transaction_integrity",
        "POS/OMS transaction integrity",
        (
            "TRAN_OUT_BAL",
            "ITEM_DETAIL_MISSING",
            "REGISTER_NOT_FOUND",
            "CASHIER_NOT_FOUND",
            "STORE_NOT_FOUND",
            "FUTURE_DATED_TRANSACTION",
            "VOID_NO_ORIG",
            "PVOID_AFTER_EXPORT",
            "MISSING_TRAN",
            "MISSING_TRAN_BIG_GAP",
        ),
        TRANSACTION_TOOLS + ("lookup_register_cashier_references", "lookup_store_references"),
        prompts.specialist_default("pos_transaction_integrity"),
    ),
    Specialist(
        "item_master",
        "Product catalog and merchandise",
        ("SKU_NOT_FOUND",),
        (
            "list_related_cases",
            "list_transactions",
            "list_transaction_details",
            "lookup_item_catalog",
            "get_source_record",
        ),
        prompts.specialist_default("item_master"),
    ),
    Specialist(
        "tax_pricing",
        "Tax and pricing",
        ("TAX_MISMATCH",),
        (
            "list_transactions",
            "list_transaction_details",
            "lookup_tax_code_references",
            "get_source_record",
        ),
        prompts.specialist_default("tax_pricing"),
    ),
    Specialist(
        "tender_store_operations",
        "Tender and store operations",
        (
            "PAIDOUT_REASON_REQ",
            "TENDER_MISSING",
            "TENDER_NOT_FOUND",
            "TENDER_REF_REQ",
            "TENDER_OVER_LIMIT",
            "NOSALE_EXCESS",
            "EXCESSIVE_VOIDS",
            "DISC_REASON_REQ",
        ),
        TRANSACTION_TOOLS + ("lookup_tender_references",),
        prompts.specialist_default("tender_store_operations"),
    ),
    Specialist(
        "returns_refunds",
        "Returns and refund lifecycle",
        (
            "RETURN_OVER_SOLD",
            "EXCESSIVE_REFUNDS",
            "RETURN_REF_REQ",
            "RETURN_LINK_UNRESOLVED",
            "MISSING_REFUND",
            "SHOPIFY_UNMATCHED_REFUND",
            "SHOPIFY_REFUND_MANUAL_REVIEW",
            "SHOPIFY_PARTIAL_REFUND",
            "SHOPIFY_OVERAGE_REFUND",
        ),
        PAYMENT_TOOLS + ("list_related_shopify_decisions",),
        prompts.specialist_default("returns_refunds"),
    ),
    Specialist(
        "source_completeness",
        "Source completeness and connector health",
        ("INCOMPLETE_FEED", "CONNECTOR_TIMEOUT", "SHOPIFY_INCOMPLETE_FEED"),
        (
            "list_transactions",
            "list_connector_logs",
            "get_source_record",
            "list_control_manifests",
            "list_register_events",
        ),
        prompts.specialist_default("source_completeness"),
    ),
    Specialist(
        "total_rule_configuration",
        "Total and audit-rule configuration",
        ("CONFIGURED_RULE_VARIANCE", "BALANCING_VARIANCE"),
        (
            "get_store_day_totals",
            "list_transactions",
            "get_source_record",
            "list_configured_rule_definitions",
        ),
        prompts.specialist_default("total_rule_configuration"),
    ),
    Specialist(
        "duplicate_identity",
        "Duplicate identity",
        ("DUPLICATE_SALES", "SHOPIFY_DUPLICATE_ORDER", "SHOPIFY_POSSIBLE_DUPLICATE_ORDER"),
        TRANSACTION_TOOLS + ("get_store_day_totals",),
        prompts.specialist_default("duplicate_identity"),
    ),
    Specialist(
        "payment_settlement",
        "Payment and processor settlement",
        ("TIMING_DIFFERENCE", "UNMATCHED_SALE", "AMOUNT_MISMATCH", "ORPHAN_PAYMENT"),
        PAYMENT_TOOLS,
        prompts.specialist_default("payment_settlement"),
    ),
    Specialist(
        "bank_treasury",
        "Bank and Treasury",
        ("BANK_VARIANCE", "MISSING_DEPOSIT"),
        PAYMENT_TOOLS + ("list_control_manifests", "list_bank_settlement_records"),
        prompts.specialist_default("bank_treasury"),
    ),
    Specialist(
        "finance_handoff",
        "Finance posting handoff",
        ("GL_VARIANCE", "MISSING_GL_POSTING"),
        ("get_store_day_totals", "list_audited_totals_exports"),
        prompts.specialist_default("finance_handoff"),
    ),
    Specialist(
        "configured_transaction_rule",
        "Configured transaction-rule review",
        (
            "DISCOUNT_EXCEEDS_ITEM_PRICE",
            "DISCOUNT_EXCEEDS_TRANSACTION",
            "NEGATIVE_SELLING_PRICE",
        ),
        (
            "list_related_cases",
            "list_transactions",
            "list_transaction_details",
            "get_source_record",
            "list_configured_transaction_rule_context",
            "get_store_day_totals",
        ),
        prompts.specialist_default("configured_transaction_rule"),
    ),
    Specialist(
        "shopify_commerce",
        "Shopify commerce and day control",
        ("SHOPIFY_EOD_TOTAL_MISMATCH", "SHOPIFY_ORDER_REVISION_REVIEW"),
        PAYMENT_TOOLS
        + (
            "get_source_record",
            "list_control_manifests",
            "list_shopify_day_totals",
            "list_shopify_order_revisions",
        ),
        prompts.specialist_default("shopify_commerce"),
    ),
)

SPECIALIST_BY_KEY = {specialist.key: specialist for specialist in SPECIALISTS}
EXCEPTION_TO_SPECIALIST = {
    exception_type: specialist.key
    for specialist in SPECIALISTS
    for exception_type in specialist.exception_types
}

# Some scenarios need a second bounded opinion because the resolution depends on evidence from
# another domain. Primary assignments remain unique; co-reviews add only the complementary lens.
CO_SPECIALIST_ROUTES = {
    "CONFIGURED_RULE_VARIANCE": ("source_completeness",),
    "MISSING_REFUND": ("bank_treasury",),
    "BALANCING_VARIANCE": ("source_completeness",),
    "TIMING_DIFFERENCE": ("bank_treasury",),
    "BANK_VARIANCE": ("payment_settlement",),
    "MISSING_DEPOSIT": ("payment_settlement",),
    "SHOPIFY_EOD_TOTAL_MISMATCH": ("source_completeness",),
    "SHOPIFY_INCOMPLETE_FEED": ("shopify_commerce",),
    "SHOPIFY_DUPLICATE_ORDER": ("shopify_commerce",),
    "SHOPIFY_POSSIBLE_DUPLICATE_ORDER": ("shopify_commerce",),
    "SHOPIFY_UNMATCHED_REFUND": ("shopify_commerce",),
    "SHOPIFY_REFUND_MANUAL_REVIEW": ("shopify_commerce",),
    "SHOPIFY_PARTIAL_REFUND": ("shopify_commerce",),
    "SHOPIFY_OVERAGE_REFUND": ("shopify_commerce",),
}


def validate_registry(exception_types: tuple[str, ...] | None = None) -> None:
    """Fail fast if a new ontology exception has no specialist route or a route is stale."""
    known = set(exception_types or ontology.EXCEPTION_TYPES)
    routed = set(EXCEPTION_TO_SPECIALIST)
    if known != routed:
        missing, stale = sorted(known - routed), sorted(routed - known)
        raise ValueError(f"Specialist routing mismatch; missing={missing}, stale={stale}")
    if len(EXCEPTION_TO_SPECIALIST) != sum(len(s.exception_types) for s in SPECIALISTS):
        raise ValueError("Each exception type must map to exactly one primary specialist")
    if set(SPECIALIST_BY_KEY) != {s.key for s in SPECIALISTS}:
        raise ValueError("Specialist keys must be unique")
    for specialist in SPECIALISTS:
        if not specialist.tools or not set(specialist.tools).issubset(
            {tool["name"] for tool in TOOL_SPECS}
        ):
            raise ValueError(f"Invalid evidence-tool allowlist for specialist {specialist.key}")
    for exception_type, co_specialists in CO_SPECIALIST_ROUTES.items():
        if exception_type not in known:
            raise ValueError(f"Co-specialist route references unknown exception {exception_type}")
        if len(co_specialists) != len(set(co_specialists)):
            raise ValueError(f"Duplicate co-specialist route for {exception_type}")
        primary = EXCEPTION_TO_SPECIALIST[exception_type]
        for key in co_specialists:
            specialist = SPECIALIST_BY_KEY.get(key)
            if specialist is None or key == primary:
                raise ValueError(f"Invalid co-specialist {key} for {exception_type}")


def route_specialist_reviews(
    exception_types: list[str] | tuple[str, ...], limit: int | None = None
):
    """Route primary specialists first, then scenario co-reviews within the same fan-out cap."""
    limit = agent_settings.current("specialist_max_per_case") if limit is None else limit
    ordered_types = tuple(dict.fromkeys(exception_types))
    if limit < 1:
        deferred_reviews: dict[str, list[str]] = {}
        for exception_type in ordered_types:
            for key in CO_SPECIALIST_ROUTES.get(exception_type, ()):
                deferred_reviews.setdefault(key, []).append(exception_type)
        return (
            (),
            ordered_types,
            tuple(
                {"specialist": key, "exception_types": types}
                for key, types in deferred_reviews.items()
            ),
        )

    primary_groups: dict[str, list[str]] = {}
    for exception_type in ordered_types:
        key = EXCEPTION_TO_SPECIALIST.get(exception_type)
        if key:
            primary_groups.setdefault(key, []).append(exception_type)
    for exception_type in ordered_types:
        if exception_type not in EXCEPTION_TO_SPECIALIST:
            primary_groups.setdefault("configured_transaction_rule", []).append(exception_type)

    selected_groups: dict[str, list[str]] = {}
    deferred_primary: list[str] = []
    for key, types in primary_groups.items():
        if key in selected_groups:
            selected_groups[key].extend(types)
        elif len(selected_groups) < limit:
            selected_groups[key] = list(types)
        else:
            deferred_primary.extend(types)

    deferred_reviews: list[dict] = []
    for exception_type in ordered_types:
        for key in CO_SPECIALIST_ROUTES.get(exception_type, ()):
            if key in selected_groups:
                if exception_type not in selected_groups[key]:
                    selected_groups[key].append(exception_type)
            elif len(selected_groups) < limit:
                selected_groups[key] = [exception_type]
            else:
                existing = next((row for row in deferred_reviews if row["specialist"] == key), None)
                if existing is None:
                    existing = {"specialist": key, "exception_types": []}
                    deferred_reviews.append(existing)
                if exception_type not in existing["exception_types"]:
                    existing["exception_types"].append(exception_type)

    selected = tuple(
        (SPECIALIST_BY_KEY[key], tuple(types)) for key, types in selected_groups.items()
    )
    return selected, tuple(deferred_primary), tuple(deferred_reviews)


def route_specialists(exception_types: list[str] | tuple[str, ...], limit: int | None = None):
    """Return selected roles plus primary exception types deferred by the shared fan-out cap."""
    selected, deferred, _ = route_specialist_reviews(exception_types, limit)
    return selected, deferred


async def investigate_for_case(
    db,
    case,
    exceptions,
    *,
    model: str | None = None,
    enabled_tools: list[str] | None = None,
    ontology_context=None,
    run_fn: Callable | None = None,
    max_cost_usd: float | None = None,
):
    """Run selected specialists serially on the case's scoped, read-only tools.

    Serial calls intentionally share the request's AsyncSession safely. A bounded fan-out keeps cost
    and latency predictable; deferred primary checks and co-reviews are assigned to the lead
    investigator rather than silently counted as specialist coverage.
    """
    from apps.agents import investigator

    run_fn = run_fn or investigator.run
    selected, deferred, deferred_specialist_reviews = route_specialist_reviews(
        [e.exception_type for e in exceptions]
    )
    total_budget = (
        agent_settings.current("investigator_max_cost_usd")
        * agent_settings.current("specialist_budget_share")
        if max_cost_usd is None
        else max(0.0, max_cost_usd)
    )
    per_specialist_budget = total_budget / len(selected) if selected else 0.0
    configured = set(enabled_tools) if enabled_tools is not None else None
    reports = []
    budgeted_cost_usd = 0.0
    provider_pause_reason = None
    provider_deferred_exception_types = []
    for specialist, relevant_types in selected:
        if provider_pause_reason:
            provider_deferred_exception_types.extend(relevant_types)
            reports.append(
                {
                    "specialist": specialist.key,
                    "label": specialist.label,
                    "exception_types": list(relevant_types),
                    "status": "Deferred after provider rate limit",
                    "result": None,
                    "trace": {
                        "tool_calls": [],
                        "deferred_reason": provider_pause_reason,
                    },
                }
            )
            continue
        allowed = set(specialist.tools)
        if configured is not None:
            allowed &= configured
        if not allowed:
            reports.append(
                {
                    "specialist": specialist.key,
                    "label": specialist.label,
                    "exception_types": list(relevant_types),
                    "status": "No permitted evidence tools",
                    "result": None,
                    "trace": {"tool_calls": []},
                }
            )
            continue
        related = [e for e in exceptions if e.exception_type in relevant_types]
        budgeted_cost_usd += per_specialist_budget
        causes = []
        for exception_type in relevant_types:
            definition = ontology.get(exception_type)
            for cause in (definition or {}).get("known_causes", []):
                if cause not in causes:
                    causes.append(cause)
        labels = [(ontology.get(code) or {}).get("label", code) for code in relevant_types]
        outcome = await run_fn(
            db,
            case,
            related,
            f"{specialist.label} specialist review: {', '.join(labels)}",
            causes,
            model=model,
            enabled_tools=sorted(allowed),
            ontology_context=ontology_context,
            specialist_instructions=prompts.render(
                "specialist_assignment",
                label=specialist.label,
                exception_types=", ".join(relevant_types),
                instructions=prompts.render_specialist(specialist.key),
            ),
            max_cost_usd=per_specialist_budget,
            max_output_tokens=agent_settings.current("specialist_max_output_tokens"),
            max_turns=agent_settings.current("specialist_max_turns"),
        )
        if outcome is None:
            reports.append(
                {
                    "specialist": specialist.key,
                    "label": specialist.label,
                    "exception_types": list(relevant_types),
                    "status": "Agent unavailable; deterministic investigation remains active",
                    "result": None,
                    "trace": {"tool_calls": []},
                }
            )
            continue
        result = outcome.get("result")
        trace = outcome.get("trace") or {}
        if trace.get("failure_code") == "provider_rate_limit":
            provider_pause_reason = "provider_rate_limit"
        reports.append(
            {
                "specialist": specialist.key,
                "label": specialist.label,
                "exception_types": list(relevant_types),
                "status": "Completed" if result else "Agent returned no grounded result",
                "result": result,
                "trace": trace,
            }
        )
    return {
        "reports": reports,
        "deferred_exception_types": list(deferred),
        "deferred_specialist_reviews": list(deferred_specialist_reviews),
        "provider_pause_reason": provider_pause_reason,
        "provider_deferred_exception_types": list(dict.fromkeys(provider_deferred_exception_types)),
        "budgeted_cost_usd": round(budgeted_cost_usd, 6),
    }


def render_reports(plan: dict) -> str:
    lines = []
    for report in plan["reports"]:
        lines.append(f"Specialist: {report['label']} [{report['status']}]")
        if report["result"]:
            lines.append(investigator_render(report["result"]))
    if plan["deferred_exception_types"]:
        lines.append(
            "Specialist capacity reached; general investigator covers: "
            + ", ".join(plan["deferred_exception_types"])
        )
    if plan.get("deferred_specialist_reviews"):
        lines.append(
            "Lead investigator assigned scenario co-review: "
            + "; ".join(
                f"{SPECIALIST_BY_KEY[item['specialist']].label} ({', '.join(item['exception_types'])})"
                for item in plan["deferred_specialist_reviews"]
            )
        )
    if plan.get("provider_pause_reason") == "provider_rate_limit":
        deferred_types = plan.get("provider_deferred_exception_types") or []
        scope = (
            f" Remaining exception types: {', '.join(deferred_types)}." if deferred_types else ""
        )
        lines.append(
            "AI reviews stopped after a provider rate limit; deterministic checks remain active, "
            "but no model conclusion is available for the deferred review."
            + scope
        )
    return "\n".join(lines)


def render_deferred_review_context(plan: dict) -> str:
    """Give the lead investigator the full checklist for every capacity-deferred co-review."""
    deferred = plan.get("deferred_specialist_reviews") or []
    if not deferred:
        return ""
    lines = [prompts.render("deferred_review_header")]
    for item in deferred:
        specialist = SPECIALIST_BY_KEY[item["specialist"]]
        lines.extend(
            [
                f"- {specialist.label}; exception types: {', '.join(item['exception_types'])}.",
                f"  Evidence tools to use when permitted: {', '.join(specialist.tools)}.",
                f"  Review checklist: {prompts.render_specialist(specialist.key)}",
            ]
        )
    return "\n".join(lines)


def investigator_render(result: dict) -> str:
    from apps.agents.investigator import render

    return render(result)


validate_registry()
