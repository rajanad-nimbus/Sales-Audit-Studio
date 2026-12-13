"""Read-only evidence tools for the Investigation agent.

Every tool is scoped to one case's store and business date, returns bounded output, and never writes.
Each result carries the ids the agent may cite; the investigator rejects citations not returned here.
"""

import json
from datetime import UTC, date
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from integrations.ontology import ontology
from integrations.ontology.audit_controls import AuditRulesUnavailable, RegisterEventRule
from integrations.ontology.ontology_integration import integration as ontology_integration
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import aliased

from apps.agents.evidence_sources import (
    configured_rule_evaluation_for_day,
    configured_rules_for_case,
    connector_logs_for_case,
    control_manifests_for_case,
    related_shopify_decisions_for_case,
    settlement_records_for_case,
    shopify_day_totals_for_case,
)
from apps.audit.models import AuditEvent
from apps.cases.lineage import case_creation_has_transactions, case_transaction_ids_table
from apps.cases.models import Case as DBCase
from apps.cases.models import Exception as DBException
from apps.cases.models import ExceptionTransaction
from apps.cases.shopify_revision_review import (
    CONFLICT_REASON,
    REVISION_EXCEPTION,
    financial_revision_snapshot,
    stored_source_payload,
)
from apps.controls.foundation.models import FoundationReference
from apps.controls.foundation.product_effectivity import (
    PRODUCT_REFERENCE_CATEGORIES,
    preferred_product_references,
    product_validity,
    reference_validity,
)
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.models import RegisterEvent, ShopifyReferenceSyncState, SourceRecord
from apps.ingest.pos_formats import standard
from apps.ingest.sequence import find_gaps, undismissed_gaps
from apps.ingest.transaction_counts import refund_activity_evidence
from apps.security.sensitive_data import redact_sensitive_preview
from apps.store_days.models import (
    AuditTotal,
    StoreDay,
)
from apps.store_days.readiness import audited_day_ids
from apps.totals.calculation import store_location_traits
from apps.transactions import detail as transaction_detail
from apps.transactions.detail_completeness import expected_line_count_from_source_payload
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from apps.transactions.views import redact_customer_id_preview

MAX_ROWS = 25
MAX_PAYLOAD_CHARS = 1500
MAX_RELATED_FINDINGS_PER_CASE = 8
CONFIGURED_TRANSACTION_RULE_EXCEPTIONS = {
    "DISCOUNT_EXCEEDS_ITEM_PRICE",
    "DISCOUNT_EXCEEDS_TRANSACTION",
    "NEGATIVE_SELLING_PRICE",
}

_SAFE_TRACE_FIELDS = {
    "list_transactions": ("source_system", "transaction_type", "reconciliation_status"),
    "list_register_events": ("event_type", "register_id"),
    "lookup_ontology": ("term", "section"),
}
_SAFE_TRACE_COUNTS = {
    "get_source_record": ("source_record_ids",),
    "list_transaction_details": ("transaction_ids",),
    "lookup_item_catalog": ("item_codes",),
    "lookup_tax_code_references": ("tax_codes",),
    "lookup_tender_references": ("tender_types",),
    "lookup_register_cashier_references": ("transaction_ids",),
    "lookup_store_references": ("transaction_ids",),
}


def safe_tool_input_summary(tool_name: str, args: object) -> str | None:
    """Summarize case-scoped lookup inputs without exposing raw record/payment identifiers."""
    if not isinstance(args, dict):
        return None
    prefix = "Case store and business date"
    if not args:
        return f"{prefix}; no additional filters"
    details = []
    for key in _SAFE_TRACE_FIELDS.get(tool_name, ()):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            details.append(f"{key.replace('_', ' ').capitalize()}: {value.strip()[:80]}")
    for key in _SAFE_TRACE_COUNTS.get(tool_name, ()):
        value = args.get(key)
        if isinstance(value, list):
            noun = (
                "source record"
                if key == "source_record_ids"
                else key.replace("_", " ").removesuffix("s")
            )
            details.append(f"{len(value)} {noun}{'' if len(value) == 1 else 's'} selected")
    if tool_name == "get_source_record" and args.get("source_record_id"):
        details.append("Selected source record; identifier kept private")
    return f"{prefix}; " + (" · ".join(details) if details else "filter values omitted")


def _count_rule_breaches(observed: int, rule: RegisterEventRule) -> bool:
    return {
        "GT": observed > rule.threshold,
        "GTE": observed >= rule.threshold,
    }[rule.comparison]


TOOL_SPECS = [
    {
        "name": "list_related_cases",
        "description": "List other cases linked to the exact same transaction IDs as this case, scoped to the same store and business date. Same-day proximity is not a link. Returns finding types and statuses so independent issues are not conflated.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_transactions",
        "description": "List canonical transactions for the case's store and business date. Optional filters.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_system": {
                    "type": "string",
                    "description": "POS, Processor, Bank, ERP or Shopify",
                },
                "transaction_type": {"type": "string"},
                "reconciliation_status": {"type": "string"},
                "payment_reference": {"type": "string"},
            },
        },
    },
    {
        "name": "get_source_record",
        "description": "Fetch one or more raw source payloads (each safely truncated) for source record IDs returned by the case-scoped evidence tools. Use source_record_ids to fetch all linked transaction records in one call.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source_record_id": {"type": "string"},
                "source_record_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Up to 25 source record IDs already returned by case-scoped evidence tools.",
                },
            },
        },
    },
    {
        "name": "list_transaction_details",
        "description": "List item lines, taxes, discounts and tenders for transactions returned by list_transactions, with signed detail-to-header and tender-to-header arithmetic.",
        "input_schema": {
            "type": "object",
            "properties": {
                "transaction_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Transaction IDs returned by list_transactions; omit to inspect all returned transactions.",
                }
            },
        },
    },
    {
        "name": "lookup_item_catalog",
        "description": "Check item codes returned by this case's transaction details or a complete linked POS/OMS source record already retrieved for this case. Do not infer or invent codes. Distinguishes an applied catalog snapshot from partial manually governed references and reports whether effective-date data exists.",
        "input_schema": {
            "type": "object",
            "properties": {
                "item_codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Exact item codes returned by list_transaction_details or a complete linked source record already fetched with get_source_record. Omit to check every returned transaction line.",
                }
            },
        },
    },
    {
        "name": "lookup_tax_code_references",
        "description": "Check tax codes present in this case's transaction detail against governed TaxCode references. Reports whether rate and effective-date attributes are present.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tax_codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Tax codes returned by list_transaction_details; omit to check every returned code.",
                }
            },
        },
    },
    {
        "name": "lookup_tender_references",
        "description": "Check only tender types present in this case's transaction details against current governed Tender references. Returns safe tender limits and reference requirements, never payment references or authorization data.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tender_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Tender types returned by list_transaction_details; omit to check every returned type.",
                }
            },
        },
    },
    {
        "name": "lookup_register_cashier_references",
        "description": "Compare Register and Cashier IDs from transactions returned for this case with current active and inactive references. Reports unconfigured catalogs separately from missing or inactive IDs; current references do not prove historical validity.",
        "input_schema": {
            "type": "object",
            "properties": {
                "transaction_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Transaction IDs returned by list_transactions; omit to inspect all returned transactions.",
                }
            },
        },
    },
    {
        "name": "lookup_store_references",
        "description": "Compare the original POS/OMS Store code linked to each case transaction with current active and inactive Store references. Returns the raw source code separately from the case Store Day scope, reports an unconfigured catalog separately, and checks recorded effective dates against the sale date.",
        "input_schema": {
            "type": "object",
            "properties": {
                "transaction_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Transaction IDs returned by list_transactions; omit to inspect all returned transactions.",
                }
            },
        },
    },
    {
        "name": "list_control_manifests",
        "description": "List POS control totals and delivery manifests for the case's store and business date.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_shopify_day_totals",
        "description": "List Shopify's declared order/refund count and amount for this store and business date, including prior revisions.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_shopify_order_revisions",
        "description": "For SHOPIFY_ORDER_REVISION_REVIEW cases, compare the canonical Shopify order with each quarantined financial revision. Returns allowlisted financial details and citable source record IDs; never returns customer or payment credentials.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_related_shopify_decisions",
        "description": "List earlier Finance-approved case decisions and approved manual reconciliation matches for the exact Shopify order ID in this store; proposals, rejected matches, later decisions, and other orders are excluded, while duplicates and conflicting decisions remain visible.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_connector_logs",
        "description": "List sanitized scheduled Shopify sync outcomes whose fetch window overlaps this store day. An event is scoped only when its recorded store and window match the case.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_bank_settlement_records",
        "description": "List processor settlements and bank deposits for the case's store and settlement date, including source business dates and references.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_configured_rule_definitions",
        "description": "List the exact configured total rules that raised CONFIGURED_RULE_VARIANCE exceptions on this case, including revision, threshold, scope, order, and approval state. Includes per-rule outcomes only when a recorded snapshot matches the current non-stale Store Day audit version.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_configured_transaction_rule_context",
        "description": "For case findings without a known specialist route, show the persisted detection rule identity and matching current approved transaction-rule definitions separately. Current definitions do not prove which revision was applied historically.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_register_events",
        "description": "List till and drawer events for the case's store and business date, with per-register no-sale counts and exact earlier-sale lookup for void references. A same-number sale from another register is only a candidate, and no current match does not establish feed completeness.",
        "input_schema": {
            "type": "object",
            "properties": {
                "event_type": {"type": "string"},
                "register_id": {"type": "string"},
                "transaction_number": {"type": "string"},
            },
        },
    },
    {
        "name": "get_store_day_totals",
        "description": "Current calculated vs declared Sales Audit totals, audit version, freshness, audited status, and Store Day status.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_audited_totals_exports",
        "description": "List outbound audited-total export batches for the case's Store Day, including total version, destination, delivery status, and receiver reference. Compare each export version with the current signed-off Store Day version. A receiver acknowledgment confirms export receipt only; it does not confirm ledger posting or reconciliation.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "lookup_ontology",
        "description": (
            "Search the approved enterprise ontology (business rules, glossary, metrics) for a term. "
            "Definitions are reference data, not evidence about this case, and cannot be cited."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "term": {"type": "string"},
                "section": {
                    "type": "string",
                    "description": "business-rules, glossary, metrics, entities, relationships or workflows",
                },
            },
            "required": ["term"],
        },
    },
]


def _money(v):
    return str(v) if isinstance(v, Decimal) else v


class EvidenceTools:
    def __init__(self, db, case, allowed: set[str] | None = None):
        self.db, self.case, self.allowed = db, case, allowed
        self.seen_ids: set[str] = set()  # ids the agent has legitimately been shown
        self.seen_transaction_ids: set[str] = set()
        self.seen_detail_transaction_ids: set[str] = set()
        self.last_item_catalog_lookup: dict | None = None
        self.item_catalog_lookups: list[dict] = []
        self.seen_source_records: dict[str, dict] = {}

    async def call(self, name: str, args: dict) -> dict:
        if self.allowed is not None and name not in self.allowed:
            return {"error": f"tool {name} is disabled"}
        fn = {
            "list_related_cases": self.list_related_cases,
            "list_transactions": self.list_transactions,
            "get_source_record": self.get_source_record,
            "list_transaction_details": self.list_transaction_details,
            "lookup_item_catalog": self.lookup_item_catalog,
            "lookup_tax_code_references": self.lookup_tax_code_references,
            "lookup_tender_references": self.lookup_tender_references,
            "lookup_register_cashier_references": self.lookup_register_cashier_references,
            "lookup_store_references": self.lookup_store_references,
            "list_control_manifests": self.list_control_manifests,
            "list_shopify_day_totals": self.list_shopify_day_totals,
            "list_shopify_order_revisions": self.list_shopify_order_revisions,
            "list_related_shopify_decisions": self.list_related_shopify_decisions,
            "list_connector_logs": self.list_connector_logs,
            "list_bank_settlement_records": self.list_bank_settlement_records,
            "list_configured_rule_definitions": self.list_configured_rule_definitions,
            "list_configured_transaction_rule_context": self.list_configured_transaction_rule_context,
            "list_register_events": self.list_register_events,
            "get_store_day_totals": self.get_store_day_totals,
            "list_audited_totals_exports": self.list_audited_totals_exports,
            "lookup_ontology": self.lookup_ontology,
        }.get(name)
        if not fn:
            return {"error": f"unknown tool {name}"}
        try:
            result = await fn(**(args or {}))
            if name == "lookup_item_catalog" and not result.get("error"):
                self.last_item_catalog_lookup = result
                self.item_catalog_lookups.append(result)
            elif name == "get_source_record" and not result.get("error"):
                source_records = (
                    result.get("records", [])
                    if isinstance(result.get("records"), list)
                    else [result]
                )
                for source_record in source_records:
                    if (
                        isinstance(source_record, dict)
                        and isinstance(source_record.get("source_record_id"), str)
                        and source_record.get("source_record_id")
                    ):
                        self.seen_source_records[source_record["source_record_id"]] = source_record
                if self.allowed is None or "lookup_item_catalog" in self.allowed:
                    catalog_recheck = await self.lookup_item_catalog()
                    if not catalog_recheck.get("error"):
                        self.last_item_catalog_lookup = catalog_recheck
                        self.item_catalog_lookups.append(catalog_recheck)
                        result["catalog_recheck"] = catalog_recheck
            return result
        except TypeError:
            return {"error": "invalid arguments"}

    def item_catalog_lookup_for_validation(self) -> dict | None:
        """Combine successful per-code lookups without hiding snapshot changes or partial results."""
        if not self.item_catalog_lookups:
            return None
        lookups = self.item_catalog_lookups
        statuses = {result.get("catalog_status") for result in lookups}
        snapshots = {result.get("catalog_snapshot_id") for result in lookups}
        revisions = {result.get("catalog_revision") for result in lookups}
        snapshot_consistent = len(statuses) == 1 and len(snapshots) == 1 and len(revisions) == 1
        merged_items: dict[tuple[str, str | None], dict] = {}
        for result in lookups:
            for item in result.get("items", []):
                if not isinstance(item, dict) or not isinstance(item.get("item_code"), str):
                    continue
                key = (item["item_code"], item.get("catalog_snapshot_id"))
                merged = merged_items.setdefault(key, item.copy())
                for field in ("transaction_line_ids", "transaction_ids", "source_record_ids"):
                    values = set(merged.get(field, [])) | set(item.get(field, []))
                    if values:
                        merged[field] = sorted(values)
        combined = lookups[-1].copy()
        combined["items"] = list(merged_items.values())
        combined["truncated"] = any(result.get("truncated") is True for result in lookups)
        if not snapshot_consistent:
            combined["catalog_status"] = "catalog_snapshot_changed_during_lookup"
            combined["truncated"] = True
        return combined

    async def list_related_cases(self):
        """Return separately managed findings linked to the exact same persisted transactions."""
        case_id = getattr(self.case, "id", None)
        if not case_id:
            return {"linked": False, "items": [], "truncated": False}

        has_lineage = await self.db.scalar(
            select(case_creation_has_transactions(self.db, AuditEvent))
            .where(
                AuditEvent.case_id == case_id,
                AuditEvent.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                case_creation_has_transactions(self.db, AuditEvent),
            )
            .limit(1)
        )
        if not has_lineage:
            return {"linked": False, "items": [], "truncated": False}

        source_event = aliased(AuditEvent)
        source_ids = case_transaction_ids_table(self.db, source_event)
        source_transactions = (
            select(source_ids.c.value)
            .select_from(source_event)
            .join(source_ids, true())
            .where(
                source_event.case_id == case_id,
                source_event.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                case_creation_has_transactions(self.db, source_event),
            )
            .distinct()
            .subquery()
        )

        related_event = aliased(AuditEvent)
        related_ids = case_transaction_ids_table(self.db, related_event)
        query = (
            select(
                DBCase.id,
                DBCase.case_number,
                DBCase.case_type,
                DBCase.status,
                func.count(func.distinct(related_ids.c.value)).label("shared_transaction_count"),
            )
            .select_from(DBCase)
            .join(related_event, related_event.case_id == DBCase.id)
            .join(related_ids, true())
            .join(source_transactions, source_transactions.c.value == related_ids.c.value)
            .where(
                DBCase.id != case_id,
                DBCase.store_id == self.case.store_id,
                DBCase.business_date == self.case.business_date,
                related_event.event_type.in_(("CASE_CREATED", "CASE_UPDATED")),
                case_creation_has_transactions(self.db, related_event),
            )
            .group_by(DBCase.id, DBCase.case_number, DBCase.case_type, DBCase.status)
            .order_by(DBCase.case_number, DBCase.id)
            .limit(MAX_ROWS + 1)
        )
        rows = (await self.db.execute(query)).all()
        truncated = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        case_ids = [row.id for row in rows]
        ranked_findings = (
            select(
                DBException.case_id,
                DBException.id,
                DBException.exception_type,
                DBException.status,
                func.row_number()
                .over(
                    partition_by=DBException.case_id,
                    order_by=(DBException.exception_type, DBException.id),
                )
                .label("finding_rank"),
            )
            .where(DBException.case_id.in_(case_ids))
            .subquery()
        )
        exception_rows = (
            (
                await self.db.execute(
                    select(ranked_findings).where(
                        ranked_findings.c.finding_rank <= MAX_RELATED_FINDINGS_PER_CASE + 1
                    )
                )
            ).all()
            if case_ids
            else []
        )
        findings: dict[str, list[dict]] = {}
        truncated_findings: set[str] = set()
        for related_case_id, exception_id, exception_type, status, rank in exception_rows:
            if rank > MAX_RELATED_FINDINGS_PER_CASE:
                truncated_findings.add(related_case_id)
                continue
            self.seen_ids.add(exception_id)
            findings.setdefault(related_case_id, []).append(
                {"id": exception_id, "type": exception_type, "status": status}
            )
        truncated = truncated or bool(truncated_findings)

        items = []
        for row in rows:
            self.seen_ids.add(row.id)
            items.append(
                {
                    "case_id": row.id,
                    "case_number": row.case_number,
                    "case_type": row.case_type,
                    "status": row.status,
                    "shared_transaction_count": row.shared_transaction_count,
                    "findings": findings.get(row.id, []),
                    "findings_truncated": row.id in truncated_findings,
                }
            )
        return {"linked": True, "items": items, "truncated": truncated}

    async def list_transactions(
        self,
        source_system=None,
        transaction_type=None,
        reconciliation_status=None,
        payment_reference=None,
    ):
        linked_case_transactions = None
        if case_id := getattr(self.case, "id", None):
            linked_case_transactions = (
                select(ExceptionTransaction.transaction_id)
                .join(DBException, DBException.id == ExceptionTransaction.exception_id)
                .where(DBException.case_id == case_id)
            )
        q = (
            select(CanonicalTransaction, SourceRecord.source_system)
            .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .where(
                CanonicalTransaction.business_date == self.case.business_date,
                CanonicalTransaction.store_id == self.case.store_id,
            )
        )
        if source_system:
            q = q.where(SourceRecord.source_system == source_system)
        if transaction_type:
            q = q.where(CanonicalTransaction.transaction_type == transaction_type)
        if reconciliation_status:
            q = q.where(CanonicalTransaction.reconciliation_status == reconciliation_status)
        if payment_reference:
            q = q.where(CanonicalTransaction.payment_reference == payment_reference)
        rows = (
            await self.db.execute(
                q.order_by(
                    *(
                        [CanonicalTransaction.id.in_(linked_case_transactions).desc()]
                        if linked_case_transactions is not None
                        else []
                    ),
                    CanonicalTransaction.event_timestamp,
                    CanonicalTransaction.id,
                ).limit(MAX_ROWS + 1)
            )
        ).all()
        out = []
        for t, system in rows[:MAX_ROWS]:
            self.seen_ids.update({t.id, t.source_record_id})
            self.seen_transaction_ids.add(t.id)
            out.append(
                {
                    "transaction_id": t.id,
                    "source_record_id": t.source_record_id,
                    "source_system": system,
                    "type": t.transaction_type,
                    "business_date": t.business_date,
                    "processing_timestamp": t.processing_timestamp.isoformat()
                    if t.processing_timestamp
                    else None,
                    "register_id": t.register_id,
                    "transaction_number": t.transaction_number,
                    "amount": _money(t.signed_amount),
                    "currency": t.currency,
                    "tender": t.tender_type,
                    "payment_reference": t.payment_reference,
                    "original_reference": t.original_reference,
                    "settlement_date": t.settlement_date,
                    "event_time": t.event_timestamp.isoformat(),
                    "status": t.reconciliation_status,
                }
            )
        is_refund_activity_case = "EXCESSIVE_REFUNDS" in getattr(
            self.case, "exception_types", ()
        )
        if not is_refund_activity_case and (case_id := getattr(self.case, "id", None)):
            is_refund_activity_case = bool(
                await self.db.scalar(
                    select(func.count())
                    .select_from(DBException)
                    .where(
                        DBException.case_id == case_id,
                        DBException.exception_type == "EXCESSIVE_REFUNDS",
                    )
                )
            )
        result = {
            "transactions": out,
            "truncated": len(rows) > MAX_ROWS,
        }
        if is_refund_activity_case:
            refund_evidence = await refund_activity_evidence(
                self.db, self.case.store_id, self.case.business_date
            )
            result.update(
                {
                    "refund_count_policy_status": refund_evidence["policy_status"],
                    "refund_count_policy_release_id": refund_evidence.get("release_id"),
                    "refund_activity_counts": refund_evidence["counts"],
                    "refund_activity_scope": refund_evidence.get("scope"),
                    "refund_activity_truncated": refund_evidence.get("truncated", False),
                }
            )
        return result

    async def list_register_events(
        self, event_type=None, register_id=None, transaction_number=None
    ):
        q = select(RegisterEvent).where(
            RegisterEvent.store_id == self.case.store_id,
            RegisterEvent.business_date == self.case.business_date,
        )
        if event_type:
            q = q.where(RegisterEvent.event_type == event_type)
        if register_id:
            q = q.where(RegisterEvent.register_id == register_id)
        if transaction_number:
            q = q.where(RegisterEvent.transaction_number == transaction_number)
        rows = (
            (
                await self.db.execute(
                    q.order_by(RegisterEvent.event_time, RegisterEvent.id).limit(MAX_ROWS + 1)
                )
            )
            .scalars()
            .all()
        )
        events = rows[:MAX_ROWS]
        original_numbers = {
            event.original_transaction_number
            for event in events
            if str(event.event_type).lower() == standard.VOID
            and event.original_transaction_number
            and event.original_transaction_number.strip()
        }
        original_sales = []
        original_sales_truncated = False
        if original_numbers:
            original_sales = (
                (
                    await self.db.execute(
                        select(CanonicalTransaction)
                        .join(
                            SourceRecord,
                            SourceRecord.id == CanonicalTransaction.source_record_id,
                        )
                        .where(
                            CanonicalTransaction.store_id == self.case.store_id,
                            CanonicalTransaction.business_date == self.case.business_date,
                            CanonicalTransaction.transaction_type == "Sale",
                            SourceRecord.source_system == "POS",
                            CanonicalTransaction.transaction_number.in_(original_numbers),
                        )
                        .order_by(
                            CanonicalTransaction.register_id,
                            CanonicalTransaction.transaction_number,
                            CanonicalTransaction.event_timestamp,
                            CanonicalTransaction.id,
                        )
                        .limit(MAX_ROWS + 1)
                    )
                )
                .scalars()
                .all()
            )
            original_sales_truncated = len(original_sales) > MAX_ROWS
            original_sales = original_sales[:MAX_ROWS]
        sales_by_number = {}
        for sale in original_sales:
            sales_by_number.setdefault(sale.transaction_number, []).append(sale)
        out = []
        for event in events:
            self.seen_ids.add(event.id)
            event_details = event.details if isinstance(event.details, dict) else {}
            exact_originals = []
            other_register_candidates = []
            original_lookup_status = None
            if str(event.event_type).lower() == standard.VOID and event.original_transaction_number:
                if original_sales_truncated:
                    original_lookup_status = "search_truncated"
                else:
                    for sale in sales_by_number.get(event.original_transaction_number, []):
                        if sale.event_timestamp > event.event_time:
                            continue
                        self.seen_ids.add(sale.id)
                        if sale.source_record_id:
                            self.seen_ids.add(sale.source_record_id)
                        match = {
                            "transaction_id": sale.id,
                            "source_record_id": sale.source_record_id,
                            "register_id": sale.register_id,
                            "transaction_number": sale.transaction_number,
                            "event_timestamp": sale.event_timestamp.isoformat(),
                            "amount": _money(sale.signed_amount),
                        }
                        expected_register_id = event.original_register_id or event.register_id
                        if sale.register_id == expected_register_id:
                            exact_originals.append(match)
                        else:
                            other_register_candidates.append(match)
                    original_lookup_status = (
                        "found_unique"
                        if len(exact_originals) == 1
                        else "ambiguous"
                        if len(exact_originals) > 1
                        else "not_found_in_current_feed"
                    )
            out.append(
                {
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "sub_type": event.sub_type,
                    "register_id": event.register_id,
                    "cashier_id": event.cashier_id,
                    "transaction_number": event.transaction_number,
                    "original_transaction_number": event.original_transaction_number,
                    "original_register_id": event.original_register_id or event.register_id,
                    "original_lookup_status": original_lookup_status,
                    "original_matches": exact_originals,
                    "same_number_other_register_candidates": other_register_candidates,
                    "reason_code": event.reason_code,
                    "reason_prompt_status": (
                        "explicitly_skipped"
                        if event_details.get("reason_prompt_skipped") is True
                        else "not_skipped"
                        if event_details.get("reason_prompt_skipped") is False
                        else "not_recorded"
                    ),
                    "event_time": event.event_time.isoformat(),
                    "amount": _money(event.amount),
                    "currency": event.currency,
                    "audited": event.audited,
                    "audit_code": event.audit_code,
                    "audit_rule_id": event.audit_rule_id,
                    "audit_rule_name": event.audit_rule_name,
                }
            )
        no_sale_rows = (
            await self.db.execute(
                select(
                    RegisterEvent.register_id,
                    RegisterEvent.cashier_id,
                    func.count(RegisterEvent.id),
                )
                .where(
                    RegisterEvent.store_id == self.case.store_id,
                    RegisterEvent.business_date == self.case.business_date,
                    RegisterEvent.event_type == standard.NO_SALE,
                )
                .group_by(RegisterEvent.register_id, RegisterEvent.cashier_id)
                .order_by(RegisterEvent.register_id, RegisterEvent.cashier_id)
            )
        ).all()
        register_counts: dict[str, int] = {}
        cashier_counts: dict[str, int] = {}
        total_no_sales = 0
        for register_id, cashier_id, count in no_sale_rows:
            total_no_sales += count
            if register_id:
                register_counts[register_id] = register_counts.get(register_id, 0) + count
            if cashier_id:
                cashier_counts[cashier_id] = cashier_counts.get(cashier_id, 0) + count
        no_sale_rules: list[RegisterEventRule] = []
        no_sale_policy_status = "no_active_rule"
        store_traits = set()
        location_traits_unverified = False
        try:
            controls = ontology_integration.audit_controls()
        except AuditRulesUnavailable:
            no_sale_policy_status = "unavailable"
        else:
            candidate_rules = [
                rule
                for rule in controls.register_event_rules
                if (rule.start_date is None or rule.start_date <= self.case.business_date)
                and (rule.end_date is None or rule.end_date >= self.case.business_date)
            ]
            if any(rule.location_traits for rule in candidate_rules):
                try:
                    store_traits = await store_location_traits(self.db, self.case.store_id)
                except ValueError:
                    candidate_rules = []
                    no_sale_policy_status = "location_traits_unverified"
                    location_traits_unverified = True
                else:
                    candidate_rules = [
                        rule
                        for rule in candidate_rules
                        if not rule.location_traits
                        or bool(set(rule.location_traits) & store_traits)
                    ]
            no_sale_rules = [
                rule for rule in candidate_rules if rule.event_type == standard.NO_SALE
            ]
            if no_sale_rules:
                no_sale_policy_status = "active"

        no_sale_counts = []
        if no_sale_rules:
            for rule in no_sale_rules:
                dimensions = (
                    [(None, total_no_sales)]
                    if rule.balance_level == "Store"
                    else sorted(register_counts.items())
                    if rule.balance_level == "Register"
                    else sorted(cashier_counts.items())
                )
                for dimension, count in dimensions:
                    no_sale_counts.append(
                        {
                            "rule_id": rule.id,
                            "rule_name": rule.name,
                            "balance_level": rule.balance_level,
                            "dimension_value": dimension,
                            "count": count,
                            "comparison": rule.comparison,
                            "limit": rule.threshold,
                            "over_limit": _count_rule_breaches(count, rule),
                        }
                    )
        else:
            no_sale_counts = [
                {
                    "rule_id": None,
                    "rule_name": None,
                    "balance_level": "Register",
                    "dimension_value": register_id,
                    "count": count,
                    "comparison": None,
                    "limit": None,
                    "over_limit": None,
                }
                for register_id, count in sorted(register_counts.items())
            ]
        post_void_rows = (
            await self.db.execute(
                select(
                    RegisterEvent.register_id,
                    RegisterEvent.cashier_id,
                    func.count(RegisterEvent.id),
                )
                .where(
                    RegisterEvent.store_id == self.case.store_id,
                    RegisterEvent.business_date == self.case.business_date,
                    RegisterEvent.event_type == standard.POST_VOID,
                )
                .group_by(RegisterEvent.register_id, RegisterEvent.cashier_id)
                .order_by(RegisterEvent.register_id, RegisterEvent.cashier_id)
            )
        ).all()
        post_void_register_counts: dict[str, int] = {}
        post_void_cashier_counts: dict[str, int] = {}
        total_post_voids = 0
        for register_id, cashier_id, count in post_void_rows:
            total_post_voids += count
            if register_id:
                post_void_register_counts[register_id] = (
                    post_void_register_counts.get(register_id, 0) + count
                )
            if cashier_id:
                post_void_cashier_counts[cashier_id] = (
                    post_void_cashier_counts.get(cashier_id, 0) + count
                )
        post_void_rules = [
            rule
            for rule in controls.register_event_rules
            if rule.event_type == standard.POST_VOID
            and (rule.start_date is None or rule.start_date <= self.case.business_date)
            and (rule.end_date is None or rule.end_date >= self.case.business_date)
            and (
                not rule.location_traits
                or bool(set(rule.location_traits) & store_traits)
            )
        ] if not location_traits_unverified and no_sale_policy_status != "unavailable" else []
        post_void_policy_status = (
            "unavailable"
            if no_sale_policy_status == "unavailable"
            else "location_traits_unverified"
            if location_traits_unverified
            else "active"
            if post_void_rules
            else "no_active_rule"
        )
        post_void_counts = []
        for rule in post_void_rules:
            dimensions = (
                [(None, total_post_voids)]
                if rule.balance_level == "Store"
                else sorted(post_void_register_counts.items())
                if rule.balance_level == "Register"
                else sorted(post_void_cashier_counts.items())
            )
            post_void_counts.extend(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.name,
                    "balance_level": rule.balance_level,
                    "dimension_value": dimension,
                    "count": count,
                    "comparison": rule.comparison,
                    "limit": rule.threshold,
                    "over_limit": _count_rule_breaches(count, rule),
                }
                for dimension, count in dimensions
            )
        if not post_void_rules:
            post_void_counts = [
                {
                    "rule_id": None,
                    "rule_name": None,
                    "balance_level": "Register",
                    "dimension_value": register_id,
                    "count": count,
                    "comparison": None,
                    "limit": None,
                    "over_limit": None,
                }
                for register_id, count in sorted(post_void_register_counts.items())
            ]
        pos_transaction_ids = set(
            (
                await self.db.execute(
                    select(CanonicalTransaction.id)
                    .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                    .where(
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                        SourceRecord.source_system == "POS",
                    )
                )
            ).scalars()
        )
        all_register_event_ids = set(
            (
                await self.db.execute(
                    select(RegisterEvent.id).where(
                        RegisterEvent.store_id == self.case.store_id,
                        RegisterEvent.business_date == self.case.business_date,
                    )
                )
            ).scalars()
        )
        sequence_evidence_complete = pos_transaction_ids.issubset(
            self.seen_transaction_ids
        ) and all_register_event_ids.issubset({event["event_id"] for event in out})
        sequence_scan = {
            "scope": "current POS transactions and register events for this store and business date",
            "completeness": "complete_for_observed_records"
            if sequence_evidence_complete
            else "incomplete_records_not_all_visible",
            "interpretation": (
                "An internal sequence gap is a review signal; this scan does not prove why a number is absent or that the feed is complete."
            ),
            "registers": [],
        }
        if sequence_evidence_complete:
            found_gaps = await find_gaps(
                self.db,
                business_date=self.case.business_date,
                store_id=self.case.store_id,
            )
            active_gaps = await undismissed_gaps(self.db, found_gaps)
            register_gaps = active_gaps.get((self.case.store_id, self.case.business_date), {})
            all_register_gaps = found_gaps.get((self.case.store_id, self.case.business_date), {})
            day_id = await self.db.scalar(
                select(StoreDay.id).where(
                    StoreDay.store_id == self.case.store_id,
                    StoreDay.business_date == self.case.business_date,
                )
            )
            decision_rows = (
                (
                    await self.db.execute(
                        select(AuditEvent)
                        .where(
                            AuditEvent.object_type == "RegisterSequenceGap",
                            AuditEvent.object_id == day_id,
                            AuditEvent.event_type.in_(
                                [
                                    "REGISTER_SEQUENCE_GAP_DISMISSED",
                                    "REGISTER_SEQUENCE_GAP_RESTORED",
                                ]
                            ),
                        )
                        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                    )
                )
                .scalars()
                .all()
                if day_id
                else []
            )
            latest_decisions = {}
            for decision in decision_rows:
                state = decision.after_state or {}
                key = (str(state.get("register_id") or ""), state.get("transaction_number"))
                if key[0] and key[1] is not None:
                    latest_decisions.setdefault(key, decision)
            register_ids = set(all_register_gaps) | {
                register for register, _number in latest_decisions
            }
            register_rows = []
            total_gaps = 0
            any_register_truncated = False
            for register in sorted(register_ids):
                missing = all_register_gaps.get(register, [])
                active = set(register_gaps.get(register, []))
                dismissed = []
                restored = []
                for (decision_register, number), decision in latest_decisions.items():
                    if decision_register != register:
                        continue
                    state = decision.after_state or {}
                    try:
                        parsed_number = int(number)
                    except (TypeError, ValueError):
                        continue
                    if parsed_number not in missing:
                        continue
                    self.seen_ids.add(decision.id)
                    disposition = {
                        "number": parsed_number,
                        "reason": state.get("reason"),
                        "actor": decision.actor,
                        "decided_at": decision.created_at.isoformat(),
                        "event_id": decision.id,
                    }
                    if decision.event_type == "REGISTER_SEQUENCE_GAP_DISMISSED":
                        active.discard(parsed_number)
                        dismissed.append(disposition)
                    else:
                        restored.append(disposition)
                total_gaps += len(missing)
                any_register_truncated = any_register_truncated or len(missing) > MAX_ROWS
                register_rows.append(
                    {
                        "register_id": register,
                        "missing_numbers": sorted(active)[:MAX_ROWS],
                        "dismissed": sorted(dismissed, key=lambda item: item["number"])[:MAX_ROWS],
                        "restored": sorted(restored, key=lambda item: item["number"])[:MAX_ROWS],
                    }
                )
            has_active = any(row["missing_numbers"] for row in register_rows)
            has_dismissed = any(row["dismissed"] for row in register_rows)
            sequence_scan["status"] = (
                "active_gaps_found"
                if has_active
                else "current_gaps_dismissed"
                if has_dismissed
                else "no_internal_gaps_in_observed_records"
            )
            sequence_scan["registers"] = register_rows
            sequence_scan["truncated"] = total_gaps > MAX_ROWS or any_register_truncated
        else:
            sequence_scan["status"] = "incomplete_evidence"
            sequence_scan["truncated"] = len(rows) > MAX_ROWS
        return {
            "events": out,
            "truncated": len(rows) > MAX_ROWS,
            "sequence_scan": sequence_scan,
            "no_sale_policy_status": no_sale_policy_status,
            "no_sale_counts": no_sale_counts,
            "post_void_policy_status": post_void_policy_status,
            "post_void_counts": post_void_counts,
        }

    async def list_control_manifests(self):
        rows, truncated = await control_manifests_for_case(
            self.db, self.case.store_id, self.case.business_date
        )
        out = []
        for record, payload in rows:
            self.seen_ids.add(record.id)
            out.append(
                {
                    "source_record_id": record.id,
                    "delivery_id": record.delivery_id,
                    "status": record.status,
                    "store_id": payload.get("store_id"),
                    "business_date": payload.get("business_date"),
                    "register_id": payload.get("register_id"),
                    "declared_count": payload.get("declared_count"),
                    "declared_total": payload.get("declared_total"),
                    "expected_count": payload.get("expected_count"),
                    "received_count": payload.get("received_count"),
                    "record_count": payload.get("record_count"),
                    "currency": payload.get("currency", "USD"),
                    "received_at": record.received_at.isoformat(),
                }
            )
        return {"manifests": out, "truncated": truncated}

    async def list_shopify_day_totals(self):
        rows, truncated = await shopify_day_totals_for_case(
            self.db, self.case.store_id, self.case.business_date
        )
        out = []
        for record, payload in rows:
            self.seen_ids.add(record.id)
            out.append(
                {
                    "source_record_id": record.id,
                    "status": record.status,
                    "store_id": payload.get("store_id"),
                    "business_date": payload.get("business_date"),
                    "currency": payload.get("currency", "USD"),
                    "order_count": payload.get("order_count"),
                    "order_total": payload.get("order_total"),
                    "refund_count": payload.get("refund_count"),
                    "refund_total": payload.get("refund_total"),
                    "received_at": record.received_at.isoformat(),
                    "quarantine_reason": record.quarantine_reason,
                }
            )
        return {"day_totals": out, "truncated": truncated}

    async def list_shopify_order_revisions(self):
        """Expose only quarantined financial snapshots for canonical orders linked to this case."""
        linked = (
            await self.db.execute(
                select(CanonicalTransaction, SourceRecord)
                .join(
                    ExceptionTransaction,
                    ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                )
                .join(DBException, DBException.id == ExceptionTransaction.exception_id)
                .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                .where(
                    DBException.case_id == self.case.id,
                    DBException.exception_type == REVISION_EXCEPTION,
                    CanonicalTransaction.store_id == self.case.store_id,
                    CanonicalTransaction.business_date == self.case.business_date,
                    SourceRecord.source_system == "Shopify",
                    CanonicalTransaction.transaction_type == "Order",
                )
                .order_by(CanonicalTransaction.id)
                .limit(MAX_ROWS + 1)
            )
        ).all()
        if not linked:
            return {"revisions": [], "truncated": False}
        revisions, truncated = [], len(linked) > MAX_ROWS
        for transaction, original in linked[:MAX_ROWS]:
            changed_rows = (
                (
                    await self.db.execute(
                        select(SourceRecord)
                        .where(
                            SourceRecord.source_system == "Shopify",
                            SourceRecord.source_record_id == original.source_record_id,
                            SourceRecord.status == "Quarantined",
                            SourceRecord.quarantine_reason == CONFLICT_REASON,
                        )
                        .order_by(SourceRecord.received_at, SourceRecord.id)
                        .limit(MAX_ROWS + 1)
                    )
                )
                .scalars()
                .all()
            )
            truncated = truncated or len(changed_rows) > MAX_ROWS
            self.seen_ids.update({transaction.id, original.id})
            for changed in changed_rows[:MAX_ROWS]:
                self.seen_ids.add(changed.id)
                revisions.append(
                    {
                        "transaction_id": transaction.id,
                        "store_id": transaction.store_id,
                        "business_date": transaction.business_date,
                        "currency": transaction.currency,
                        "original_source_record_id": original.id,
                        "original": financial_revision_snapshot(stored_source_payload(original)),
                        "revision_source_record_id": changed.id,
                        "revision_payload_hash": changed.payload_hash,
                        "revision_received_at": changed.received_at.isoformat(),
                        "revision": financial_revision_snapshot(stored_source_payload(changed)),
                    }
                )
        return {"revisions": revisions, "truncated": truncated}

    async def list_related_shopify_decisions(self):
        rows = (
            await self.db.execute(
                select(CanonicalTransaction, SourceRecord)
                .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                .where(
                    CanonicalTransaction.store_id == self.case.store_id,
                    CanonicalTransaction.business_date == self.case.business_date,
                    CanonicalTransaction.transaction_type.in_(("Order", "Refund")),
                    SourceRecord.source_system == "Shopify",
                )
                .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
                .limit(MAX_ROWS + 1)
            )
        ).all()
        orders = rows[:MAX_ROWS]
        decisions, decisions_truncated = await related_shopify_decisions_for_case(
            self.db, self.case, orders
        )
        for decision in decisions:
            self.seen_ids.update(
                {
                    decision["decision_id"],
                    decision["source_record_id"],
                    decision["transaction_id"],
                }
            )
        return {
            "decisions": decisions,
            "truncated": len(rows) > MAX_ROWS or decisions_truncated,
        }

    async def list_connector_logs(self):
        source_systems = (
            (
                await self.db.execute(
                    select(DBException.source_system).where(
                        DBException.case_id == self.case.id,
                        DBException.exception_type.in_(
                            ("CONNECTOR_TIMEOUT", "SHOPIFY_INCOMPLETE_FEED")
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not any(source == "Shopify" for source in source_systems):
            return {"connector_logs": [], "truncated": False}
        logs, truncated = await connector_logs_for_case(
            self.db, self.case.store_id, self.case.business_date
        )
        out = []
        for event in logs:
            self.seen_ids.add(event.id)
            state = event.after_state or {}
            out.append(
                {
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "status": state.get("status"),
                    "store_id": state.get("store_id"),
                    "window_start": state.get("window_start"),
                    "window_end": state.get("window_end"),
                    "occurred_at": event.created_at.isoformat(),
                    "summary": event.action_description[:500],
                }
            )
        return {"connector_logs": out, "truncated": truncated}

    async def list_bank_settlement_records(self):
        case_id = getattr(self.case, "id", None)
        exception_types = set()
        if case_id:
            exception_types = set(
                (
                    await self.db.execute(
                        select(DBException.exception_type).where(DBException.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
        by_source, truncated_sources = await settlement_records_for_case(
            self.db,
            self.case.store_id,
            self.case.business_date,
            include_next_day="TIMING_DIFFERENCE" in exception_types,
        )
        out = []
        for source in ("Processor", "Bank"):
            for transaction, record in by_source[source]:
                self.seen_ids.update({transaction.id, record.id})
                self.seen_transaction_ids.add(transaction.id)
                out.append(
                    {
                        "transaction_id": transaction.id,
                        "source_record_id": record.id,
                        "source_system": source,
                        "transaction_type": transaction.transaction_type,
                        "business_date": transaction.business_date,
                        "settlement_date": transaction.settlement_date,
                        "amount": _money(transaction.signed_amount),
                        "currency": transaction.currency,
                        "payment_reference": transaction.payment_reference,
                        "settlement_reference": transaction.settlement_reference,
                        "reconciliation_status": transaction.reconciliation_status,
                        "disposition": transaction.disposition,
                        "truncated": source in truncated_sources,
                    }
                )
        return {"records": out, "truncated_sources": sorted(truncated_sources)}

    async def list_configured_rule_definitions(self):
        rules = await configured_rules_for_case(self.db, self.case.id)
        evaluation = await configured_rule_evaluation_for_day(
            self.db, self.case.store_id, self.case.business_date
        )
        out = []
        for rule in rules:
            self.seen_ids.add(rule.id)
            out.append(
                {
                    "rule_id": rule.id,
                    "name": rule.name,
                    "total_name": rule.total_name,
                    "start_date": rule.start_date,
                    "end_date": rule.end_date,
                    "location_traits": rule.location_traits or [],
                    "execution_order": rule.execution_order,
                    "stop_processing": rule.stop_processing,
                    "balance_level": rule.balance_level,
                    "comparison": rule.comparison,
                    "threshold": _money(rule.threshold),
                    "threshold_currency": rule.threshold_currency,
                    "revision": rule.revision,
                    "severity": rule.severity,
                    "enabled": rule.enabled,
                    "status": rule.status,
                    "approved_by": rule.approved_by,
                    "approved_at": rule.approved_at.isoformat() if rule.approved_at else None,
                    "updated_at": rule.updated_at.isoformat() if rule.updated_at else None,
                }
            )
        if evaluation["status"] == "current":
            for result in evaluation["rule_results"]:
                self.seen_ids.add(result["rule_id"])
        return {
            "rules": out,
            "matched_case_rule_count": len(out),
            "evaluation": evaluation,
            "evaluation_scope": (
                "Per-rule outcomes are included only when their snapshot matches the current, "
                "non-stale Store Day audit version; otherwise treat outcomes as unavailable."
            ),
        }

    async def list_configured_transaction_rule_context(self):
        """Compare persisted detection identities with current approved transaction rules."""
        case_id = getattr(self.case, "id", None)
        if not case_id:
            return {
                "status": "unavailable",
                "reason": "Case identity is unavailable.",
                "findings": [],
            }
        findings = (
            await self.db.execute(
                select(
                    DBException.id,
                    DBException.exception_type,
                    DBException.detection_origin,
                    DBException.detection_rule_id,
                    DBException.detection_rule_name,
                )
                .where(DBException.case_id == case_id)
                .order_by(DBException.id)
            )
        ).all()
        # Known ontology findings can still be raised by an approved transaction rule.
        # Keep those cases alongside custom codes so specialists can inspect the
        # current control without treating it as proof of the historical revision.
        findings = [
            row
            for row in findings
            if not ontology.get(row.exception_type)
            or row.exception_type in CONFIGURED_TRANSACTION_RULE_EXCEPTIONS
        ]
        for finding in findings:
            self.seen_ids.add(finding.id)
        try:
            controls = ontology_integration.audit_controls()
        except AuditRulesUnavailable:
            return {
                "status": "current_release_unavailable",
                "reason": "No complete approved transaction-rule release is currently available.",
                "case_scope": {
                    "store_id": self.case.store_id,
                    "business_date": self.case.business_date,
                },
                "findings": [
                    {
                        "exception_source_record_id": row.id,
                        "exception_type": row.exception_type,
                        "detection_origin": row.detection_origin,
                        "detected_rule_id": row.detection_rule_id,
                        "detected_rule_name": row.detection_rule_name,
                        "current_rule_status": "unavailable",
                        "current_rules": [],
                    }
                    for row in findings
                ],
            }

        transaction_rules = tuple(controls.transaction_rules)
        release_id = str(controls.release_id)
        result = []
        for row in findings:
            candidates = [
                rule for rule in transaction_rules if rule.error_code == row.exception_type
            ]
            current_rules = []
            for rule in candidates:
                source_id = f"ontology-transaction-rule:{release_id}:{rule.id}"
                self.seen_ids.add(source_id)
                current_rules.append(
                    {
                        "source_record_id": source_id,
                        "rule_id": rule.id,
                        "name": rule.name,
                        "error_code": rule.error_code,
                        "record_type": rule.record_type,
                        "conditions": list(rule.conditions),
                        "match_mode": rule.match_mode,
                        "evaluation_scope": rule.evaluation_scope,
                        "start_date": rule.start_date,
                        "end_date": rule.end_date,
                        "location_traits": list(rule.location_traits),
                        "execution_order": rule.execution_order,
                        "stop_processing": rule.stop_processing,
                        "owner": rule.owner,
                        "revision": rule.revision,
                        "enabled": rule.enabled,
                        "status": rule.status,
                    }
                )
            exact_current_rule = any(rule.id == row.detection_rule_id for rule in candidates)
            current_rule_status = (
                "matching_rule_id_and_error_code"
                if exact_current_rule
                else "same_error_code_different_rule_id"
                if candidates
                else "no_current_rule_for_error_code"
            )
            result.append(
                {
                    "exception_source_record_id": row.id,
                    "exception_type": row.exception_type,
                    "detection_origin": row.detection_origin,
                    "detected_rule_id": row.detection_rule_id,
                    "detected_rule_name": row.detection_rule_name,
                    "current_rule_status": current_rule_status,
                    "current_rules": current_rules,
                }
            )
        return {
            "status": "current_release_available",
            "release_id": release_id,
            "case_scope": {
                "store_id": self.case.store_id,
                "business_date": self.case.business_date,
            },
            "historical_revision_warning": (
                "The current approved rule does not establish the historical rule revision used "
                "when the exception was detected."
            ),
            "findings": result,
        }

    async def get_source_record(self, source_record_id: str | None = None, source_record_ids=None):
        batch = source_record_ids is not None
        requested = list(
            dict.fromkeys(source_record_ids or ([source_record_id] if source_record_id else []))
        )
        if not requested:
            return {"error": "provide a source_record_id or source_record_ids"}
        if len(requested) > MAX_ROWS:
            return {"error": f"provide at most {MAX_ROWS} source record IDs"}
        if not set(requested).issubset(self.seen_ids):
            return {"error": "source record IDs must come from case-scoped evidence tools first"}
        records = (
            (await self.db.execute(select(SourceRecord).where(SourceRecord.id.in_(requested))))
            .scalars()
            .all()
        )
        by_id = {record.id: record for record in records}
        missing = [record_id for record_id in requested if record_id not in by_id]

        def source_preview(rec):
            text = rec.payload.decode("utf-8", "replace")
            preview = redact_sensitive_preview(redact_customer_id_preview(text[:MAX_PAYLOAD_CHARS]))
            return {
                "source_record_id": rec.id,
                "source_system": rec.source_system,
                "expected_line_count": (
                    expected_line_count_from_source_payload(rec.payload)
                    if rec.source_system.upper() in {"POS", "OMS"}
                    else None
                ),
                "status": rec.status,
                "quarantine_reason": rec.quarantine_reason,
                "received_at": rec.received_at.isoformat() if rec.received_at else None,
                "payload": preview,
                "truncated": len(text) > MAX_PAYLOAD_CHARS,
            }

        previews = [
            source_preview(by_id[record_id]) for record_id in requested if record_id in by_id
        ]
        if not batch:
            return previews[0] if previews else {"error": "not found"}
        return {
            "records": previews,
            "missing_source_record_ids": missing,
            "complete": not missing and not any(record["truncated"] for record in previews),
            "truncated": any(record["truncated"] for record in previews),
        }

    async def list_transaction_details(self, transaction_ids=None):
        requested = set(transaction_ids or self.seen_transaction_ids)
        if not requested or len(requested) > MAX_ROWS:
            return {
                "error": f"provide at most {MAX_ROWS} transaction ids returned by list_transactions"
            }
        if not requested.issubset(self.seen_transaction_ids):
            return {"error": "transaction_ids must come from list_transactions in this case"}

        rows = {}
        for table, label in (
            (TransactionLine, "lines"),
            (TransactionTax, "taxes"),
            (TransactionDiscount, "discounts"),
            (TransactionTender, "tenders"),
        ):
            found = (
                (
                    await self.db.execute(
                        select(table)
                        .join(CanonicalTransaction, table.transaction_id == CanonicalTransaction.id)
                        .where(
                            table.transaction_id.in_(requested),
                            CanonicalTransaction.store_id == self.case.store_id,
                            CanonicalTransaction.business_date == self.case.business_date,
                        )
                        .order_by(table.transaction_id, table.id)
                        .limit(101)
                    )
                )
                .scalars()
                .all()
            )
            rows[label] = []
            for row in found[:100]:
                self.seen_ids.add(row.id)
                item = {
                    column.name: getattr(row, column.name) for column in table.__table__.columns
                }
                for key, value in item.items():
                    if isinstance(value, Decimal):
                        item[key] = _money(value)
                if label == "tenders":
                    reference = item.pop("reference", None)
                    item["reference_present"] = bool(
                        isinstance(reference, str) and reference.strip()
                    )
                    item.pop("authorization", None)
                    item.pop("source_attributes", None)
                if label == "lines":
                    item.pop("source_attributes", None)
                rows[label].append(item)
            rows[f"{label}_truncated"] = len(found) > 100
        self.seen_detail_transaction_ids.update(requested)
        transactions = (
            (
                await self.db.execute(
                    select(CanonicalTransaction)
                    .where(
                        CanonicalTransaction.id.in_(requested),
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                    )
                    .order_by(CanonicalTransaction.id)
                )
            )
            .scalars()
            .all()
        )
        source_ids = [
            transaction.source_record_id
            for transaction in transactions
            if transaction.source_record_id
        ]
        source_records = {}
        if source_ids:
            source_records = {
                record.id: record
                for record in (
                    await self.db.execute(
                        select(SourceRecord).where(SourceRecord.id.in_(source_ids))
                    )
                )
                .scalars()
                .all()
            }
        line_counts = dict(
            (
                await self.db.execute(
                    select(TransactionLine.transaction_id, func.count(TransactionLine.id))
                    .join(
                        CanonicalTransaction,
                        TransactionLine.transaction_id == CanonicalTransaction.id,
                    )
                    .where(
                        TransactionLine.transaction_id.in_(requested),
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                    )
                    .group_by(TransactionLine.transaction_id)
                )
            ).all()
        )
        line_count_checks = []
        for transaction in transactions:
            source = source_records.get(transaction.source_record_id)
            system = source.source_system if source else transaction.source_lineage
            expected_count = (
                expected_line_count_from_source_payload(source.payload)
                if source and system.upper() in {"POS", "OMS"}
                else None
            )
            canonical_count = int(line_counts.get(transaction.id, 0))
            if expected_count is None:
                comparison = "Unverified; source expected line count not supplied"
            elif canonical_count < expected_count:
                comparison = "Fewer canonical item lines than source-declared count"
            elif canonical_count > expected_count:
                comparison = "More canonical item lines than source-declared count"
            else:
                comparison = "Source-declared and canonical line counts match; line content not verified by count"
            line_count_checks.append(
                {
                    "transaction_id": transaction.id,
                    "source_record_id": transaction.source_record_id,
                    "source_system": system,
                    "expected_line_count": expected_count,
                    "canonical_line_count": canonical_count,
                    "comparison": comparison,
                }
            )
        balance_checks = []
        truncated_components = [
            label
            for label in ("lines", "taxes", "discounts", "tenders")
            if rows[f"{label}_truncated"]
        ]
        for transaction in transactions:
            if truncated_components:
                balance_checks.append(
                    {
                        "transaction_id": transaction.id,
                        "status": "Incomplete detail",
                        "header_amount": _money(transaction.signed_amount),
                        "truncated_components": truncated_components,
                    }
                )
                continue
            line_rows = [row for row in rows["lines"] if row["transaction_id"] == transaction.id]
            tax_rows = [row for row in rows["taxes"] if row["transaction_id"] == transaction.id]
            discount_rows = [
                row for row in rows["discounts"] if row["transaction_id"] == transaction.id
            ]
            tender_rows = [
                row for row in rows["tenders"] if row["transaction_id"] == transaction.id
            ]

            def amount(items, field):
                return sum(
                    (Decimal(str(item[field] or "0")) for item in items),
                    Decimal("0"),
                )

            gross = amount(line_rows, "gross_amount")
            discounts = amount(discount_rows, "amount")
            tax = amount(line_rows, "tax_amount") if line_rows else amount(tax_rows, "tax_amount")
            tendered = amount(tender_rows, "amount")
            checked = transaction_detail.check_totals(
                gross,
                discounts,
                tax,
                tendered,
                transaction.signed_amount,
                has_lines=bool(line_rows),
                has_tenders=bool(tender_rows),
            )

            def format_balance_amount(value):
                if value is None:
                    return None
                decimal_amount = value if isinstance(value, Decimal) else Decimal(str(value))
                return f"{decimal_amount.quantize(Decimal('0.01')):.2f}"

            balance_checks.append(
                {
                    "transaction_id": transaction.id,
                    "status": checked["status"],
                    "header_amount": format_balance_amount(transaction.signed_amount),
                    **{
                        key: format_balance_amount(checked.get(key))
                        for key in (
                            "gross",
                            "discounts",
                            "tax",
                            "expected_total",
                            "tendered",
                            "total_variance",
                            "tender_variance",
                        )
                    },
                }
            )
        return {
            "transactions": sorted(requested),
            **rows,
            "balance_checks": balance_checks,
            "line_count_checks": line_count_checks,
        }

    async def lookup_item_catalog(self, item_codes=None):
        """Compare observed case line or linked source codes with the current Product snapshot."""
        if not self.seen_transaction_ids:
            return {"error": "list_transactions and list_transaction_details first"}
        lines = (
            (
                await self.db.execute(
                    select(TransactionLine)
                    .join(
                        CanonicalTransaction,
                        TransactionLine.transaction_id == CanonicalTransaction.id,
                    )
                    .where(
                        TransactionLine.transaction_id.in_(self.seen_transaction_ids),
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                    )
                    .order_by(TransactionLine.transaction_id, TransactionLine.line_no)
                    .limit(MAX_ROWS * 100 + 1)
                )
            )
            .scalars()
            .all()
        )
        if len(lines) > MAX_ROWS * 100:
            return {
                "error": "transaction detail lines exceed the evidence limit; inspect fewer transactions"
            }
        line_ids_by_code: dict[str, list[str]] = {}
        transaction_ids_by_code: dict[str, list[str]] = {}
        for line in lines:
            if line.item_code and line.item_code.strip():
                line_ids_by_code.setdefault(line.item_code, []).append(line.id)
                transaction_ids_by_code.setdefault(line.item_code, []).append(line.transaction_id)
        source_ids_by_code: dict[str, set[str]] = {}
        source_transaction_ids_by_code: dict[str, set[str]] = {}
        scoped_source_ids = {
            source_id
            for source_id, record in self.seen_source_records.items()
            if isinstance(record, dict)
            and str(record.get("source_system") or "").upper() in {"POS", "OMS", "SHOPIFY"}
            and record.get("truncated") is not True
        }
        scoped_source_transactions: dict[str, set[str]] = {}
        if scoped_source_ids:
            source_transaction_rows = (
                await self.db.execute(
                    select(CanonicalTransaction.source_record_id, CanonicalTransaction.id).where(
                        CanonicalTransaction.source_record_id.in_(scoped_source_ids),
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                        CanonicalTransaction.id.in_(self.seen_transaction_ids),
                    )
                )
            ).all()
            for source_id, transaction_id in source_transaction_rows:
                if source_id and transaction_id:
                    scoped_source_transactions.setdefault(source_id, set()).add(transaction_id)
        for source_id in scoped_source_ids:
            record = self.seen_source_records[source_id]
            payload = record.get("payload")
            if not isinstance(payload, str):
                continue
            try:
                parsed = json.loads(payload)
            except (json.JSONDecodeError, TypeError):
                continue
            pending = [parsed]
            codes: set[str] = set()
            while pending:
                current = pending.pop()
                if isinstance(current, list):
                    pending.extend(current[:100])
                elif isinstance(current, dict):
                    for key, nested in current.items():
                        normalized_key = str(key).casefold()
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
                            "product",
                            "products",
                            "details",
                        } and isinstance(nested, (dict, list)):
                            pending.append(nested)
            for code in codes:
                source_ids_by_code.setdefault(code, set()).add(source_id)
                source_transaction_ids_by_code.setdefault(code, set()).update(
                    scoped_source_transactions.get(source_id, set())
                )
        observed = set(line_ids_by_code) | set(source_ids_by_code)
        explicit_codes = set(item_codes or ())
        requested = set(explicit_codes) if explicit_codes else set(observed)
        related_codes_included: set[str] = set()
        if explicit_codes and scoped_source_ids:
            # One lookup should be enough to compare the exact POS code with the normalized
            # transaction code(s) for that same receipt. Expand only through transactions whose
            # details or complete linked source record supplied the requested code; never search
            # for arbitrary or guessed Product codes.
            selected_transactions = {
                transaction_id
                for code in explicit_codes
                for transaction_id in (
                    set(transaction_ids_by_code.get(code, []))
                    | source_transaction_ids_by_code.get(code, set())
                )
            }
            if selected_transactions:
                for code in observed:
                    code_transactions = set(
                        transaction_ids_by_code.get(code, [])
                    ) | source_transaction_ids_by_code.get(code, set())
                    if code_transactions & selected_transactions:
                        requested.add(code)
                related_codes_included = requested - explicit_codes
        if len(requested) > MAX_ROWS:
            return {
                "error": (
                    f"linked transactions include more than {MAX_ROWS} observed Product codes; "
                    "inspect fewer transactions"
                )
            }
        if not requested.issubset(observed):
            return {"error": "item_codes must come from transaction details returned for this case"}
        if not requested:
            return {
                "catalog_status": "not_queried_no_nonblank_item_codes",
                "catalog_source": "Synchronized and manually governed Product references",
                "catalog_revision": None,
                "catalog_snapshot_id": None,
                "effective_date_support": "not_recorded",
                "items": [],
                "note": "No nonblank item codes were present in the inspected transaction lines.",
            }
        is_demo_case = getattr(self.case, "case_type", None) == "Scenario demonstration"
        references = (
            (
                await self.db.execute(
                    select(FoundationReference).where(
                        FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                        FoundationReference.code.in_(requested),
                        True
                        if is_demo_case
                        else or_(
                            FoundationReference.updated_by.is_(None),
                            FoundationReference.updated_by != "demo.seed",
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        reference_by_code = preferred_product_references(references)
        transaction_source_records = {}
        transaction_ids = {
            transaction_id
            for ids in [*transaction_ids_by_code.values(), *source_transaction_ids_by_code.values()]
            for transaction_id in ids
        }
        if transaction_ids:
            transaction_source_records = dict(
                (
                    await self.db.execute(
                        select(
                            CanonicalTransaction.id, CanonicalTransaction.source_record_id
                        ).where(
                            CanonicalTransaction.id.in_(transaction_ids),
                            CanonicalTransaction.store_id == self.case.store_id,
                            CanonicalTransaction.business_date == self.case.business_date,
                        )
                    )
                ).all()
            )
        total_catalog_rows = (
            await self.db.execute(
                select(FoundationReference.id)
                .where(
                    FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                    True
                    if is_demo_case
                    else or_(
                        FoundationReference.updated_by.is_(None),
                        FoundationReference.updated_by != "demo.seed",
                    ),
                )
                .limit(1)
            )
        ).first()
        sync_state = await self.db.get(ShopifyReferenceSyncState, "Shopify")
        applied_snapshot = bool(sync_state and sync_state.applied_generation > 0)
        demo_catalog = None
        if is_demo_case:
            demo_catalog = (
                await self.db.execute(
                    select(AuditEvent)
                    .where(
                        AuditEvent.case_id == self.case.id,
                        AuditEvent.event_type == "DEMO_ITEM_CATALOG_SNAPSHOT",
                        AuditEvent.actor == "demo.seed",
                    )
                    .order_by(AuditEvent.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if demo_catalog is not None:
                applied_snapshot = bool((demo_catalog.after_state or {}).get("applied_generation"))
        catalog_status = (
            "applied_snapshot"
            if applied_snapshot
            else "references_present_snapshot_unverified"
            if total_catalog_rows
            else "empty_or_unavailable"
        )
        catalog_snapshot_id = (
            demo_catalog.id
            if applied_snapshot and demo_catalog
            else f"item-catalog:Shopify:generation:{sync_state.applied_generation}"
            if applied_snapshot and sync_state
            else None
        )
        if catalog_snapshot_id:
            self.seen_ids.add(catalog_snapshot_id)
        items = []
        case_created_at = getattr(self.case, "created_at", None)
        for code in sorted(requested):
            reference = reference_by_code.get(code)
            if reference:
                self.seen_ids.add(reference.id)
            attributes = (reference.attributes or {}) if reference else {}
            valid_on_day, effective_date_support = (
                product_validity(attributes, self.case.business_date)
                if reference
                else (False, "not_recorded")
            )
            if reference is None:
                status = (
                    "not_found_in_applied_snapshot"
                    if applied_snapshot
                    else "not_found_in_unverified_references"
                    if total_catalog_rows
                    else "catalog_empty_or_unavailable"
                )
            elif not reference.active:
                status = "inactive"
            elif effective_date_support == "recorded" and not valid_on_day:
                status = "not_effective_on_business_date"
            elif effective_date_support == "invalid":
                status = "invalid_effective_dates"
            else:
                status = "active"
            reference_timing = {}
            if reference and reference.updated_at and case_created_at:
                reference_updated_at = reference.updated_at
                detection_created_at = case_created_at
                if reference_updated_at.tzinfo is None:
                    reference_updated_at = reference_updated_at.replace(tzinfo=UTC)
                else:
                    reference_updated_at = reference_updated_at.astimezone(UTC)
                if detection_created_at.tzinfo is None:
                    detection_created_at = detection_created_at.replace(tzinfo=UTC)
                else:
                    detection_created_at = detection_created_at.astimezone(UTC)
                reference_timing = {
                    "reference_updated_at": reference_updated_at.isoformat(),
                    "updated_after_case_detection": reference_updated_at > detection_created_at,
                }
            items.append(
                {
                    "item_code": code,
                    "status": status,
                    "transaction_line_ids": line_ids_by_code.get(code, []),
                    "transaction_ids": sorted(
                        set(transaction_ids_by_code.get(code, []))
                        | source_transaction_ids_by_code.get(code, set())
                    ),
                    "source_record_ids": sorted(
                        source_ids_by_code.get(code, set())
                        | {
                            source_record_id
                            for transaction_id in (
                                set(transaction_ids_by_code.get(code, []))
                                | source_transaction_ids_by_code.get(code, set())
                            )
                            if (source_record_id := transaction_source_records.get(transaction_id))
                        }
                    ),
                    "catalog_reference_id": reference.id if reference else None,
                    "catalog_snapshot_id": catalog_snapshot_id,
                    "name": reference.name if reference else None,
                    "source": (reference.attributes or {}).get("source", "manual")
                    if reference
                    else None,
                    "updated_at": reference.updated_at.isoformat()
                    if reference and reference.updated_at
                    else None,
                    "effective_from": attributes.get("effective_from"),
                    "effective_to": attributes.get("effective_to"),
                    "effective_date_support": effective_date_support,
                    "valid_on_business_date": valid_on_day if reference else None,
                    **reference_timing,
                }
            )
        result = {
            "catalog_status": catalog_status,
            "catalog_source": "Synthetic demo catalog"
            if demo_catalog
            else "Synchronized and manually governed Product references",
            "catalog_revision": (demo_catalog.after_state or {}).get("applied_generation")
            if demo_catalog
            else sync_state.applied_generation
            if sync_state
            else None,
            "catalog_snapshot_id": catalog_snapshot_id,
            "effective_date_support": (
                "recorded"
                if items and all(item["effective_date_support"] == "recorded" for item in items)
                else "partial"
                if any(item["effective_date_support"] == "recorded" for item in items)
                else "not_recorded"
            ),
            "catalog_scope": (
                "the catalog snapshot is current; a reference update timestamp can show a later "
                "change but does not establish when the item became effective"
            ),
            "items": items,
        }
        if related_codes_included:
            result["related_codes_included"] = sorted(related_codes_included)
            result["related_codes_note"] = (
                "Included other exact Product codes observed on the same linked transaction(s) "
                "so source and normalized codes can be compared in one catalog check."
            )
        return result

    async def lookup_tax_code_references(self, tax_codes=None):
        """Check scoped tax references and any recorded effective dates against the case date."""
        if not self.seen_transaction_ids:
            return {"error": "list_transactions and list_transaction_details first"}
        observed: set[str] = set()
        for table in (TransactionLine, TransactionTax):
            rows = (
                (
                    await self.db.execute(
                        select(table.tax_code)
                        .join(CanonicalTransaction, table.transaction_id == CanonicalTransaction.id)
                        .where(
                            table.transaction_id.in_(self.seen_transaction_ids),
                            CanonicalTransaction.store_id == self.case.store_id,
                            CanonicalTransaction.business_date == self.case.business_date,
                            table.tax_code.is_not(None),
                        )
                        .distinct()
                        .limit(MAX_ROWS + 1)
                    )
                )
                .scalars()
                .all()
            )
            observed.update(code for code in rows if code and code.strip())
        if len(observed) > MAX_ROWS:
            return {
                "error": f"more than {MAX_ROWS} tax codes are present; inspect fewer transactions"
            }
        requested = set(tax_codes or observed)
        if len(requested) > MAX_ROWS:
            return {"error": f"provide at most {MAX_ROWS} tax codes"}
        if not requested.issubset(observed):
            return {"error": "tax_codes must come from transaction details returned for this case"}
        references = (
            (
                await self.db.execute(
                    select(FoundationReference).where(
                        FoundationReference.category == "TaxCode",
                        FoundationReference.code.in_(requested),
                    )
                )
            )
            .scalars()
            .all()
            if requested
            else []
        )
        reference_by_code = {reference.code: reference for reference in references}
        safe_attributes = (
            "rate",
            "tax_rate",
            "effective_from",
            "effective_to",
            "jurisdiction",
            "tax_type",
            "inclusive",
            "exempt",
        )
        results = []
        business_date = date.fromisoformat(self.case.business_date)
        for code in sorted(requested):
            reference = reference_by_code.get(code)
            if reference:
                self.seen_ids.add(reference.id)
            attributes = reference.attributes or {} if reference else {}
            config = {key: attributes[key] for key in safe_attributes if key in attributes}
            has_rate = "rate" in config or "tax_rate" in config
            effective_bounds = [config.get("effective_from"), config.get("effective_to")]
            recorded_bounds = [value for value in effective_bounds if value not in (None, "")]
            if not recorded_bounds:
                effective_date_status = "not_recorded"
            else:
                try:
                    effective_from = (
                        date.fromisoformat(str(config["effective_from"]))
                        if config.get("effective_from")
                        else None
                    )
                    effective_to = (
                        date.fromisoformat(str(config["effective_to"]))
                        if config.get("effective_to")
                        else None
                    )
                except ValueError:
                    effective_date_status = "invalid"
                else:
                    effective_date_status = (
                        "not_applicable"
                        if (effective_from and business_date < effective_from)
                        or (effective_to and business_date > effective_to)
                        else "applicable"
                    )
            results.append(
                {
                    "tax_code": code,
                    "status": "active"
                    if reference and reference.active
                    else "inactive"
                    if reference
                    else "not_found_in_available_references",
                    "reference_id": reference.id if reference else None,
                    "name": reference.name if reference else None,
                    "source": attributes.get("source", "manual") if reference else None,
                    "configuration": config,
                    "rate_status": "present" if has_rate else "not_recorded",
                    "effective_date_status": effective_date_status,
                }
            )
        return {
            "reference_scope": (
                "current governed TaxCode references; recorded effective dates are compared with "
                "the case business date, but historical configuration completeness is not verified"
            ),
            "business_date": self.case.business_date,
            "tax_codes": results,
        }

    async def lookup_register_cashier_references(self, transaction_ids=None):
        """Check the current Register and Cashier references for scoped observed transactions."""
        if not self.seen_transaction_ids:
            return {"error": "list_transactions first"}
        requested = set(transaction_ids or self.seen_transaction_ids)
        if len(requested) > MAX_ROWS:
            return {"error": f"provide at most {MAX_ROWS} transaction IDs"}
        if not requested.issubset(self.seen_transaction_ids):
            return {"error": "transaction_ids must come from list_transactions for this case"}
        transactions = (
            (
                await self.db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.id.in_(requested),
                        CanonicalTransaction.store_id == self.case.store_id,
                        CanonicalTransaction.business_date == self.case.business_date,
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(transactions) != len(requested):
            return {"error": "one or more case transactions are unavailable in the current scope"}

        outputs = {
            transaction.id: {"transaction_id": transaction.id} for transaction in transactions
        }
        for category, field, result_key in (
            ("Register", "register_id", "register"),
            ("Cashier", "cashier_id", "cashier"),
        ):
            observed = {
                str(getattr(transaction, field)).strip()
                for transaction in transactions
                if getattr(transaction, field, None) is not None
                and str(getattr(transaction, field)).strip()
            }
            reference_query = select(FoundationReference).where(
                FoundationReference.category == category
            )
            if observed:
                reference_query = reference_query.where(FoundationReference.code.in_(observed))
            catalog_rows = (await self.db.execute(reference_query)).scalars().all()
            catalog_configured = await self.db.scalar(
                select(FoundationReference.id)
                .where(
                    FoundationReference.category == category,
                    FoundationReference.active.is_(True),
                )
                .limit(1)
            )
            by_code = {reference.code: reference for reference in catalog_rows}
            for transaction in transactions:
                value = getattr(transaction, field, None)
                code = str(value).strip() if value is not None else ""
                reference = by_code.get(code) if code else None
                effective_state = None
                effective_valid = None
                effective_from = None
                effective_to = None
                if reference is not None:
                    attributes = (
                        reference.attributes if isinstance(reference.attributes, dict) else {}
                    )
                    effective_from = attributes.get("effective_from")
                    effective_to = attributes.get("effective_to")
                    if effective_from or effective_to:
                        effective_valid, effective_state = reference_validity(
                            attributes, transaction.business_date
                        )
                    else:
                        effective_state = "not_recorded"
                status = (
                    "not_recorded"
                    if not code
                    else "not_configured"
                    if not catalog_configured
                    else "active"
                    if reference is not None and reference.active
                    else "inactive"
                    if reference is not None
                    else "not_found"
                )
                outputs[transaction.id][result_key] = {
                    "code": code or None,
                    "status": status,
                    "reference_id": reference.id if reference else None,
                    "updated_at": reference.updated_at.isoformat() if reference else None,
                    "effective_from": effective_from,
                    "effective_to": effective_to,
                    "effective_date_state": effective_state,
                    "effective_on_transaction_date": effective_valid,
                }
        return {
            "reference_scope": "current Register and Cashier references with recorded effective dates when available",
            "note": "An active reference without effective dates does not establish validity on the transaction date.",
            "transactions": [outputs[transaction_id] for transaction_id in sorted(outputs)],
            "truncated": False,
        }

    async def lookup_store_references(self, transaction_ids=None):
        """Check current Store references for case-scoped POS/OMS transactions."""
        if not self.seen_transaction_ids:
            return {"error": "list_transactions first"}
        requested = set(transaction_ids or self.seen_transaction_ids)
        if len(requested) > MAX_ROWS:
            return {"error": f"provide at most {MAX_ROWS} transaction IDs"}
        if not requested.issubset(self.seen_transaction_ids):
            return {"error": "transaction_ids must come from list_transactions for this case"}
        transactions = (
            await self.db.execute(
                select(CanonicalTransaction, SourceRecord)
                .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                .where(
                    CanonicalTransaction.id.in_(requested),
                    CanonicalTransaction.store_id == self.case.store_id,
                    CanonicalTransaction.business_date == self.case.business_date,
                    CanonicalTransaction.source_lineage.in_(("pos-map-v1", "oms-map-v1")),
                )
            )
        ).all()
        if len(transactions) != len(requested):
            return {
                "error": "one or more case POS/OMS transactions are unavailable in the current scope"
            }
        codes_by_transaction = {}
        for transaction, source in transactions:
            source_store_id = None
            if source and source.source_system.upper() in {"POS", "OMS"}:
                payload = stored_source_payload(source)
                code = payload.get("store_id") or payload.get("store_code")
                if isinstance(code, str) and code.strip():
                    source_store_id = code.strip()
                    self.seen_ids.add(source.id)
            codes_by_transaction[transaction.id] = source_store_id
        observed = {
            str(codes_by_transaction[transaction.id] or transaction.store_id).strip()
            for transaction, _source in transactions
        }
        rows = (
            (
                await self.db.execute(
                    select(FoundationReference).where(
                        FoundationReference.category == "Store",
                        FoundationReference.code.in_(observed),
                    )
                )
            )
            .scalars()
            .all()
        )
        catalog_configured = await self.db.scalar(
            select(FoundationReference.id)
            .where(
                FoundationReference.category == "Store",
            )
            .limit(1)
        )
        by_code = {reference.code: reference for reference in rows}
        output = []
        for transaction, source in sorted(transactions, key=lambda row: row[0].id):
            source_store_id = codes_by_transaction[transaction.id]
            lookup_code = source_store_id or transaction.store_id
            reference = by_code.get(lookup_code)
            if reference is not None:
                self.seen_ids.add(reference.id)
            attributes = (
                reference.attributes if reference and isinstance(reference.attributes, dict) else {}
            )
            timezone = attributes.get("iana_timezone")
            timezone_state = "missing"
            local_intake_date = None
            if isinstance(timezone, str) and timezone.strip():
                try:
                    zone = ZoneInfo(timezone.strip())
                except (ZoneInfoNotFoundError, ValueError):
                    timezone_state = "invalid"
                else:
                    timezone_state = "valid"
                    timestamp = transaction.processing_timestamp
                    if timestamp is not None:
                        if timestamp.tzinfo is None:
                            timestamp = timestamp.replace(tzinfo=UTC)
                        local_intake_date = timestamp.astimezone(zone).date().isoformat()
            effective_valid, effective_state = (None, "not_recorded")
            if reference and (attributes.get("effective_from") or attributes.get("effective_to")):
                effective_valid, effective_state = reference_validity(
                    attributes, transaction.business_date
                )
            output.append(
                {
                    "transaction_id": transaction.id,
                    "source_system": source.source_system if source else None,
                    "store_id": transaction.store_id,
                    "source_store_id": source_store_id,
                    "source_record_id": source.id if source else None,
                    "status": (
                        "not_configured"
                        if not catalog_configured
                        else "not_found"
                        if reference is None
                        else "inactive"
                        if not reference.active
                        else "active"
                    ),
                    "reference_id": reference.id if reference else None,
                    "updated_at": reference.updated_at.isoformat()
                    if reference and reference.updated_at
                    else None,
                    "effective_from": attributes.get("effective_from"),
                    "effective_to": attributes.get("effective_to"),
                    "effective_date_state": effective_state,
                    "effective_on_transaction_date": effective_valid,
                    "iana_timezone": timezone.strip()
                    if isinstance(timezone, str) and timezone.strip()
                    else None,
                    "timezone_state": timezone_state,
                    "business_date": transaction.business_date,
                    "processing_timestamp": transaction.processing_timestamp.isoformat()
                    if transaction.processing_timestamp
                    else None,
                    "store_local_intake_date": local_intake_date,
                }
            )
        return {
            "reference_scope": "current Store references with recorded effective dates when available",
            "note": "Current Store setup does not prove historical validity unless the effective dates cover the transaction business date.",
            "business_date": self.case.business_date,
            "transactions": output,
            "truncated": False,
        }

    async def lookup_tender_references(self, tender_types=None):
        """Check only tender types present on this case's scoped transaction details."""
        if not self.seen_detail_transaction_ids:
            return {"error": "list_transactions and list_transaction_details first"}
        rows = (
            await self.db.execute(
                select(TransactionTender, CanonicalTransaction.source_record_id)
                .join(
                    CanonicalTransaction,
                    TransactionTender.transaction_id == CanonicalTransaction.id,
                )
                .where(
                    TransactionTender.transaction_id.in_(self.seen_detail_transaction_ids),
                    CanonicalTransaction.store_id == self.case.store_id,
                    CanonicalTransaction.business_date == self.case.business_date,
                )
                .order_by(TransactionTender.transaction_id, TransactionTender.id)
                .limit(MAX_ROWS * 100 + 1)
            )
        ).all()
        if len(rows) > MAX_ROWS * 100:
            return {
                "error": "tender detail rows exceed the evidence limit; inspect fewer transactions"
            }
        tender_ids_by_type: dict[str, list[str]] = {}
        transaction_ids_by_type: dict[str, list[str]] = {}
        source_ids_by_type: dict[str, list[str]] = {}
        for tender, source_record_id in rows:
            tender_ids_by_type.setdefault(tender.tender_type, []).append(tender.id)
            transaction_ids_by_type.setdefault(tender.tender_type, []).append(tender.transaction_id)
            source_ids_by_type.setdefault(tender.tender_type, []).append(source_record_id)
        observed = set(tender_ids_by_type)
        requested = set(tender_types or observed)
        if len(requested) > MAX_ROWS:
            return {"error": f"provide at most {MAX_ROWS} tender types"}
        if not requested.issubset(observed):
            return {
                "error": "tender_types must come from transaction details returned for this case"
            }
        if not requested:
            return {
                "reference_scope": (
                    "current manually governed Tender references; history and effective dates are "
                    "not recorded here"
                ),
                "catalog_status": "not_queried_no_tender_types",
                "tender_types": [],
                "note": "No tender types were present in the inspected transaction details.",
            }
        references = (
            (
                await self.db.execute(
                    select(FoundationReference).where(
                        FoundationReference.category == "Tender",
                        FoundationReference.code.in_(requested),
                    )
                )
            )
            .scalars()
            .all()
        )
        reference_by_code = {reference.code: reference for reference in references}
        any_references = await self.db.scalar(
            select(FoundationReference.id).where(FoundationReference.category == "Tender").limit(1)
        )
        results = []
        case_created_at = getattr(self.case, "created_at", None)
        for code in sorted(requested):
            reference = reference_by_code.get(code)
            if reference:
                self.seen_ids.add(reference.id)
            attributes = reference.attributes or {} if reference else {}
            configuration = {
                key: attributes[key]
                for key in ("tender_group", "requires_reference", "max_amount")
                if key in attributes
            }
            reference_timing = {}
            if reference and reference.updated_at and case_created_at:
                reference_updated_at = reference.updated_at
                detection_created_at = case_created_at
                if reference_updated_at.tzinfo is None:
                    reference_updated_at = reference_updated_at.replace(tzinfo=UTC)
                else:
                    reference_updated_at = reference_updated_at.astimezone(UTC)
                if detection_created_at.tzinfo is None:
                    detection_created_at = detection_created_at.replace(tzinfo=UTC)
                else:
                    detection_created_at = detection_created_at.astimezone(UTC)
                reference_timing = {
                    "reference_updated_at": reference_updated_at.isoformat(),
                    "updated_after_case_detection": reference_updated_at > detection_created_at,
                }
            results.append(
                {
                    "tender_type": code,
                    "status": "active"
                    if reference and reference.active
                    else "inactive"
                    if reference
                    else "not_found_in_available_references",
                    "transaction_tender_ids": tender_ids_by_type.get(code, []),
                    "transaction_ids": transaction_ids_by_type.get(code, []),
                    "source_record_ids": sorted(set(source_ids_by_type.get(code, []))),
                    "reference_id": reference.id if reference else None,
                    "name": reference.name if reference else None,
                    "configuration": configuration,
                    **reference_timing,
                }
            )
        return {
            "reference_scope": (
                "current manually governed Tender references; an update timestamp can show that "
                "a reference changed after case detection, but does not prove its effective date"
            ),
            "catalog_status": "references_present" if any_references else "empty_or_unavailable",
            "tender_types": results,
        }

    async def lookup_ontology(self, term: str, section: str | None = None):
        """Read-only search of the cached approved release; falls back to the built-in exception types."""
        needle = str(term or "").strip().lower()
        if not needle:
            return {"error": "term is required"}
        context = ontology_integration.context()
        if not context["ontology"]:
            hits = [
                {
                    "type": k,
                    "label": v["label"],
                    "evidence": v["evidence"],
                    "known_causes": v["known_causes"],
                }
                for k, v in ontology.EXCEPTION_TYPES.items()
                if needle in k.lower() or needle in v["label"].lower()
            ]
            return {"source": "built-in-fallback", "release": None, "matches": hits[:MAX_ROWS]}
        sections = [section] if section else list(context["definitions"])
        hits = []
        for name in sections:
            for row in context["definitions"].get(name, []):
                if needle in json.dumps(row, default=str).lower():
                    hits.append({"section": name, "definition": row})
        text = dumps(hits[:MAX_ROWS])
        return {
            "source": context["source"],
            "release": context["ontology"].get("releaseId"),
            "matches": json.loads(text[: MAX_PAYLOAD_CHARS * 4])
            if len(text) <= MAX_PAYLOAD_CHARS * 4
            else hits[:5],
            "truncated": len(hits) > MAX_ROWS or len(text) > MAX_PAYLOAD_CHARS * 4,
        }

    async def get_store_day_totals(self):
        day = (
            await self.db.execute(
                select(StoreDay).where(
                    StoreDay.store_id == self.case.store_id,
                    StoreDay.business_date == self.case.business_date,
                )
            )
        ).scalar_one_or_none()
        if not day:
            return {
                "totals": [],
                "audit_version": None,
                "totals_stale": None,
                "store_day_status": None,
                "audited": None,
            }
        rows = (
            (
                await self.db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                    )
                )
            )
            .scalars()
            .all()
        )
        for r in rows:
            self.seen_ids.add(r.id)
        return {
            "audit_version": day.audit_version,
            "totals_stale": day.totals_stale,
            "store_day_status": day.status,
            "audited": day.id in await audited_day_ids(self.db, [day]),
            "totals": [
                {
                    "total_id": r.id,
                    "name": r.total_name,
                    "dimension": r.dimension_key,
                    "rollup_key": r.rollup_key,
                    "level": r.level,
                    "currency": r.currency,
                    "definition_id": r.definition_id,
                    "definition_revision": r.definition_revision,
                    "calculated": _money(r.calculated_amount),
                    "declared": _money(r.declared_amount),
                    "variance": _money(r.variance_amount),
                    "comparison_status": r.comparison_status,
                }
                for r in rows
            ],
        }

    async def list_audited_totals_exports(self):
        """Return only this Store Day's outbound audited-total delivery metadata."""
        rows = (
            await self.db.execute(
                select(
                    ExportBatch,
                    ExportDestination.name.label("destination"),
                    func.count(ExportItem.id).label("store_day_records"),
                    ExportItem.object_version.label("total_version"),
                )
                .join(ExportItem, ExportItem.batch_id == ExportBatch.id)
                .join(ExportDestination, ExportDestination.id == ExportBatch.destination_id)
                .where(
                    ExportItem.store_id == self.case.store_id,
                    ExportItem.business_date == self.case.business_date,
                    ExportItem.dataset == "audited_totals",
                )
                .group_by(ExportBatch.id, ExportDestination.name, ExportItem.object_version)
                .order_by(ExportBatch.created_at.desc(), ExportBatch.id.desc())
                .limit(10)
            )
        ).all()
        exports = []
        for batch, destination, store_day_records, total_version in rows:
            self.seen_ids.add(batch.id)
            exports.append(
                {
                    "batch_id": batch.id,
                    "destination": destination,
                    "status": batch.status,
                    "created_at": batch.created_at.isoformat() if batch.created_at else None,
                    "sent_at": batch.sent_at.isoformat() if batch.sent_at else None,
                    "acknowledged_at": batch.acked_at.isoformat() if batch.acked_at else None,
                    "receiver_reference": batch.response_ref,
                    "store_day_records": store_day_records,
                    "total_version": total_version,
                    "retry_count": batch.retries,
                }
            )
        return {
            "exports": exports,
            "receipt_scope": "outbound export delivery only; not ledger posting or reconciliation",
        }


def dumps(obj) -> str:
    return json.dumps(obj, default=str)
