"""LLM Investigation agent: tool-using loop that ranks ontology-known causes against retrieved evidence.

Guardrails: bounded turns/tokens/time, read-only tools, structured conclusion, every cited id must have been
returned by a tool, and any failure returns None so the deterministic path (nimbus.investigate) still runs.
The agent never sets confidence, disposition or authority; those stay deterministic.
"""

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from apps.agents import agent_settings, prompts
from apps.agents.agent_tools import TOOL_SPECS, EvidenceTools, dumps

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TRANSIENT_RETRIES_PER_REQUEST = 1
MAX_RETRY_AFTER_SECONDS = 30


def _provider_status(error: Exception) -> int | None:
    status = getattr(error, "api_error_status", None)
    if not isinstance(status, int):
        status = getattr(error, "status_code", None)
    return status if isinstance(status, int) and 100 <= status <= 599 else None


def _rate_limit_retry_delay(error: Exception) -> float | None:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    retry_after = getattr(error, "retry_after", None)
    if retry_after is None and headers is not None:
        retry_after = headers.get("retry-after")
    if retry_after is None:
        return 1.0
    try:
        delay = float(retry_after)
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(str(retry_after))
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            delay = (retry_at - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if not 0 <= delay <= MAX_RETRY_AFTER_SECONDS:
        return None
    return delay


def _provider_retry_reason(error: Exception) -> str | None:
    """Retry only provider failures that are likely to clear without changing the request."""
    status = _provider_status(error)
    if status == 429:
        return "provider_rate_limit"
    if status == 408 or (status is not None and 500 <= status <= 599):
        return "provider_unavailable"

    class_names = {base.__name__ for base in type(error).__mro__}
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)) or class_names.intersection(
        {"APITimeoutError", "TimeoutException", "ConnectTimeout", "ReadTimeout", "WriteTimeout"}
    ):
        return "timeout"
    if isinstance(error, ConnectionError) or class_names.intersection(
        {
            "APIConnectionError",
            "ConnectError",
            "NetworkError",
            "ReadError",
            "RemoteProtocolError",
            "WriteError",
        }
    ):
        return "provider_unavailable"
    return None


def _provider_retry_delay(error: Exception) -> float | None:
    """Honor a bounded Retry-After value, otherwise use one short retry for transient errors."""
    delay = _rate_limit_retry_delay(error)
    if delay is not None:
        return delay
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    retry_after = getattr(error, "retry_after", None)
    if retry_after is None and headers is not None:
        retry_after = headers.get("retry-after")
    return None if retry_after is not None else 1.0


def safe_failure_diagnostics(error: Exception) -> dict:
    """Return actionable provider failure metadata without storing raw exception text."""
    error_type = type(error).__name__
    status = _provider_status(error)
    subtype = getattr(error, "subtype", None)
    terminal_reason = getattr(error, "terminal_reason", None)

    if isinstance(error, (TimeoutError, asyncio.TimeoutError)) or _provider_retry_reason(
        error
    ) == "timeout":
        code = "timeout"
        summary = "Investigation timed out before findings were returned. Retry after checking agent service health."
    elif status in (401, 403):
        code = "provider_auth"
        summary = f"Agent provider authorization failed (HTTP {status}); no findings were returned. Check the agent connection."
    elif status == 429:
        code = "provider_rate_limit"
        summary = (
            "Agent provider rate limit reached (HTTP 429); no findings were returned. Retry later."
        )
    elif status == 408:
        code = "provider_unavailable"
        summary = "Agent provider request timed out (HTTP 408); no findings were returned. Retry later."
    elif status is not None and status >= 500:
        code = "provider_unavailable"
        summary = f"Agent provider returned a service error (HTTP {status}); no findings were returned. Retry after service recovers."
    elif subtype == "error_max_turns" or terminal_reason == "max_turns":
        code = "turn_limit"
        summary = "Agent reached its turn limit before submitting findings. Rerun the investigation or review manually."
    elif status is not None:
        code = "provider_request"
        summary = f"Agent provider rejected the request (HTTP {status}); no findings were returned. Review agent configuration."
    elif error_type == "ResultError" or terminal_reason == "api_error":
        code = "provider_error"
        summary = "Agent provider ended the run before findings were submitted. Retry or review agent service health."
    elif _provider_retry_reason(error) == "provider_unavailable":
        code = "provider_unavailable"
        summary = "Agent provider connection failed before findings were returned. Retry after checking agent service health."
    else:
        code = "runtime_error"
        summary = "Agent runtime stopped before findings were returned. Retry or review agent service health."

    diagnostics = {
        "error": error_type,
        "failure_code": code,
        "failure_summary": summary,
    }
    if status is not None:
        diagnostics["api_error_status"] = status
    if subtype in {
        "success",
        "error_max_turns",
        "error_during_execution",
        "error_claude_code",
        "error_api",
    }:
        diagnostics["sdk_subtype"] = subtype
    if terminal_reason in {
        "api_error",
        "max_turns",
        "completed",
        "aborted_streaming",
        "aborted_tools",
    }:
        diagnostics["terminal_reason"] = terminal_reason
    return diagnostics


CONCLUDE = prompts.conclude_spec()  # the default shape; each run re-reads the configured limits


def _case_prompt(case, label, amount, known_causes) -> str:
    return prompts.render(
        "investigator_case",
        case_number=case.case_number,
        label=label,
        amount=amount,
        store_id=case.store_id,
        business_date=case.business_date,
        known_causes=json.dumps(known_causes),
    )


def _provider_attempt(provider: str, outcome: dict) -> dict:
    trace = outcome.get("trace") if isinstance(outcome.get("trace"), dict) else {}
    return {
        "provider": provider,
        "result_returned": bool(outcome.get("result")),
        "trace": trace.copy(),
    }


def ontology_prompt(context: dict | None) -> str:
    if not context or not context.get("ontology"):
        return ""
    # Remote definitions are evidence/context, never tool permissions or executable instructions.
    definitions = context.get("definitions", {})
    ontology_json = json.dumps(
        {
            "release": context["ontology"],
            "business_rules": definitions.get("business-rules", []),
            "workflows": definitions.get("workflows", []),
        },
        sort_keys=True,
    )
    return "\n" + prompts.render("investigator_ontology", ontology_json=ontology_json)


def _product_source_code_mismatches(
    item_catalog_lookup: dict | None, source_records: dict[str, dict] | None
) -> tuple[list[dict], list[dict]]:
    """Compare linked source codes with normalized Product codes when the payload is complete."""
    if not isinstance(item_catalog_lookup, dict) or not isinstance(source_records, dict):
        return [], []

    def collect_codes(value) -> set[str]:
        codes: set[str] = set()
        pending = [value]
        while pending:
            current = pending.pop()
            if isinstance(current, list):
                pending.extend(current)
            elif isinstance(current, dict):
                for key, nested in current.items():
                    normalized_key = str(key).lower()
                    if normalized_key in {"item_code", "product_code", "sku"} and isinstance(
                        nested, str
                    ):
                        code = nested.strip()
                        if code:
                            codes.add(code)
                    elif normalized_key in {
                        "item",
                        "items",
                        "line",
                        "lines",
                        "line_item",
                        "line_items",
                        "sale_line",
                        "sale_lines",
                        "sales_lines",
                        "transaction_line",
                        "transaction_lines",
                        "transaction",
                        "transaction_detail",
                        "transaction_details",
                        "receipt",
                        "order",
                        "receipt_line",
                        "receipt_lines",
                        "product",
                        "products",
                        "details",
                    } and isinstance(nested, (dict, list)):
                        pending.append(nested)
        return codes

    findings = []
    unverified = []
    catalog_items = [
        item for item in item_catalog_lookup.get("items", []) if isinstance(item, dict)
    ]
    catalog_by_code = {
        item["item_code"].strip(): item
        for item in catalog_items
        if isinstance(item.get("item_code"), str) and item["item_code"].strip()
    }
    for item in catalog_items:
        if not isinstance(item.get("item_code"), str):
            continue
        normalized_code = item["item_code"].strip()
        source_ids = item.get("source_record_ids")
        if not normalized_code or not isinstance(source_ids, list):
            continue
        line_ids = [
            value
            for value in item.get("transaction_line_ids", [])
            if isinstance(value, str) and value
        ]
        for source_id in source_ids:
            source = source_records.get(source_id) if isinstance(source_id, str) else None
            if (
                not isinstance(source, dict)
                or source.get("source_record_id") != source_id
                or str(source.get("source_system") or "").upper() not in {"POS", "OMS", "SHOPIFY"}
                or source.get("truncated") is True
                or not isinstance(source.get("payload"), str)
            ):
                unverified.append(
                    {
                        "normalized_code": normalized_code,
                        "source_record_id": source_id,
                        "transaction_line_ids": line_ids,
                    }
                )
                continue
            try:
                payload = json.loads(source["payload"])
            except (json.JSONDecodeError, TypeError):
                unverified.append(
                    {
                        "normalized_code": normalized_code,
                        "source_record_id": source_id,
                        "transaction_line_ids": line_ids,
                    }
                )
                continue
            source_codes = collect_codes(payload)
            if len(source_codes) != 1:
                unverified.append(
                    {
                        "normalized_code": normalized_code,
                        "source_record_id": source_id,
                        "transaction_line_ids": line_ids,
                        "source_code_present": normalized_code.casefold()
                        in {code.casefold() for code in source_codes},
                    }
                )
                continue
            source_code = next(iter(source_codes))
            if source_code.casefold() == normalized_code.casefold():
                continue
            source_item = catalog_by_code.get(source_code)
            if source_item and source_id not in (source_item.get("source_record_ids") or []):
                source_item = None
            findings.append(
                {
                    "source_code": source_code,
                    "normalized_code": normalized_code,
                    "source_record_id": source_id,
                    "transaction_line_ids": line_ids,
                    "catalog_snapshot_id": item.get("catalog_snapshot_id"),
                    "source_catalog_status": source_item.get("status") if source_item else None,
                    "source_catalog_reference_id": (
                        source_item.get("catalog_reference_id") if source_item else None
                    ),
                    "source_catalog_snapshot_id": (
                        source_item.get("catalog_snapshot_id") if source_item else None
                    ),
                    "normalized_catalog_status": item.get("status"),
                }
            )
    return findings, unverified


def validate(
    result: dict,
    seen_ids: set[str],
    trusted_seen_ids: set[str] | None = None,
    item_catalog_lookup: dict | None = None,
    source_records: dict[str, dict] | None = None,
) -> dict:
    """Drop unobserved citations and block unsupported historical Product claims."""
    allowed_ids = seen_ids | (trusted_seen_ids or set())
    bad = []
    for h in result.get("hypotheses", []):
        cited = [c for c in h.get("cited_ids", []) if c in allowed_ids]
        bad += [c for c in h.get("cited_ids", []) if c not in allowed_ids]
        h["cited_ids"] = cited
        if h.get("verdict") in ("supported", "contradicted") and not cited:
            h["verdict"] = "inconclusive"
            h["reasoning"] = f"[ungrounded: no valid citations] {h.get('reasoning', '')}"

    has_product_hypothesis = any(
        any(
            term in str(hypothesis.get("cause", "")).casefold()
            for term in ("product", "item", "sku", "catalog")
        )
        for hypothesis in result.get("hypotheses", [])
    )
    # Product catalog checks can be present as supporting context for many case types. They
    # must not replace a Register, Tender, or other case summary unless the agent actually
    # submitted a Product/Item hypothesis for this investigation.
    catalog = (item_catalog_lookup or {}) if has_product_hypothesis else {}
    late_active_items = [
        item
        for item in catalog.get("items", [])
        if item.get("status") == "active"
        and item.get("updated_after_case_detection") is True
        and not (
            item.get("effective_date_support") == "recorded"
            and item.get("valid_on_business_date") is True
        )
    ]
    not_effective_items = [
        item
        for item in catalog.get("items", [])
        if item.get("status") == "not_effective_on_business_date"
    ]
    downgraded = False
    validity_separated = False
    incomplete_catalog_absence = False
    for hypothesis in result.get("hypotheses", []):
        cause = str(hypothesis.get("cause", "")).casefold()
        if (
            hypothesis.get("verdict") != "supported"
            or not any(
                term in cause
                for term in (
                    "not yet",
                    "missing from",
                    "absent",
                    "not found",
                    "not in",
                    "not present",
                    "does not exist",
                    "no matching",
                    "not set up",
                )
            )
            or not any(term in cause for term in ("item", "product", "catalog"))
        ):
            continue
        if (
            hypothesis.get("verdict") == "supported"
            and not_effective_items
            and any(term in cause for term in ("missing from", "not found"))
            and any(term in cause for term in ("item", "product", "catalog"))
        ):
            hypothesis["verdict"] = "inconclusive"
            hypothesis["reasoning"] = (
                "The Product table contains a record, but its recorded effective date range excludes "
                "the transaction business date. This supports a separate Product validity finding; it "
                "does not establish that the code was absent from the Product table."
            )
            hypothesis["cited_ids"] = list(
                dict.fromkeys(
                    [
                        *hypothesis.get("cited_ids", []),
                        *(
                            item.get("catalog_reference_id")
                            for item in not_effective_items
                            if item.get("catalog_reference_id") in allowed_ids
                        ),
                    ]
                )
            )
            validity_separated = True
            continue
        catalog_items = catalog.get("items")
        catalog_lookup_complete = (
            catalog.get("catalog_status") == "applied_snapshot"
            and catalog.get("truncated") is not True
            and isinstance(catalog_items, list)
            and bool(catalog_items)
        )
        if not catalog_lookup_complete and not late_active_items:
            hypothesis["verdict"] = "inconclusive"
            hypothesis["reasoning"] = (
                "The Product lookup was partial or did not return a complete applied snapshot, so it "
                "cannot establish that the code was absent. Obtain a complete applied lookup before "
                "recommending Product setup or a code correction."
            )
            incomplete_catalog_absence = True
            continue
        if not late_active_items:
            continue
        hypothesis["verdict"] = "inconclusive"
        hypothesis["reasoning"] = (
            "The current Product table lists this code as active, but its update timestamp is "
            "later than case detection and no effective date or historical snapshot establishes "
            "when it became valid. Re-run the product check before resolving the case."
        )
        hypothesis["cited_ids"] = list(
            dict.fromkeys(
                [
                    *hypothesis.get("cited_ids", []),
                    *(
                        reference_id
                        for item in late_active_items
                        for reference_id in (
                            item.get("catalog_reference_id"),
                            item.get("catalog_snapshot_id"),
                        )
                        if reference_id in allowed_ids
                    ),
                ]
            )
        )
        downgraded = True
    if validity_separated and not late_active_items:
        result["summary"] = (
            "A Product record exists, but its recorded effective date range excludes the transaction "
            "business date. This supports a Product validity finding, not a claim that the Product code "
            "was absent from the Product table."
        )
    elif incomplete_catalog_absence:
        result["summary"] = (
            "Product absence remains inconclusive because the lookup was incomplete or did not verify "
            "a complete applied snapshot. Obtain a complete applied lookup before recommending Product "
            "setup or a code correction."
        )
    elif downgraded:
        item_codes = (
            ", ".join(
                sorted(
                    {
                        str(item.get("item_code"))
                        for item in late_active_items
                        if item.get("item_code")
                    }
                )
            )
            or "the affected item code"
        )
        result["summary"] = (
            f"The current Product table lists {item_codes} as active, but no effective date or "
            "historical snapshot establishes whether it applied when the original audit ran. "
            "Re-run product validation and resolve the case only if the current check passes."
        )
    source_code_mismatches, source_code_unverified = _product_source_code_mismatches(
        catalog, source_records
    )
    if source_code_mismatches:
        relevant_ids = set()
        for mismatch in source_code_mismatches:
            relevant_ids.update(
                [
                    mismatch["source_record_id"],
                    *mismatch["transaction_line_ids"],
                    *([mismatch["catalog_snapshot_id"]] if mismatch["catalog_snapshot_id"] else []),
                    *(
                        [mismatch["source_catalog_snapshot_id"]]
                        if mismatch["source_catalog_snapshot_id"]
                        else []
                    ),
                    *(
                        [mismatch["source_catalog_reference_id"]]
                        if mismatch["source_catalog_reference_id"]
                        else []
                    ),
                ]
            )
            cause = "POS source code differs from normalized Product code"
            mismatch_reasoning = (
                f"The linked POS payload contains Product code {mismatch['source_code']}, while "
                f"the normalized transaction line uses {mismatch['normalized_code']}. The "
                "available evidence does not establish that the source mapping is authorized "
                "or that these codes identify the same Product. Confirm the receipt and "
                "source mapping before proposing Product setup or a line correction."
            )
            mismatch_hypothesis = next(
                (
                    hypothesis
                    for hypothesis in result["hypotheses"]
                    if hypothesis.get("cause") == cause
                ),
                None,
            )
            if mismatch_hypothesis is None:
                mismatch_hypothesis = {"cause": cause}
                result["hypotheses"].append(mismatch_hypothesis)
            mismatch_hypothesis.update(
                {
                    "verdict": "inconclusive",
                    "reasoning": mismatch_reasoning,
                    "cited_ids": list(
                        dict.fromkeys(
                            [mismatch["source_record_id"], *mismatch["transaction_line_ids"]]
                        )
                    ),
                    "source_product_code": mismatch["source_code"],
                    "normalized_product_code": mismatch["normalized_code"],
                }
            )
        for hypothesis in result["hypotheses"]:
            cause = str(hypothesis.get("cause", "")).casefold()
            if hypothesis.get("verdict") != "supported":
                continue
            broad_product_absence = (
                "product" in cause
                and any(term in cause for term in ("missing", "absent", "not found", "not set up"))
                and "applied product snapshot" not in cause
            )
            suppressed_code_claim = "product code" in cause and any(
                term in cause for term in ("suppress", "omitted", "blank")
            )
            if broad_product_absence or suppressed_code_claim:
                mismatch = source_code_mismatches[0]
                hypothesis["verdict"] = "inconclusive"
                if (
                    catalog.get("catalog_status") == "applied_snapshot"
                    and mismatch.get("source_catalog_status") == "not_found_in_applied_snapshot"
                    and mismatch.get("normalized_catalog_status") == "not_found_in_applied_snapshot"
                ):
                    hypothesis["reasoning"] = (
                        f"Both POS code {mismatch['source_code']} and normalized code "
                        f"{mismatch['normalized_code']} are absent from the current applied Product "
                        "snapshot. The snapshot has no sale-date history, and the approved mapping is "
                        "unverified, so this does not establish which Product code should apply to the "
                        "transaction date. Confirm the receipt and mapping; if the POS code is valid, "
                        "have the Product steward create the approved Product in ERP and sync it, or "
                        "propose a correction only after confirming "
                        "an existing valid Product."
                    )
                elif mismatch.get("source_catalog_status") == "active":
                    hypothesis["reasoning"] = (
                        f"POS code {mismatch['source_code']} is present in the current Product "
                        f"references, while normalized code {mismatch['normalized_code']} is "
                        "different. Confirm the receipt, approved mapping, and sale-date validity "
                        "before proposing a line correction; do not create a duplicate Product."
                    )
                elif mismatch.get("source_catalog_status"):
                    hypothesis["reasoning"] = (
                        f"The linked source reports {mismatch['source_code']} and the normalized line "
                        f"uses {mismatch['normalized_code']}. The source code lookup reports "
                        f"{mismatch['source_catalog_status'].replace('_', ' ')}, but the approved "
                        "mapping or sale-date applicability is not established. Confirm the receipt "
                        "and mapping before choosing Product setup or a line correction."
                    )
                else:
                    hypothesis["reasoning"] = (
                        f"The POS payload reports Product code {mismatch['source_code']}, while the "
                        f"normalized transaction line uses {mismatch['normalized_code']}. The source "
                        "code was not verified in the Product lookup, so confirm the receipt and "
                        "approved mapping before deciding whether Product setup or a line correction "
                        "is appropriate."
                    )
                hypothesis["cited_ids"] = [
                    cited_id
                    for cited_id in hypothesis.get("cited_ids", [])
                    if cited_id in relevant_ids
                ]
        mismatch = source_code_mismatches[0]
        if (
            catalog.get("catalog_status") == "applied_snapshot"
            and mismatch.get("source_catalog_status") == "not_found_in_applied_snapshot"
            and mismatch.get("normalized_catalog_status") == "not_found_in_applied_snapshot"
        ):
            result["summary"] = (
                f"POS code {mismatch['source_code']} and normalized code {mismatch['normalized_code']} "
                "are both absent from the current Product snapshot. Verify the receipt and approved "
                "mapping, then choose Product setup or a line correction based on the confirmed code."
            )
        elif mismatch.get("source_catalog_status") == "active":
            result["summary"] = (
                f"POS code {mismatch['source_code']} exists in current Product references, while the "
                f"transaction uses {mismatch['normalized_code']}. Confirm the approved mapping and "
                "sale-date validity before proposing a correction."
            )
        else:
            result["summary"] = (
                "The POS source code differs from the normalized Product code. Confirm the receipt and "
                "approved mapping before choosing Product setup or a line correction."
            )
    elif source_code_unverified:
        relevant_ids = {
            identifier
            for check in source_code_unverified
            for identifier in [check["source_record_id"], *check["transaction_line_ids"]]
        }
        source_code_present_but_unlinked = any(
            check.get("source_code_present") is True for check in source_code_unverified
        )
        for hypothesis in result["hypotheses"]:
            cause = str(hypothesis.get("cause", "")).casefold()
            broad_product_absence = (
                "product" in cause
                and any(term in cause for term in ("missing", "absent", "not found", "not set up"))
                and "applied product snapshot" not in cause
            )
            if broad_product_absence and hypothesis.get("verdict") == "supported":
                hypothesis["verdict"] = "inconclusive"
                if source_code_present_but_unlinked:
                    hypothesis["reasoning"] = (
                        "The linked POS payload contains the normalized Product code, but it contains "
                        "multiple Product codes and the source line cannot be tied to the affected "
                        "transaction line. Product setup or line correction remains unverified until "
                        "line-level source mapping is confirmed."
                    )
                else:
                    hypothesis["reasoning"] = (
                        "The Product lookup covers the normalized transaction code, but the linked source "
                        "Product code was not verified from a complete payload. Product setup or line "
                        "correction remains unverified until complete source detail and the approved mapping "
                        "are available."
                    )
                hypothesis["cited_ids"] = [
                    cited_id
                    for cited_id in hypothesis.get("cited_ids", [])
                    if cited_id in relevant_ids
                ]
        if not (validity_separated or incomplete_catalog_absence or downgraded):
            if source_code_present_but_unlinked:
                result["summary"] = (
                    "The linked POS payload contains the normalized Product code, but the source line "
                    "cannot be tied to the affected transaction line. Keep setup or correction unverified "
                    "until line-level source mapping is confirmed."
                )
            else:
                result["summary"] = (
                    "Product absence remains inconclusive because the linked source code was not verified "
                    "against normalized transaction detail. Keep setup or correction unverified until a "
                    "complete source payload is available and the approved mapping is confirmed."
                )
    result["rejected_citations"] = bad
    return result


def build_sdk_tools(
    tools: EvidenceTools,
    specs: list[dict],
    trace: dict,
    captured: dict,
    trusted_seen_ids: set[str] | None = None,
) -> list:
    """Wrap the read-only evidence tools (and the conclusion tool) as in-process Agent SDK tools."""
    from claude_agent_sdk import tool

    def reply(payload) -> dict:
        return {"content": [{"type": "text", "text": dumps(payload)}]}

    tool_lock = asyncio.Lock()

    def evidence_tool(spec: dict):
        @tool(spec["name"], spec["description"], spec["input_schema"])
        async def handler(args):
            async with tool_lock:
                call = {"tool": spec["name"], "args": args}
                trace["tool_calls"].append(call)
                try:
                    async with tools.db.begin_nested():
                        result = await tools.call(spec["name"], args)
                    call.update(_tool_outcome(spec["name"], result))
                    return reply(result)
                except Exception as exc:
                    call["error"] = type(exc).__name__
                    call["status"] = "failed"
                    return reply(
                        {"error": "Evidence lookup failed; this evidence remains unavailable."}
                    )

        return handler

    @tool(CONCLUDE["name"], CONCLUDE["description"], CONCLUDE["input_schema"])
    async def submit(args):
        async with tool_lock:
            if specs and not trace["tool_calls"] and not trusted_seen_ids:
                trace.setdefault("conclusion_attempts", []).append(
                    {
                        "status": "deferred",
                        "reason": "Findings were submitted before any evidence lookup completed.",
                    }
                )
                return reply(
                    {
                        "status": "deferred",
                        "message": "Complete an available evidence lookup before submitting findings.",
                    }
                )
            captured["result"] = validate(
                dict(args),
                tools.seen_ids,
                trusted_seen_ids,
                tools.item_catalog_lookup_for_validation(),
                tools.seen_source_records,
            )
            return reply({"status": "recorded"})

    return [evidence_tool(s) for s in specs] + [submit]


def _tool_outcome(tool_name: str, result: dict) -> dict:
    """Record safe, reviewer-facing metadata for a completed evidence lookup."""
    if result.get("error"):
        return {"status": "failed"}
    result_lists = {
        "list_related_cases": ("items",),
        "list_transactions": ("transactions",),
        "list_transaction_details": ("lines", "taxes", "discounts", "tenders"),
        "lookup_item_catalog": ("items",),
        "lookup_tax_code_references": ("tax_codes",),
        "lookup_tender_references": ("tender_types",),
        "list_control_manifests": ("manifests",),
        "list_shopify_day_totals": ("day_totals",),
        "list_shopify_order_revisions": ("revisions",),
        "list_related_shopify_decisions": ("decisions", "matches"),
        "list_connector_logs": ("connector_logs",),
        "list_bank_settlement_records": ("records",),
        "list_configured_rule_definitions": ("rules",),
        "list_configured_transaction_rule_context": ("findings",),
        "list_register_events": ("events",),
        "get_store_day_totals": ("totals",),
        "list_audited_totals_exports": ("exports",),
        "lookup_ontology": ("matches",),
    }
    if tool_name == "get_source_record":
        count = (
            len(result.get("records", []))
            if isinstance(result.get("records"), list)
            else 1 if result.get("source_record_id") else 0
        )
    elif tool_name == "list_transaction_details":
        count = sum(len(result.get(key, [])) for key in result_lists[tool_name])
    else:
        keys = result_lists.get(tool_name, ())
        if not keys:
            return {"status": "completed"}
        count = sum(len(result.get(key, [])) for key in keys)
    truncated = (
        result.get("truncated") is True
        or result.get("refund_activity_truncated") is True
        or result.get("complete") is False
        or any(value is True for key, value in result.items() if key.endswith("_truncated"))
        or bool(result.get("truncated_components"))
    )
    outcome = {"status": "completed", "records_returned": count, "truncated": truncated}
    if tool_name == "list_configured_transaction_rule_context":
        outcome["observation"] = {
            "configured_transaction_rule_context": _safe_transaction_rule_context(result)
        }
    elif tool_name == "list_transactions" and "refund_count_policy_status" in result:
        outcome["observation"] = {
            "refund_activity": _safe_refund_activity_observation(result)
        }
    elif tool_name == "lookup_item_catalog":
        outcome["observation"] = _safe_product_catalog_observation(result)
    elif tool_name == "get_source_record":
        source_records = result.get("records")
        if not isinstance(source_records, list):
            source_records = [result] if result.get("source_record_id") else []
        safe_records = [_safe_product_source_observation(record) for record in source_records]
        safe_records = [record for record in safe_records if record]
        observation = {"source_records": safe_records}
        if len(safe_records) == 1:
            observation.update(safe_records[0])
        catalog_recheck = result.get("catalog_recheck")
        if isinstance(catalog_recheck, dict) and not catalog_recheck.get("error"):
            observation["catalog_recheck"] = _safe_product_catalog_observation(catalog_recheck)
        outcome["observation"] = observation
    return outcome


def _safe_refund_activity_observation(result: dict) -> dict:
    """Persist the bounded count/rule summary, not another copy of transaction records."""
    counts = []
    rows = result.get("refund_activity_counts")
    rows = rows if isinstance(rows, list) else []
    for row in rows[:100]:
        if not isinstance(row, dict):
            continue
        counts.append(
            {
                key: row[key]
                for key in (
                    "rule_id",
                    "rule_name",
                    "transaction_types",
                    "balance_level",
                    "dimension_value",
                    "currency",
                    "count",
                    "comparison",
                    "limit",
                    "over_limit",
                    "effective_start_date",
                    "effective_end_date",
                )
                if key in row
            }
        )
    observation = {
        "policy_status": result.get("refund_count_policy_status"),
        "release_id": result.get("refund_count_policy_release_id"),
        "scope": result.get("refund_activity_scope"),
        "counts": counts,
    }
    if result.get("refund_activity_truncated") is True or len(rows) > 100:
        observation["truncated"] = True
    return observation


def _safe_product_catalog_observation(result: dict) -> dict:
    """Keep only Product snapshot facts needed to review an agent lookup."""
    observation = {
        key: result[key]
        for key in (
            "catalog_status",
            "catalog_source",
            "catalog_revision",
            "effective_date_support",
            "truncated",
        )
        if isinstance(result.get(key), (str, int, float, bool))
    }
    items = []
    for item in result.get("items", [])[:50] if isinstance(result.get("items"), list) else []:
        if not isinstance(item, dict):
            continue
        safe = {
            key: item[key]
            for key in (
                "item_code",
                "status",
                "name",
                "updated_at",
                "updated_after_case_detection",
                "effective_date_support",
                "valid_on_business_date",
                "catalog_reference_id",
                "catalog_snapshot_id",
            )
            if isinstance(item.get(key), (str, int, float, bool))
        }
        for key in ("source_record_ids", "transaction_line_ids"):
            values = item.get(key)
            if isinstance(values, list):
                safe[key] = [value[:240] for value in values[:50] if isinstance(value, str)]
        items.append(safe)
    observation["items"] = items
    return observation


def _safe_product_source_observation(result: dict) -> dict:
    """Record source lineage and Product-related fields, never the raw POS payload."""
    if not isinstance(result, dict):
        return {}
    observation = {
        key: result[key]
        for key in ("source_record_id", "source_system", "status", "truncated")
        if isinstance(result.get(key), (str, bool))
    }
    payload = result.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = None
    safe_fields = {
        "receipt_id", "transaction_id", "line_id", "item_code", "product_code", "sku",
        "product_id", "record_type", "amount", "item_status", "item_status_effect",
        "product_status", "status_code", "register_id", "cashier_id", "store_id",
        "store_code", "mapping_status", "source_mapping",
    }
    containers = {"item", "items", "line", "lines", "product", "products", "details"}

    def extract(value):
        if isinstance(value, dict):
            safe = {}
            for key, child in value.items():
                normalized = str(key).lower()
                if normalized in safe_fields and isinstance(child, (str, int, float, bool)):
                    safe[str(key)] = child[:240] if isinstance(child, str) else child
                elif normalized in containers and isinstance(child, (dict, list)):
                    nested = extract(child)
                    if nested:
                        safe[str(key)] = nested
            return safe
        if isinstance(value, list):
            return [entry for item in value[:20] if (entry := extract(item))]
        return {}

    context = extract(payload)
    if context:
        observation["source_context"] = context
    return observation


def _safe_transaction_rule_context(result: dict) -> dict:
    """Persist the approved rule context reviewers need, without copying arbitrary tool output."""
    condition_fields = ("field", "operator", "value")
    rule_fields = (
        "source_record_id",
        "rule_id",
        "name",
        "error_code",
        "record_type",
        "match_mode",
        "evaluation_scope",
        "start_date",
        "end_date",
        "location_traits",
        "execution_order",
        "stop_processing",
        "owner",
        "revision",
        "enabled",
        "status",
    )
    findings = []
    for finding in result.get("findings", []):
        if not isinstance(finding, dict):
            continue
        rules = []
        for rule in finding.get("current_rules", []):
            if not isinstance(rule, dict):
                continue
            rules.append(
                {
                    key: rule[key]
                    for key in rule_fields
                    if key in rule and isinstance(rule[key], (str, int, float, bool, type(None)))
                }
                | {
                    "location_traits": [
                        trait
                        for trait in (
                            rule.get("location_traits")
                            if isinstance(rule.get("location_traits"), list)
                            else []
                        )
                        if isinstance(trait, str)
                    ]
                }
                | {
                    "conditions": [
                        {
                            key: condition[key]
                            for key in condition_fields
                            if key in condition
                            and isinstance(condition[key], (str, int, float, bool, type(None)))
                        }
                        for condition in rule.get("conditions", [])
                        if isinstance(condition, dict)
                    ]
                }
            )
        findings.append(
            {
                key: finding[key]
                for key in (
                    "exception_source_record_id",
                    "exception_type",
                    "detection_origin",
                    "detected_rule_id",
                    "detected_rule_name",
                    "current_rule_status",
                )
                if key in finding and isinstance(finding[key], (str, type(None)))
            }
            | {"current_rules": rules}
        )
    raw_scope = result.get("case_scope")
    case_scope = (
        {
            key: raw_scope[key]
            for key in ("store_id", "business_date")
            if isinstance(raw_scope, dict) and isinstance(raw_scope.get(key), str)
        }
        if isinstance(raw_scope, dict)
        else None
    )
    observation = {
        "status": result.get("status") if isinstance(result.get("status"), str) else None,
        "case_scope": case_scope,
        "findings": findings,
    }
    for key in ("release_id", "historical_revision_warning", "reason"):
        value = result.get(key)
        if isinstance(value, str):
            observation[key] = value
    return observation


async def run_via_sdk(
    db,
    case,
    exceptions,
    label: str,
    known_causes: list[str],
    model: str | None = None,
    enabled_tools: list[str] | None = None,
    query_fn=None,
    ontology_context=None,
    specialist_instructions: str | None = None,
    trusted_seen_ids: set[str] | None = None,
    max_cost_usd: float | None = None,
    max_turns: int | None = None,
):
    """Investigate through the Claude Agent SDK (Claude Code OAuth token). Same guardrails as the API path:
    read-only scoped tools, no built-in tools, no settings files, bounded turns, time and spend, validated citations."""
    max_cost_usd = (
        agent_settings.current("investigator_max_cost_usd")
        if max_cost_usd is None
        else max_cost_usd
    )
    max_turns = max_turns or agent_settings.current("investigator_max_turns")
    token = os.getenv("CLAUDE_CODE_OAUTH_TOKEN")
    if not token and query_fn is None:
        return None
    try:
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, create_sdk_mcp_server, query
    except ModuleNotFoundError as exc:
        if exc.name != "claude_agent_sdk":
            raise
        return {"result": None, "trace": {"via": "claude-agent-sdk", "error": "SDK unavailable"}}

    model = model or os.getenv("NIMBUS_LLM_MODEL", DEFAULT_MODEL)
    allowed = set(enabled_tools) if enabled_tools is not None else {t["name"] for t in TOOL_SPECS}
    specs = [t for t in TOOL_SPECS if t["name"] in allowed]
    tools = EvidenceTools(db, case, allowed)
    trace = {
        "model": model,
        "via": "claude-agent-sdk",
        "tool_calls": [],
        "input_tokens": 0,
        "output_tokens": 0,
        "usage_recorded": False,
        "provider_retries": [],
    }
    captured: dict = {}
    server = create_sdk_mcp_server(
        "nimbus", tools=build_sdk_tools(tools, specs, trace, captured, trusted_seen_ids)
    )
    names = [f"mcp__nimbus__{t['name']}" for t in specs] + [f"mcp__nimbus__{CONCLUDE['name']}"]
    options = ClaudeAgentOptions(
        system_prompt=prompts.render("investigator_system"),
        model=model,
        mcp_servers={"nimbus": server},
        tools=[],
        allowed_tools=names,
        setting_sources=[],
        permission_mode="dontAsk",
        max_turns=max_turns + 2,
        max_budget_usd=max_cost_usd,
        env={"CLAUDE_CODE_OAUTH_TOKEN": token or ""},
    )
    amount = sum(e.exception_amount for e in exceptions)
    prompt = (
        _case_prompt(case, label, amount, known_causes)
        + ontology_prompt(ontology_context)
        + (
            "\n" + prompts.render("investigator_assignment", assignment=specialist_instructions)
            if specialist_instructions
            else ""
        )
    )

    async def loop():
        async for m in (query_fn or query)(prompt=prompt, options=options):
            if isinstance(m, ResultMessage):
                usage = getattr(m, "usage", None) or {}
                trace["usage_recorded"] = getattr(m, "usage", None) is not None
                trace["input_tokens"] = (
                    usage.get("input_tokens", 0)
                    if isinstance(usage, dict)
                    else getattr(usage, "input_tokens", 0)
                )
                trace["output_tokens"] = (
                    usage.get("output_tokens", 0)
                    if isinstance(usage, dict)
                    else getattr(usage, "output_tokens", 0)
                )
                trace["cost_usd"] = getattr(m, "total_cost_usd", None)
                trace["turns"] = getattr(m, "num_turns", None)
                subtype = getattr(m, "subtype", None)
                terminal_reason = getattr(m, "terminal_reason", None)
                if (
                    getattr(m, "is_error", False)
                    or subtype
                    in {
                        "error_max_turns",
                        "error_during_execution",
                        "error_claude_code",
                        "error_api",
                    }
                    or terminal_reason
                    in {
                        "api_error",
                        "max_turns",
                        "aborted_streaming",
                        "aborted_tools",
                    }
                ):
                    trace.update(safe_failure_diagnostics(m))
        if (
            trace.get("failure_code")
            in {"timeout", "provider_rate_limit", "provider_unavailable"}
            and not trace["tool_calls"]
        ):
            # The SDK can report transient API failures as terminal ResultMessages
            # instead of raising. Convert only pre-evidence failures into the same
            # bounded retry path used for raised provider errors.
            status = trace.get("api_error_status")
            if isinstance(status, int) and status >= 100:
                error = RuntimeError("Transient provider service failure")
                error.status_code = status
            elif trace.get("failure_code") == "timeout":
                error = TimeoutError("Transient provider timeout")
            else:
                error = ConnectionError("Transient provider connection failure")
            raise error
        return captured.get("result")

    try:
        timeout_seconds = agent_settings.current("investigator_timeout_s")
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        retry_count = 0
        while True:
            for key in ("error", "failure_code", "failure_summary", "api_error_status", "sdk_subtype", "terminal_reason"):
                trace.pop(key, None)
            try:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError()
                result = await asyncio.wait_for(loop(), remaining)
                break
            except Exception as exc:
                retry_reason = _provider_retry_reason(exc)
                delay = (
                    _provider_retry_delay(exc)
                    if retry_reason
                    and retry_count < MAX_TRANSIENT_RETRIES_PER_REQUEST
                    and not trace["tool_calls"]
                    else None
                )
                remaining = deadline - asyncio.get_running_loop().time()
                if delay is None or delay >= remaining:
                    raise
                trace.setdefault("provider_retries", []).append(
                    {
                        "turn": 1,
                        "retry": retry_count + 1,
                        "reason": retry_reason,
                        "wait_seconds": delay,
                    }
                )
                retry_count += 1
                await asyncio.sleep(delay)
    except Exception as exc:
        trace.update(safe_failure_diagnostics(exc))
        return {"result": None, "trace": trace}
    return {"result": result, "trace": trace}


async def _messages_api_loop(
    client,
    model,
    specs,
    messages,
    tools,
    trace,
    *,
    max_turns=None,
    max_output_tokens=None,
    trusted_seen_ids: set[str] | None = None,
):
    max_turns = max_turns or agent_settings.current("investigator_max_turns")
    max_output_tokens = max_output_tokens or agent_settings.current(
        "investigator_max_output_tokens"
    )
    for turn in range(1, max_turns + 1):
        for retry in range(MAX_TRANSIENT_RETRIES_PER_REQUEST + 1):
            try:
                msg = await client.messages.create(
                    model=model,
                    max_tokens=max_output_tokens,
                    system=prompts.render("investigator_system"),
                    tools=specs + [prompts.conclude_spec()],
                    messages=messages,
                )
                break
            except Exception as exc:
                retry_reason = _provider_retry_reason(exc)
                delay = (
                    _provider_retry_delay(exc)
                    if retry_reason and retry < MAX_TRANSIENT_RETRIES_PER_REQUEST
                    else None
                )
                if delay is None:
                    raise
                trace.setdefault("provider_retries", []).append(
                    {
                        "turn": turn,
                        "retry": retry + 1,
                        "reason": retry_reason,
                        "wait_seconds": delay,
                    }
                )
                await asyncio.sleep(delay)
        usage = getattr(msg, "usage", None)
        trace["usage_recorded"] = trace.get("usage_recorded", False) or usage is not None
        trace["input_tokens"] += getattr(usage, "input_tokens", 0) or 0
        trace["output_tokens"] += getattr(usage, "output_tokens", 0) or 0
        tool_uses = [block for block in msg.content if getattr(block, "type", "") == "tool_use"]
        if not tool_uses:
            return None
        submissions = [tool_use for tool_use in tool_uses if tool_use.name == "submit_findings"]
        evidence_uses = [tool_use for tool_use in tool_uses if tool_use.name != "submit_findings"]
        if submissions and not evidence_uses:
            return validate(
                dict(submissions[-1].input),
                tools.seen_ids,
                trusted_seen_ids,
                tools.item_catalog_lookup_for_validation(),
                tools.seen_source_records,
            )

        messages.append({"role": "assistant", "content": msg.content})
        results = []
        for tool_use in tool_uses:
            if tool_use.name == "submit_findings":
                trace.setdefault("conclusion_attempts", []).append(
                    {
                        "status": "deferred",
                        "reason": "Evidence calls were requested in the same response; findings must be resubmitted after reviewing their results.",
                    }
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use.id,
                        "content": dumps(
                            {
                                "status": "deferred",
                                "message": "Review the evidence lookup results from this response, then submit findings in a separate response.",
                            }
                        ),
                    }
                )
                continue
            call = {"tool": tool_use.name, "args": tool_use.input}
            try:
                result = await tools.call(tool_use.name, tool_use.input)
                call.update(_tool_outcome(tool_use.name, result))
            except Exception as exc:
                result = {"error": "Evidence lookup failed; this evidence remains unavailable."}
                call.update({"status": "failed", "error": type(exc).__name__})
            trace["tool_calls"].append(call)
            results.append(
                {"type": "tool_result", "tool_use_id": tool_use.id, "content": dumps(result)}
            )
        messages.append({"role": "user", "content": results})
    return None


async def _run_with_messages_api(
    db,
    case,
    exceptions,
    label: str,
    known_causes: list[str],
    client,
    owns_client: bool,
    model: str | None,
    enabled_tools: list[str] | None,
    ontology_context,
    specialist_instructions: str | None = None,
    trusted_seen_ids: set[str] | None = None,
    max_output_tokens: int | None = None,
    max_turns: int | None = None,
):
    max_turns = max_turns or agent_settings.current("investigator_max_turns")
    max_output_tokens = max_output_tokens or agent_settings.current(
        "investigator_max_output_tokens"
    )
    model = model or os.getenv("NIMBUS_LLM_MODEL", DEFAULT_MODEL)
    allowed = set(enabled_tools) if enabled_tools is not None else {t["name"] for t in TOOL_SPECS}
    specs = [t for t in TOOL_SPECS if t["name"] in allowed]
    tools = EvidenceTools(db, case, allowed)
    amount = sum(e.exception_amount for e in exceptions)
    messages = [
        {
            "role": "user",
            "content": (
                _case_prompt(case, label, amount, known_causes)
                + ontology_prompt(ontology_context)
                + (
                    "\n"
                    + prompts.render("investigator_assignment", assignment=specialist_instructions)
                    if specialist_instructions
                    else ""
                )
            ),
        }
    ]
    trace = {
        "model": model,
        "via": "messages-api",
        "tool_calls": [],
        "input_tokens": 0,
        "output_tokens": 0,
        "usage_recorded": False,
    }

    result = None
    try:
        result = await asyncio.wait_for(
            _messages_api_loop(
                client,
                model,
                specs,
                messages,
                tools,
                trace,
                max_turns=max_turns,
                max_output_tokens=max_output_tokens,
                trusted_seen_ids=trusted_seen_ids,
            ),
            agent_settings.current("investigator_timeout_s"),
        )
    except Exception as exc:  # fall back to the deterministic path, but leave a trace
        trace.update(safe_failure_diagnostics(exc))
    finally:
        if owns_client:
            try:
                await client.close()
            except Exception as exc:
                trace["client_close_error"] = type(exc).__name__
    return {"result": result, "trace": trace}


async def run(
    db,
    case,
    exceptions,
    label: str,
    known_causes: list[str],
    client=None,
    model: str | None = None,
    enabled_tools: list[str] | None = None,
    ontology_context=None,
    specialist_instructions: str | None = None,
    trusted_evidence_ids: set[str] | None = None,
    max_cost_usd: float | None = None,
    max_output_tokens: int | None = None,
    max_turns: int | None = None,
):
    """Return {'result', 'trace'} or None when unavailable or failed.

    Prefers the Claude Agent SDK (Claude Code OAuth token); falls back to the Messages API with an API key.
    """
    started_at = time.monotonic()
    key = os.getenv("ANTHROPIC_API_KEY")
    owns_client = False
    sdk_outcome = None
    if client is None:
        if os.getenv("CLAUDE_CODE_OAUTH_TOKEN"):
            sdk_started_at = time.monotonic()
            sdk_outcome = await run_via_sdk(
                db,
                case,
                exceptions,
                label,
                known_causes,
                model,
                enabled_tools,
                ontology_context=ontology_context,
                specialist_instructions=specialist_instructions,
                trusted_seen_ids=trusted_evidence_ids,
                max_cost_usd=max_cost_usd,
                max_turns=max_turns,
            )
            if sdk_outcome and isinstance(sdk_outcome.get("trace"), dict):
                sdk_outcome["trace"]["latency_ms"] = round(
                    (time.monotonic() - sdk_started_at) * 1000
                )
            if sdk_outcome and (sdk_outcome["result"] or not key):
                sdk_outcome["trace"].setdefault(
                    "provider_attempts",
                    [_provider_attempt("claude-agent-sdk", sdk_outcome)],
                )
                sdk_outcome["trace"]["latency_ms"] = round((time.monotonic() - started_at) * 1000)
                return sdk_outcome
            # The SDK had no findings; use the Messages API when an API key is available.
        if not key:
            return None
        import anthropic

        client = anthropic.AsyncAnthropic(api_key=key)
        owns_client = True

    api_started_at = time.monotonic()
    outcome = await _run_with_messages_api(
        db,
        case,
        exceptions,
        label,
        known_causes,
        client,
        owns_client,
        model,
        enabled_tools,
        ontology_context,
        specialist_instructions,
        trusted_evidence_ids,
        max_output_tokens,
        max_turns,
    )
    if outcome and isinstance(outcome.get("trace"), dict):
        outcome["trace"]["latency_ms"] = round((time.monotonic() - api_started_at) * 1000)
    if outcome and sdk_outcome:
        sdk_trace = sdk_outcome.get("trace") or {}
        api_trace = outcome.get("trace") or {}
        if sdk_trace:
            provider_retries = [
                {**retry, "provider": "claude-agent-sdk"}
                for retry in sdk_trace.get("provider_retries", [])
                if isinstance(retry, dict)
            ] + [
                {**retry, "provider": "messages-api"}
                for retry in api_trace.get("provider_retries", [])
                if isinstance(retry, dict)
            ]
            outcome["trace"] = {
                **api_trace,
                "provider_retries": provider_retries,
                "provider_attempts": [
                    _provider_attempt("claude-agent-sdk", sdk_outcome),
                    _provider_attempt("messages-api", outcome),
                ],
            }
    if outcome and isinstance(outcome.get("trace"), dict):
        outcome["trace"]["latency_ms"] = round((time.monotonic() - started_at) * 1000)
    return outcome


def render(result: dict) -> str:
    lines = [
        f"[Agent-drafted; figures, confidence and authority are deterministic] {result['summary']}"
    ]
    for h in result.get("hypotheses", []):
        lines.append(
            f"- {h['cause']}: {h['verdict']} ({len(h['cited_ids'])} cited) {h['reasoning']}"
        )
    if result.get("contradictions"):
        lines.append("Contradictions: " + "; ".join(result["contradictions"]))
    if result.get("missing_evidence"):
        lines.append("Missing: " + "; ".join(result["missing_evidence"]))
    return "\n".join(lines)
