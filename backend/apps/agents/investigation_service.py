"""Shared investigation entry point: scoped evidence retrieval, optional agent, deterministic findings."""

import hashlib
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date
from decimal import Decimal

from fastapi import HTTPException
from integrations.ontology import nimbus, ontology
from integrations.ontology.audit_controls import AuditRulesUnavailable
from integrations.ontology.ontology_integration import integration as ontology_integration
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import agent_settings, investigator, llm, prompts
from apps.agents.evidence_sources import (
    configured_rules_for_case,
    connector_logs_for_case,
    control_manifests_for_case,
    related_shopify_decisions_for_case,
    settlement_records_for_case,
    shopify_day_totals_for_case,
)
from apps.cases.models import (
    Case,
    EvidenceConflict,
    EvidenceRequest,
    EvidenceSnapshot,
    ExceptionTransaction,
    Recommendation,
)
from apps.cases.models import (
    Exception as DBException,
)
from apps.cases.payment_matching import linked_payment_observation
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.store_days.models import (
    AuditTotal,
    StoreDay,
)
from apps.store_days.readiness import audited_day_ids
from apps.transactions.models import CanonicalTransaction

logger = logging.getLogger(__name__)
MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE = 100


@dataclass(frozen=True, slots=True)
class CaseSourceRows:
    """Bounded source evidence plus scopes whose matching records were sampled."""

    records: tuple[tuple[CanonicalTransaction, SourceRecord], ...]
    truncated_scopes: frozenset[tuple[str | None, str | None]] = frozenset()
    truncated_any: bool = False
    register_events: tuple[RegisterEvent, ...] = ()
    register_events_truncated: bool = False
    control_manifests: tuple[tuple[SourceRecord, dict], ...] = ()
    control_manifests_truncated: bool = False
    shopify_day_totals: tuple[tuple[SourceRecord, dict], ...] = ()
    shopify_day_totals_truncated: bool = False
    settlement_records: tuple[tuple[CanonicalTransaction, SourceRecord], ...] = ()
    settlement_truncated_sources: frozenset[str] = frozenset()
    configured_rules: tuple = ()
    item_catalog: dict | None = None
    item_catalog_truncated: bool = False
    connector_logs: tuple = ()
    connector_logs_truncated: bool = False
    related_shopify_decisions: tuple[dict, ...] = ()
    related_shopify_decisions_truncated: bool = False
    shopify_revisions: tuple[dict, ...] = ()
    shopify_revisions_truncated: bool = False
    audited_totals_exports: tuple[dict, ...] = ()
    store_references: dict | None = None
    configured_transaction_rules: tuple[dict, ...] = ()
    tax_code_references: dict | None = None

    def __iter__(self):
        return iter(self.records)


@dataclass(frozen=True, slots=True)
class InvestigationException:
    """Immutable exception fields needed after an investigation batch rollback."""

    id: str
    exception_type: str
    exception_amount: Decimal


def tax_rate_evidence(lookup: dict) -> list[dict]:
    """Usable Foundation tax rates, plus a `missing` record naming each code that has none.

    A `missing` record is not evidence: it explains why the requirement is not met, so the
    case can name the reference to load instead of only saying "Tax rates".
    """
    if lookup.get("error"):
        return []
    records = []
    for tax in lookup.get("tax_codes", []):
        code = tax.get("tax_code")
        problem = None
        if tax.get("status") == "not_found_in_available_references":
            problem = f"Tax code {code} is not in Foundation data"
        elif tax.get("status") != "active":
            problem = f"Tax code {code} is inactive in Foundation data"
        elif tax.get("rate_status") != "present":
            problem = f"Tax code {code} has no rate in Foundation data"
        elif tax.get("effective_date_status") == "not_recorded":
            # A current rate without dates does not establish the rate on the business date.
            problem = (
                f"Tax code {code} has no effective dates in Foundation data, so its rate on "
                f"{lookup.get('business_date')} is not established"
            )
        elif tax.get("effective_date_status") != "applicable":
            problem = f"Tax code {code} is not effective on {lookup.get('business_date')}"
        if problem:
            records.append(
                {
                    "missing": True,
                    "reason": problem,
                    "source_record_id": f"tax-code:{code}",
                    "source_system": "Foundation tax codes",
                    "tax_code": code,
                }
            )
            continue
        configuration = tax.get("configuration") or {}
        records.append(
            {
                "source_record_id": tax.get("reference_id"),
                "source_system": "Foundation tax codes",
                "tax_code": code,
                "rate": configuration.get("rate", configuration.get("tax_rate")),
            }
        )
    return records


def evidence_for_requirement(
    requirement: str,
    rows: list[tuple[CanonicalTransaction, SourceRecord]] | CaseSourceRows,
    totals=(),
    exception_type: str | None = None,
    *,
    totals_stale: bool = False,
    totals_audited: bool | None = None,
) -> list[dict]:
    """Return only real, scoped records that satisfy an ontology requirement, using its declared source.

    A requirement with no declared source (or one missing from the table) is never satisfied automatically.
    """
    spec = ontology.EVIDENCE_SOURCES.get(requirement)
    if not spec:
        return []
    if spec.get("totals"):
        if spec.get("require_audited") and not totals_audited:
            return []
        return [
            {
                "source_record_id": t.id,
                "transaction_id": t.id,
                "source_system": "Store-day totals",
                "stale": totals_stale,
                "audited": totals_audited,
            }
            for t in totals
        ]
    if spec.get("audited_totals_exports"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": export["batch_id"],
                "source_system": "Finance export",
                "destination": export["destination"],
                "status": export["status"],
                "total_version": export["total_version"],
                "receiver_reference": export["receiver_reference"],
                "receipt_scope": "Export receipt only; Finance confirms ledger posting.",
            }
            for export in rows.audited_totals_exports
        ]
    if spec.get("ontology"):
        if not (exception_type and ontology.get(exception_type)):
            return []
        ref = f"ontology:{exception_type}:{ontology.ONTOLOGY_VERSION}"
        return [{"source_record_id": ref, "transaction_id": ref, "source_system": "Ontology"}]
    if spec.get("configured_rule"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {"source_record_id": rule.id, "source_system": "Configured audit rule"}
            for rule in rows.configured_rules
        ]
    if spec.get("configured_transaction_rule"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            rule
            for rule in rows.configured_transaction_rules
            if exception_type is None or rule["error_code"] == exception_type
        ]
    if spec.get("connector_log"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": event.id,
                "source_system": "Shopify connector log",
                "truncated": rows.connector_logs_truncated,
            }
            for event in rows.connector_logs
        ]
    if spec.get("item_catalog"):
        if not isinstance(rows, CaseSourceRows) or not rows.item_catalog:
            return []
        catalog = rows.item_catalog
        catalog_truncated = (
            rows.item_catalog_truncated or catalog.get("catalog_status") != "applied_snapshot"
        )
        evidence = []
        for item in catalog.get("items", []):
            metadata = {
                "item_code": item["item_code"],
                "item_status": item["status"],
                "catalog_status": catalog.get("catalog_status"),
                "catalog_revision": catalog.get("catalog_revision"),
                "truncated": catalog_truncated,
            }
            for source_record_id in item.get("source_record_ids", []):
                evidence.append(
                    {
                        **metadata,
                        "source_record_id": source_record_id,
                        "transaction_id": (item.get("transaction_ids") or [None])[0],
                        "source_system": "POS",
                    }
                )
            for source_id, source_name in (
                (item.get("catalog_reference_id"), "Item catalog reference"),
                (item.get("catalog_snapshot_id"), "Item catalog snapshot"),
            ):
                if source_id:
                    evidence.append(
                        {
                            **metadata,
                            "source_record_id": source_id,
                            "source_system": source_name,
                        }
                    )
        return evidence
    if spec.get("tax_code_references"):
        if not isinstance(rows, CaseSourceRows) or not rows.tax_code_references:
            return []
        return tax_rate_evidence(rows.tax_code_references)
    if spec.get("store_reference"):
        if not isinstance(rows, CaseSourceRows) or not rows.store_references:
            return []
        return [
            {
                "source_record_id": item.get("reference_id") or item["transaction_id"],
                "transaction_id": item["transaction_id"],
                "source_system": "Store reference lookup",
                "store_id": item["store_id"],
                "status": item["status"],
                "effective_from": item.get("effective_from"),
                "effective_to": item.get("effective_to"),
                "effective_on_transaction_date": item.get("effective_on_transaction_date"),
                "truncated": rows.store_references.get("truncated", False),
            }
            for item in rows.store_references.get("transactions", [])
        ]
    if spec.get("register_events"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": event.id,
                "transaction_id": event.id,
                "source_system": "POS register events",
                "truncated": rows.register_events_truncated,
            }
            for event in rows.register_events
        ]
    if spec.get("control_manifest"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": record.id,
                "transaction_id": record.id,
                "source_system": record.source_system,
                "truncated": rows.control_manifests_truncated,
            }
            for record, _payload in rows.control_manifests
        ]
    if spec.get("shopify_day_total"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": record.id,
                "transaction_id": record.id,
                "source_system": "Shopify",
                "truncated": rows.shopify_day_totals_truncated,
            }
            for record, _payload in rows.shopify_day_totals
        ]
    if spec.get("shopify_revision"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": row[2].id,
                "transaction_id": row[0].id,
                "source_system": "Shopify",
                "truncated": rows.shopify_revisions_truncated,
            }
            for row in rows.shopify_revisions
        ]
    if spec.get("related_shopify_decision"):
        if not isinstance(rows, CaseSourceRows):
            return []
        return [
            {
                "source_record_id": decision["decision_id"],
                "transaction_id": decision["transaction_id"],
                "source_system": decision.get("evidence_source", "Prior sales audit decision"),
                "case_number": decision["case_number"],
                "case_status": decision["case_status"],
                "decision_type": decision["decision_type"],
                "decision": decision["decision"],
                "authority_check": decision["authority_check"],
                "decided_at": decision["decided_at"],
                "duplicate_decision": decision["duplicate_decision"],
                "conflict_detected": decision["conflict_detected"],
                "actor": decision["actor"],
                "rationale": decision.get("rationale"),
                "source_type": decision["source_system"],
                "payment_reference": decision["payment_reference"],
                "truncated": rows.related_shopify_decisions_truncated,
            }
            for decision in rows.related_shopify_decisions
        ]
    if spec.get("settlement_records"):
        if not isinstance(rows, CaseSourceRows):
            return []
        source = spec["settlement_records"]
        return [
            {
                "source_record_id": record.id,
                "transaction_id": transaction.id,
                "source_system": record.source_system,
                "truncated": source in rows.settlement_truncated_sources,
            }
            for transaction, record in rows.settlement_records
            if record.source_system == source
        ]
    records = rows.records if isinstance(rows, CaseSourceRows) else rows
    selected = []
    for txn, record in records:
        if spec.get("source") and record.source_system != spec["source"]:
            continue
        if spec.get("type") and txn.transaction_type != spec["type"]:
            continue
        if exception_type == "MISSING_REFUND" and requirement in {
            "Processor refund status",
            "Bank posting",
        }:
            linked_returns = [
                source_txn
                for source_txn, source_record in records
                if source_record.source_system == "POS" and source_txn.transaction_type == "Return"
            ]
            if not any(
                linked_payment_observation(source_txn, txn) for source_txn in linked_returns
            ):
                continue
        truncated = isinstance(rows, CaseSourceRows) and (
            rows.truncated_any
            or (record.source_system, spec.get("type")) in rows.truncated_scopes
            or (record.source_system, None) in rows.truncated_scopes
        )
        selected.append(
            {
                "source_record_id": record.id,
                "transaction_id": txn.id,
                "source_system": record.source_system,
                "truncated": truncated,
            }
        )
    return selected


async def _case_is_non_transactional(db: AsyncSession, case: Case) -> bool:
    """A case raised by something missing, such as a day with no orders, that no transaction caused."""
    case_id = getattr(case, "id", None)  # some callers pass a lightweight case scope
    if not case_id:
        return False
    families = set(
        (
            await db.execute(
                select(DBException.exception_family).where(DBException.case_id == case_id)
            )
        )
        .scalars()
        .all()
    )
    return families == {"Non Transactional"}


async def case_source_rows(db: AsyncSession, case: Case, requirements: list[str]) -> CaseSourceRows:
    if await _case_is_non_transactional(db, case):
        # The store day's own records are not evidence for a finding about records that are absent.
        return CaseSourceRows(())
    scopes = _evidence_scopes(requirements)
    if not scopes and not any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("register_events")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("control_manifest")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("shopify_day_total")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("shopify_revision")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("settlement_records")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("configured_rule")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("configured_transaction_rule")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("item_catalog")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("store_reference")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("connector_log")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("related_shopify_decision")
        or (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("audited_totals_exports")
        for requirement in requirements
    ):
        return CaseSourceRows(())

    records_by_transaction: dict[str, tuple[CanonicalTransaction, SourceRecord]] = {}
    truncated_scopes: set[tuple[str | None, str | None]] = set()
    truncated_any = False
    for evidence_scope in sorted(scopes, key=lambda item: (item[0] or "", item[1] or "")):
        rows, truncated = await _source_rows_for_scope(db, case, evidence_scope)
        if truncated:
            if evidence_scope == (None, None):
                truncated_any = True
            else:
                truncated_scopes.add(evidence_scope)
        for transaction, record in rows:
            records_by_transaction[transaction.id] = (transaction, record)

    ordered_records = tuple(
        sorted(
            records_by_transaction.values(),
            key=lambda pair: (
                (
                    pair[0].event_timestamp.replace(tzinfo=UTC)
                    if pair[0].event_timestamp.tzinfo is None
                    else pair[0].event_timestamp.astimezone(UTC)
                ).timestamp(),
                pair[0].id,
            ),
        )
    )
    register_events: tuple[RegisterEvent, ...] = ()
    register_events_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("register_events")
        for requirement in requirements
    ):
        event_rows = (
            (
                await db.execute(
                    select(RegisterEvent)
                    .where(
                        RegisterEvent.store_id == case.store_id,
                        RegisterEvent.business_date == case.business_date,
                    )
                    .order_by(RegisterEvent.event_time, RegisterEvent.id)
                    .limit(MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE + 1)
                )
            )
            .scalars()
            .all()
        )
        register_events = tuple(event_rows[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE])
        register_events_truncated = len(event_rows) > MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE
    control_manifests: tuple[tuple[SourceRecord, dict], ...] = ()
    control_manifests_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("control_manifest")
        for requirement in requirements
    ):
        control_rows, control_manifests_truncated = await control_manifests_for_case(
            db, case.store_id, case.business_date
        )
        control_manifests = tuple(control_rows)
    shopify_day_totals: tuple[tuple[SourceRecord, dict], ...] = ()
    shopify_day_totals_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("shopify_day_total")
        for requirement in requirements
    ):
        total_rows, shopify_day_totals_truncated = await shopify_day_totals_for_case(
            db, case.store_id, case.business_date
        )
        shopify_day_totals = tuple(total_rows)
    shopify_revisions: tuple = ()
    shopify_revisions_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("shopify_revision")
        for requirement in requirements
    ):
        from apps.cases.shopify_revision_review import revision_records_for_case

        revision_rows, shopify_revisions_truncated = await revision_records_for_case(db, case)
        shopify_revisions = tuple(revision_rows)
    settlement_sources = {
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("settlement_records")
        for requirement in requirements
    } - {None}
    settlement_records: tuple[tuple[CanonicalTransaction, SourceRecord], ...] = ()
    settlement_truncated_sources: frozenset[str] = frozenset()
    if settlement_sources:
        case_id = getattr(case, "id", None)
        case_exception_types = set()
        if case_id:
            case_exception_types = set(
                (
                    await db.execute(
                        select(DBException.exception_type).where(DBException.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
        by_source, truncated_sources = await settlement_records_for_case(
            db,
            case.store_id,
            case.business_date,
            include_next_day="TIMING_DIFFERENCE" in case_exception_types,
        )
        settlement_records = tuple(
            pair for source in sorted(settlement_sources) for pair in by_source.get(source, [])
        )
        settlement_truncated_sources = frozenset(
            source for source in truncated_sources if source in settlement_sources
        )
    configured_rules = ()
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("configured_rule")
        for requirement in requirements
    ):
        configured_rules = tuple(await configured_rules_for_case(db, case.id))
    configured_transaction_rules = ()
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("configured_transaction_rule")
        for requirement in requirements
    ):
        case_exception_types = set(
            (
                await db.execute(
                    select(DBException.exception_type).where(DBException.case_id == case.id)
                )
            )
            .scalars()
            .all()
        )
        try:
            controls = ontology_integration.audit_controls()
        except AuditRulesUnavailable:
            controls = None
        if controls is not None:
            configured_transaction_rules = tuple(
                {
                    "source_record_id": (
                        f"ontology-transaction-rule:{controls.release_id}:{rule.id}"
                    ),
                    "source_system": "Current approved transaction rule",
                    "rule_id": rule.id,
                    "name": rule.name,
                    "error_code": rule.error_code,
                    "record_type": rule.record_type,
                    "conditions": list(rule.conditions),
                    "match_mode": rule.match_mode,
                    "evaluation_scope": rule.evaluation_scope,
                    "start_date": rule.start_date,
                    "end_date": rule.end_date,
                    "revision": rule.revision,
                    "historical_application": (
                        "Current definition; historical application is unverified."
                    ),
                }
                for rule in controls.transaction_rules
                if rule.error_code in case_exception_types
            )
    connector_logs = ()
    connector_logs_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("connector_log")
        for requirement in requirements
    ):
        exception_sources = (
            (
                await db.execute(
                    select(DBException.source_system).where(
                        DBException.case_id == case.id,
                        DBException.exception_type.in_(
                            ("CONNECTOR_TIMEOUT", "SHOPIFY_INCOMPLETE_FEED")
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        if any(source_system == "Shopify" for source_system in exception_sources):
            logs, connector_logs_truncated = await connector_logs_for_case(
                db, case.store_id, case.business_date
            )
            connector_logs = tuple(logs)
    related_shopify_decisions = ()
    related_shopify_decisions_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("related_shopify_decision")
        for requirement in requirements
    ):
        decisions, related_shopify_decisions_truncated = await related_shopify_decisions_for_case(
            db, case, ordered_records
        )
        related_shopify_decisions = tuple(decisions)
    audited_totals_exports: tuple[dict, ...] = ()
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("audited_totals_exports")
        for requirement in requirements
    ):
        from apps.agents.agent_tools import EvidenceTools

        result = await EvidenceTools(db, case).list_audited_totals_exports()
        audited_totals_exports = tuple(result.get("exports", []))
    item_catalog = None
    item_catalog_truncated = False
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("item_catalog")
        for requirement in requirements
    ):
        from apps.agents.agent_tools import EvidenceTools

        tools = EvidenceTools(db, case)
        listed = await tools.call("list_transactions", {})
        transaction_ids = [row["transaction_id"] for row in listed.get("transactions", [])]
        if transaction_ids:
            details = await tools.call(
                "list_transaction_details", {"transaction_ids": transaction_ids}
            )
            item_catalog = await tools.call("lookup_item_catalog", {})
            item_catalog_truncated = bool(
                listed.get("truncated")
                or details.get("lines_truncated")
                or item_catalog.get("error")
            )
    store_references = None
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("store_reference")
        for requirement in requirements
    ):
        from apps.agents.agent_tools import EvidenceTools

        tools = EvidenceTools(db, case)
        listed = await tools.call("list_transactions", {})
        if listed.get("transactions"):
            store_references = await tools.call("lookup_store_references", {})
    tax_code_references = None
    if any(
        (ontology.EVIDENCE_SOURCES.get(requirement) or {}).get("tax_code_references")
        for requirement in requirements
    ):
        from apps.agents.agent_tools import EvidenceTools

        tools = EvidenceTools(db, case)
        listed = await tools.call("list_transactions", {})
        transaction_ids = [row["transaction_id"] for row in listed.get("transactions", [])]
        if transaction_ids:
            await tools.call("list_transaction_details", {"transaction_ids": transaction_ids})
            tax_code_references = await tools.call("lookup_tax_code_references", {})
    return CaseSourceRows(
        ordered_records,
        frozenset(truncated_scopes),
        truncated_any,
        register_events,
        register_events_truncated,
        control_manifests,
        control_manifests_truncated,
        shopify_day_totals,
        shopify_day_totals_truncated,
        settlement_records,
        settlement_truncated_sources,
        configured_rules,
        item_catalog,
        item_catalog_truncated,
        connector_logs,
        connector_logs_truncated,
        related_shopify_decisions,
        related_shopify_decisions_truncated,
        shopify_revisions,
        shopify_revisions_truncated,
        audited_totals_exports,
        store_references,
        configured_transaction_rules,
        tax_code_references,
    )


def _evidence_scopes(requirements: list[str]) -> set[tuple[str | None, str | None]]:
    scopes: set[tuple[str | None, str | None]] = set()
    for requirement in requirements:
        spec = ontology.EVIDENCE_SOURCES.get(requirement)
        if (
            not spec
            or spec.get("totals")
            or spec.get("ontology")
            or spec.get("configured_rule")
            or spec.get("configured_transaction_rule")
        ):
            continue
        if spec.get("register_events") or spec.get("control_manifest"):
            continue
        if (
            spec.get("shopify_day_total")
            or spec.get("shopify_revision")
            or spec.get("settlement_records")
            or spec.get("audited_totals_exports")
        ):
            continue
        if spec.get("item_catalog"):
            continue
        if spec.get("store_reference") or spec.get("tax_code_references"):
            continue
        if spec.get("connector_log"):
            continue
        if spec.get("any"):
            scopes.add((None, None))
        elif spec.get("source") or spec.get("type"):
            scopes.add((spec.get("source"), spec.get("type")))
    return scopes


async def _source_rows_for_scope(
    db: AsyncSession,
    case: Case,
    evidence_scope: tuple[str | None, str | None],
) -> tuple[list[tuple[CanonicalTransaction, SourceRecord]], bool]:
    source, transaction_type = evidence_scope
    query = (
        select(CanonicalTransaction, SourceRecord)
        .join(
            SourceRecord,
            CanonicalTransaction.source_record_id == SourceRecord.id,
        )
        .where(
            CanonicalTransaction.business_date == case.business_date,
            CanonicalTransaction.store_id == case.store_id,
        )
    )
    if source is not None:
        query = query.where(SourceRecord.source_system == source)
    if transaction_type is not None:
        query = query.where(CanonicalTransaction.transaction_type == transaction_type)
    rows = (
        await db.execute(
            query.order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id).limit(
                MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE + 1
            )
        )
    ).all()
    return rows[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE], len(rows) > MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE


async def case_store_day_totals(
    db: AsyncSession, case: Case
) -> tuple[list[AuditTotal], bool, bool]:
    day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == case.store_id, StoreDay.business_date == case.business_date
            )
        )
    ).scalar_one_or_none()
    if not day:
        return [], False, False
    totals = list(
        (
            await db.execute(
                select(AuditTotal).where(
                    AuditTotal.store_day_id == day.id, AuditTotal.audit_version == day.audit_version
                )
            )
        )
        .scalars()
        .all()
    )
    audited = day.id in await audited_day_ids(db, [day])
    return totals, day.totals_stale, audited


async def provided_evidence(db: AsyncSession, case: Case) -> dict[str, list[dict]]:
    """Evidence a person has supplied for this case, keyed by requirement. It stands in only where no ingested
    record satisfies the requirement, and is labelled with who provided it."""
    rows = (
        (
            await db.execute(
                select(EvidenceRequest).where(
                    EvidenceRequest.case_id == case.id, EvidenceRequest.status == "Fulfilled"
                )
            )
        )
        .scalars()
        .all()
    )
    out: dict[str, list[dict]] = {}
    for r in rows:
        ref = f"provided:{r.id}"
        out.setdefault(r.requirement.strip().lower(), []).append(
            {
                "source_record_id": ref,
                "transaction_id": ref,
                "source_system": f"Provided by {r.fulfilled_by or 'a reviewer'}",
                "human_observation": r.response or "",
                "human_reference": r.reference,
                "asserted_cause": r.asserted_cause,
                "asserted_verdict": r.asserted_verdict,
            }
        )
    return out


class InvestigationEvidenceCache:
    """Reuse immutable store-day evidence within one batch or bulk operation."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._source_rows: dict[tuple[str, str, tuple[str, ...]], CaseSourceRows] = {}
        self._store_day_totals: dict[tuple[str, str], tuple[list[AuditTotal], bool, bool]] = {}

    def clear(self) -> None:
        """Discard ORM instances after a transaction rollback expires them."""
        self._source_rows.clear()
        self._store_day_totals.clear()

    @staticmethod
    def _key(case: Case) -> tuple[str, str]:
        return case.store_id, case.business_date

    async def source_rows(self, case: Case, requirements: list[str]) -> CaseSourceRows:
        key = (*self._key(case), tuple(sorted(set(requirements))))
        if key not in self._source_rows:
            self._source_rows[key] = await case_source_rows(self.db, case, requirements)
        return self._source_rows[key]

    async def store_day_totals(self, case: Case) -> tuple[list[AuditTotal], bool, bool]:
        key = self._key(case)
        if key not in self._store_day_totals:
            self._store_day_totals[key] = await case_store_day_totals(self.db, case)
        return self._store_day_totals[key]


async def _investigation_narrative(
    db: AsyncSession,
    case: Case,
    exceptions: list[DBException],
    use_agent: bool,
    ontology_context: dict,
    exception_definition: dict | None,
    run_source: str = "manual",
    agent_run_id: str | None = None,
    agent_run_recorded: dict | None = None,
    provider_pause_reason: str | None = None,
) -> str | None:
    if exception_definition is None:
        return None

    config = await agent_settings.load(db)
    agent_run_id = agent_run_id or str(uuid.uuid4())
    narrative = None
    evidence_findings = []
    evidence_fallback_ran = False
    if use_agent and config["investigator_enabled"]:
        from apps.agents.specialists import (
            investigate_for_case,
            render_deferred_review_context,
            render_reports,
        )

        specialist_plan = await investigate_for_case(
            db,
            case,
            exceptions,
            model=config.get("specialist_model", config["model"]),
            enabled_tools=config["tools"],
            ontology_context=ontology_context,
        )
        specialist_budgeted_cost = min(
            agent_settings.current("investigator_max_cost_usd"),
            max(0.0, float(specialist_plan.get("budgeted_cost_usd", 0.0))),
        )
        general_agent_budget = (
            agent_settings.current("investigator_max_cost_usd") - specialist_budgeted_cost
        )
        nimbus.audit(
            db,
            "SPECIALIST_ROUTING_PLAN",
            case.id,
            "Case",
            case.id,
            "Domain specialists selected for this case investigation",
            actor="specialist-orchestrator",
            after={
                "agent_run_id": agent_run_id,
                "run_source": run_source,
                "selected": [
                    {
                        "specialist": report["specialist"],
                        "exception_types": report["exception_types"],
                        "status": report["status"],
                    }
                    for report in specialist_plan["reports"]
                ],
                "deferred_exception_types": specialist_plan["deferred_exception_types"],
                "deferred_specialist_reviews": specialist_plan.get(
                    "deferred_specialist_reviews", []
                ),
                "provider_pause_reason": specialist_plan.get("provider_pause_reason"),
                "provider_deferred_exception_types": specialist_plan.get(
                    "provider_deferred_exception_types", []
                ),
                "budgeted_cost_usd": specialist_budgeted_cost,
            },
        )
        specialist_context = render_reports(specialist_plan)
        deferred_review_context = render_deferred_review_context(specialist_plan)
        # Each specialist has already had its citations checked against its own tool results.
        # The lead investigator may cite that verified evidence while synthesizing the reports.
        trusted_specialist_evidence_ids = {
            citation_id
            for report in specialist_plan["reports"]
            for hypothesis in (report.get("result") or {}).get("hypotheses", [])
            for citation_id in hypothesis.get("cited_ids", [])
        }
        for report in specialist_plan["reports"]:
            specialist_trace = report.get("trace") or {}
            if report["result"] is not None:
                for hypothesis in report["result"].get("hypotheses", []):
                    evidence_findings.append(
                        {
                            **hypothesis,
                            "producer": f"specialist:{report['specialist']}",
                            "model": specialist_trace.get(
                                "model", config.get("specialist_model", config["model"])
                            ),
                        }
                    )
            nimbus.audit(
                db,
                "SPECIALIST_AGENT_RUN",
                case.id,
                "Case",
                case.id,
                f"{report['label']} review: {report['status']}",
                actor=f"specialist:{report['specialist']}",
                after={
                    "agent_run_id": agent_run_id,
                    "run_source": run_source,
                    "specialist": report["specialist"],
                    "exception_types": report["exception_types"],
                    "status": report["status"],
                    "trace": specialist_trace,
                    "result": report["result"],
                    "prompt_versions": prompts.active_versions(),
                },
            )
        provider_paused = specialist_plan.get("provider_pause_reason") == "provider_rate_limit"
        if provider_paused and agent_run_recorded is not None:
            # The specialist reviews are persisted with this ID even though the lead call is skipped.
            agent_run_recorded["recorded"] = True
            agent_run_recorded["provider_pause_reason"] = "provider_rate_limit"
        run = None
        if not provider_paused:
            run = await investigator.run(
                db,
                case,
                exceptions,
                exception_definition["label"],
                exception_definition["known_causes"],
                model=config["model"],
                enabled_tools=config["tools"],
                ontology_context=ontology_context,
                max_cost_usd=general_agent_budget,
                specialist_instructions=(
                    prompts.render("lead_synthesis")
                    + "\n"
                    + specialist_context
                    + (f"\n{deferred_review_context}" if deferred_review_context else "")
                ),
                trusted_evidence_ids=trusted_specialist_evidence_ids,
            )
        specialist_calls = [
            call
            for report in specialist_plan["reports"]
            for call in (report.get("trace") or {}).get("tool_calls", [])
            if isinstance(call, dict)
        ]
        general_calls = []
        if (
            run
            and (run.get("trace") or {}).get("failure_code") == "provider_rate_limit"
            and agent_run_recorded is not None
        ):
            agent_run_recorded["provider_pause_reason"] = "provider_rate_limit"
        if run:
            provider_attempts = run["trace"].get("provider_attempts") or []
            if provider_attempts:
                general_calls = [
                    call
                    for attempt in provider_attempts
                    for call in ((attempt.get("trace") or {}).get("tool_calls") or [])
                    if isinstance(call, dict)
                ]
            else:
                general_calls = [
                    call
                    for call in (run["trace"].get("tool_calls") or [])
                    if isinstance(call, dict)
                ]
        specialist_has_result = any(report.get("result") for report in specialist_plan["reports"])
        agent_has_result = bool(run and run.get("result"))
        has_structured_result = specialist_has_result or agent_has_result
        no_model_tool_calls = not specialist_calls and not general_calls
        fallback_reason = (
            "no_tool_calls"
            if no_model_tool_calls
            else "no_structured_result"
            if not has_structured_result
            else None
        )
        if run:
            nimbus.audit(
                db,
                "AGENT_RUN",
                case.id,
                "Case",
                case.id,
                "Investigation agent run" + (" failed" if not run["result"] else ""),
                actor="investigation-agent",
                after={
                    **run["trace"],
                    "result": run["result"],
                    "agent_run_id": agent_run_id,
                    "run_source": run_source,
                    "prompt_versions": prompts.active_versions(),
                    "ontology_context": {
                        key: ontology_context[key] for key in ("source", "ontology")
                    },
                },
                event_id=agent_run_id,
            )
            if agent_run_recorded is not None:
                agent_run_recorded["recorded"] = True
            if run["result"]:
                for hypothesis in run["result"].get("hypotheses", []):
                    evidence_findings.append(
                        {
                            **hypothesis,
                            "producer": "investigation-agent",
                            "model": run["trace"].get("model", config["model"]),
                        }
                    )
                narrative = investigator.render(run["result"])
                if specialist_context:
                    narrative += "\n\n" + specialist_context
            elif specialist_has_result and specialist_context:
                # Preserve grounded specialist results when the lead model cannot synthesize them.
                narrative = specialist_context
        elif specialist_context:
            narrative = specialist_context

        if fallback_reason:
            evidence_fallback_ran = True
            fallback_trace = await run_evidence_fallback(
                db,
                case,
                exceptions,
                enabled_tools=config["tools"],
            )
            fallback_findings = _missing_product_source_findings(
                fallback_trace,
                {str(exception.exception_type).upper() for exception in exceptions},
            )
            fallback_findings.extend(
                _product_catalog_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _product_source_code_mismatch_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _tender_reference_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _missing_tender_source_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _partial_capture_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _register_cashier_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _store_reference_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            fallback_findings.extend(
                _future_date_fallback_findings(
                    fallback_trace,
                    {str(exception.exception_type).upper() for exception in exceptions},
                )
            )
            evidence_findings.extend(fallback_findings)
            no_calls = fallback_reason == "no_tool_calls"
            suppressed_code_confirmed = any(
                finding.get("cause") == "POS status or source mapping suppressed the Product code"
                for finding in fallback_findings
            )
            product_absent_from_snapshot = any(
                finding.get("cause") == "Product code absent from applied Product snapshot"
                for finding in fallback_findings
            )
            product_sale_date_unverified = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause")
                    == "Product exists now; sale-date availability is unverified"
                ),
                None,
            )
            product_source_code_mismatch = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause")
                    == "POS source code differs from normalized Product code"
                ),
                None,
            )
            tender_reference_finding = next(
                (
                    finding
                    for finding in fallback_findings
                    if str(finding.get("cause", "")).startswith("Tender reference ")
                ),
                None,
            )
            missing_tender_source_finding = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause") == "Selling system omitted tender rows from the sale"
                ),
                None,
            )
            partial_capture_finding = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause") == "Processor reported a partial capture"
                ),
                None,
            )
            store_reference_finding = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause")
                    in {
                        "The POS store code is not present in the maintained Store references",
                        "The OMS store code is not present in the maintained Store references",
                        "The Store reference is inactive",
                        "The Store reference is outside recorded effective dates",
                    }
                    and finding.get("verdict") == "supported"
                ),
                None,
            )
            store_code_unavailable = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause")
                    == "The POS Store code is unavailable in the original source record"
                ),
                None,
            )
            future_date_finding = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause")
                    == "The source assigned a business date later than the Store-local date when the transaction was received"
                ),
                None,
            )
            future_date_unverified = next(
                (
                    finding
                    for finding in fallback_findings
                    if finding.get("cause") == "Store-local future-date check is unverified"
                ),
                None,
            )
            if product_source_code_mismatch:
                fallback_conclusion = (
                    str(product_source_code_mismatch["reasoning"])
                    + " The case remains open for evidence and an authorized decision."
                )
            elif suppressed_code_confirmed:
                fallback_conclusion = (
                    "The linked POS record confirms its item status caused the Product code to be "
                    "omitted. Product existence and effective status at sale time remain unverified; "
                    "the case's required human decision remains authoritative."
                )
            elif product_absent_from_snapshot:
                fallback_conclusion = (
                    "The applied Product snapshot has no matching Product code. Effective-date "
                    "history is not recorded, so Product status on the sale date remains unverified; "
                    "the case's required human decision remains authoritative."
                )
            elif product_sale_date_unverified:
                fallback_conclusion = (
                    str(product_sale_date_unverified["reasoning"])
                    + " The case's required human decision remains authoritative."
                )
            elif tender_reference_finding:
                fallback_conclusion = (
                    str(tender_reference_finding["reasoning"])
                    + " The case's required human decision remains authoritative."
                )
            elif missing_tender_source_finding:
                fallback_conclusion = (
                    "The linked POS sale payload contains no tender rows. It does not establish "
                    "whether tender detail was omitted or delivered separately; the cause remains "
                    "unverified until source payment detail is synchronized. The case remains open "
                    "for review."
                )
            elif partial_capture_finding:
                fallback_conclusion = (
                    str(partial_capture_finding["reasoning"])
                    + " Keep the sale unchanged and route the payment discrepancy to the payment settlement owner. "
                    "Re-audit and re-total only after an approved source correction is synchronized."
                )
            elif store_reference_finding:
                fallback_conclusion = (
                    str(store_reference_finding["reasoning"])
                    + " Confirm the setup or source mapping with its owner, then re-audit and "
                    "re-total the Store Day. The case's required human decision remains authoritative."
                )
            elif store_code_unavailable:
                fallback_conclusion = (
                    str(store_code_unavailable["reasoning"])
                    + " The case's required human decision remains authoritative."
                )
            elif future_date_finding or future_date_unverified:
                selected = future_date_finding or future_date_unverified
                fallback_conclusion = (
                    str(selected["reasoning"])
                    + " The source-assigned date and Store setup were not changed; a fresh audit is required after any approved correction and sync."
                )
            else:
                fallback_conclusion = (
                    "The evidence-validation fallback made no cause finding. The case's existing "
                    "deterministic recommendation and required human decision remain authoritative."
                )
            nimbus.audit(
                db,
                "AGENT_EVIDENCE_FALLBACK",
                case.id,
                "Case",
                case.id,
                (
                    "Read-only evidence validation fallback ran because no agent tool steps were returned"
                    if no_calls
                    else "Read-only evidence validation fallback ran because the agent returned no structured finding"
                ),
                actor="evidence-validation-fallback",
                after={
                    "agent_run_id": agent_run_id,
                    "exception_types": sorted(
                        {exception.exception_type for exception in exceptions}
                    ),
                    "status": "Completed"
                    if fallback_trace
                    else "No configured evidence tools available",
                    "summary": (
                        (
                            "No model agent returned tool steps for this case. "
                            if no_calls
                            else "The model agent returned tool calls but no structured finding. "
                        )
                        + "The evidence-validation fallback ran the listed read-only, case-scoped lookups. "
                        + fallback_conclusion
                    ),
                    "trace": {"tool_calls": fallback_trace},
                    "result": {"hypotheses": fallback_findings},
                },
            )

    if narrative:
        if agent_run_recorded is not None:
            agent_run_recorded["evidence_findings"] = evidence_findings
        return narrative
    if evidence_fallback_ran:
        if agent_run_recorded is not None:
            agent_run_recorded["evidence_findings"] = evidence_findings
        return None
    if provider_pause_reason == "provider_rate_limit":
        if agent_run_recorded is not None:
            agent_run_recorded["provider_pause_reason"] = provider_pause_reason
            agent_run_recorded["evidence_findings"] = evidence_findings
        return None
    narrative = await llm.narrate(
        exception_definition["label"],
        str(case.total_exception_amount),
        exception_definition["evidence"],
        exception_definition["known_causes"],
    )
    if narrative:
        narrative = f"[LLM-drafted; figures and authority are deterministic] {narrative}"
    if agent_run_recorded is not None:
        agent_run_recorded["evidence_findings"] = evidence_findings
    return narrative


def _safe_fallback_observation(tool_name: str, result: dict) -> dict | None:
    """Keep the catalog facts a reviewer needs without persisting whole tool payloads."""
    if tool_name == "list_transactions" and isinstance(result.get("transactions"), list):
        return {
            "transactions": [
                {
                    key: row.get(key)
                    for key in (
                        "transaction_id",
                        "source_record_id",
                        "source_system",
                        "register_id",
                        "amount",
                        "currency",
                    )
                    if key in row and row.get(key) is not None
                }
                | (
                    {
                        "payment_reference_fingerprint": hashlib.sha256(
                            str(row["payment_reference"]).encode("utf-8")
                        ).hexdigest()
                    }
                    if row.get("payment_reference")
                    else {}
                )
                for row in result["transactions"][:50]
                if isinstance(row, dict)
            ],
            "truncated": result.get("truncated") is True,
        }
    if tool_name == "list_transaction_details" and isinstance(result.get("transactions"), list):
        transactions = [
            value[:240] for value in result["transactions"][:50] if isinstance(value, str)
        ]
        components = ("lines", "taxes", "discounts", "tenders")
        component_counts = []
        for transaction_id in transactions:
            counts = {"transaction_id": transaction_id}
            for component in components:
                rows = result.get(component)
                counts[component] = (
                    sum(
                        1
                        for row in rows[:100]
                        if isinstance(row, dict) and row.get("transaction_id") == transaction_id
                    )
                    if isinstance(rows, list)
                    else 0
                )
            counts["truncated_components"] = [
                component
                for component in components
                if result.get(f"{component}_truncated") is True
            ]
            component_counts.append(counts)

        def safe_rows(key: str, allowed: tuple[str, ...]) -> list[dict]:
            rows = result.get(key)
            if not isinstance(rows, list):
                return []
            return [
                {
                    field: row[field][:240] if isinstance(row.get(field), str) else row[field]
                    for field in allowed
                    if field in row and isinstance(row.get(field), (str, bool, int, float))
                }
                for row in rows[:50]
                if isinstance(row, dict)
            ]

        return {
            "transaction_ids": transactions,
            "component_counts": component_counts,
            "balance_checks": safe_rows(
                "balance_checks",
                (
                    "transaction_id",
                    "status",
                    "header_amount",
                    "gross",
                    "discounts",
                    "tax",
                    "expected_total",
                    "tendered",
                    "total_variance",
                    "tender_variance",
                    "truncated_components",
                ),
            ),
            "line_count_checks": safe_rows(
                "line_count_checks",
                (
                    "transaction_id",
                    "source_record_id",
                    "source_system",
                    "expected_line_count",
                    "canonical_line_count",
                    "comparison",
                ),
            ),
            "truncated": result.get("truncated") is True,
        }
    if tool_name == "lookup_item_catalog" and isinstance(result.get("items"), list):
        return {
            "catalog_status": result.get("catalog_status"),
            "catalog_source": result.get("catalog_source"),
            "catalog_revision": result.get("catalog_revision"),
            "effective_date_support": result.get("effective_date_support"),
            "items": [
                {
                    key: item.get(key)
                    for key in (
                        "item_code",
                        "status",
                        "name",
                        "updated_at",
                        "updated_after_case_detection",
                        "effective_from",
                        "effective_to",
                        "effective_date_support",
                        "valid_on_business_date",
                        "status",
                        "catalog_reference_id",
                        "catalog_snapshot_id",
                        "source_record_ids",
                        "transaction_line_ids",
                    )
                    if key in item
                }
                for item in result["items"]
                if isinstance(item, dict)
            ],
        }
    if tool_name == "lookup_tender_references" and isinstance(result.get("tender_types"), list):
        tender_types = []
        for tender in result["tender_types"][:50]:
            if not isinstance(tender, dict):
                continue
            safe = {}
            for key in ("tender_type", "status", "reference_id", "name", "reference_updated_at"):
                value = tender.get(key)
                if isinstance(value, str):
                    safe[key] = value[:240]
            updated_after = tender.get("updated_after_case_detection")
            if isinstance(updated_after, bool):
                safe["updated_after_case_detection"] = updated_after
            for key in ("transaction_tender_ids", "transaction_ids", "source_record_ids"):
                value = tender.get(key)
                if isinstance(value, list):
                    safe[key] = [entry[:240] for entry in value[:50] if isinstance(entry, str)]
            configuration = tender.get("configuration")
            if isinstance(configuration, dict):
                safe["configuration"] = {
                    key: value
                    for key in ("tender_group", "requires_reference", "max_amount")
                    if isinstance((value := configuration.get(key)), (str, bool, int, float))
                }
            tender_types.append(safe)
        return {
            "reference_scope": str(result.get("reference_scope") or "")[:240],
            "catalog_status": str(result.get("catalog_status") or "")[:80],
            "tender_types": tender_types,
        }
    if tool_name == "lookup_tax_code_references" and isinstance(result.get("tax_codes"), list):
        safe_configuration_keys = {
            "rate",
            "tax_rate",
            "effective_from",
            "effective_to",
            "jurisdiction",
            "tax_type",
            "inclusive",
            "exempt",
        }
        tax_codes = []
        for tax in result["tax_codes"][:50]:
            if not isinstance(tax, dict):
                continue
            safe = {
                key: tax[key][:240] if isinstance(tax.get(key), str) else tax.get(key)
                for key in (
                    "tax_code",
                    "status",
                    "reference_id",
                    "name",
                    "source",
                    "rate_status",
                    "effective_date_status",
                )
                if key in tax and isinstance(tax.get(key), (str, bool, int, float))
            }
            configuration = tax.get("configuration")
            if isinstance(configuration, dict):
                safe["configuration"] = {
                    key: value[:240] if isinstance(value, str) else value
                    for key, value in configuration.items()
                    if key in safe_configuration_keys and isinstance(value, (str, bool, int, float))
                }
            tax_codes.append(safe)
        return {
            "reference_scope": str(result.get("reference_scope") or "")[:240],
            "business_date": str(result.get("business_date") or "")[:40],
            "note": (
                "No tax codes were present in the inspected transaction details."
                if not tax_codes
                else None
            ),
            "tax_codes": tax_codes,
        }
    if tool_name == "lookup_register_cashier_references" and isinstance(
        result.get("transactions"), list
    ):
        transactions = []
        for transaction in result["transactions"][:50]:
            if not isinstance(transaction, dict):
                continue
            safe = {"transaction_id": transaction.get("transaction_id")}
            for category in ("register", "cashier"):
                reference = transaction.get(category)
                if not isinstance(reference, dict):
                    continue
                safe[category] = {
                    key: reference.get(key)
                    for key in (
                        "code",
                        "status",
                        "reference_id",
                        "effective_from",
                        "effective_to",
                        "effective_date_state",
                        "effective_on_transaction_date",
                    )
                    if key in reference and reference.get(key) is not None
                }
            transactions.append(safe)
        return {
            "reference_scope": str(result.get("reference_scope") or "")[:240],
            "note": str(result.get("note") or "")[:500],
            "transactions": transactions,
            "truncated": result.get("truncated") is True,
        }
    if tool_name == "lookup_store_references" and isinstance(result.get("transactions"), list):
        transactions = []
        for transaction in result["transactions"][:50]:
            if not isinstance(transaction, dict):
                continue
            safe = {
                key: transaction.get(key)
                for key in (
                    "transaction_id",
                    "source_system",
                    "store_id",
                    "source_store_id",
                    "source_record_id",
                    "business_date",
                    "processing_timestamp",
                    "status",
                    "reference_id",
                    "effective_from",
                    "effective_to",
                    "effective_date_state",
                    "effective_on_transaction_date",
                    "iana_timezone",
                    "timezone_state",
                    "store_local_intake_date",
                )
                if transaction.get(key) is not None
            }
            transactions.append(safe)
        return {
            "reference_scope": str(result.get("reference_scope") or "")[:240],
            "note": str(result.get("note") or "")[:500],
            "business_date": str(result.get("business_date") or "")[:40],
            "transactions": transactions,
            "truncated": result.get("truncated") is True,
        }
    if tool_name == "get_source_record":
        import json

        payload = result.get("payload")
        source_context = {}
        if isinstance(payload, str):
            try:
                parsed = json.loads(payload)
            except (TypeError, ValueError):
                parsed = None

            safe_fields = {
                "receipt_id",
                "transaction_id",
                "line_id",
                "item_code",
                "product_code",
                "sku",
                "product_id",
                "record_type",
                "amount",
                "item_status",
                "item_status_effect",
                "product_status",
                "status_code",
                "register_id",
                "cashier_id",
                "store_id",
                "store_code",
                "mapping_status",
                "source_mapping",
                "capture_status",
                "expected_amount",
                "captured_amount",
                "currency",
                "payment_reference",
            }
            containers = {"item", "items", "line", "lines", "product", "products", "details"}

            def extract(value):
                if isinstance(value, dict):
                    safe = {}
                    for key, child in value.items():
                        normalized = str(key).lower()
                        if normalized in safe_fields and isinstance(
                            child, (str, int, float, bool, type(None))
                        ):
                            safe[str(key)] = child if not isinstance(child, str) else child[:240]
                        elif normalized in containers and isinstance(child, (dict, list)):
                            nested = extract(child)
                            if nested:
                                safe[str(key)] = nested
                    return safe
                if isinstance(value, list):
                    return [entry for item in value[:20] if (entry := extract(item))]
                return {}

            if parsed is not None:
                source_context = extract(parsed)
                if isinstance(parsed, dict) and isinstance(parsed.get("tenders"), list):
                    source_context["tender_row_count"] = len(parsed["tenders"])
        return {
            "source_record_id": result.get("source_record_id"),
            "source_system": result.get("source_system"),
            "status": result.get("status"),
            "truncated": result.get("truncated"),
            "source_context": source_context,
        }
    return None


def _tender_reference_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Summarize only current Tender-reference facts, never historical sale validity."""
    if "TENDER_NOT_FOUND" not in exception_types:
        return []
    findings = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "lookup_tender_references"
            or step.get("status") != "completed"
        ):
            continue
        observation = step.get("observation")
        if (
            not isinstance(observation, dict)
            or observation.get("catalog_status") != "references_present"
            or not isinstance(observation.get("tender_types"), list)
        ):
            continue
        for tender in observation["tender_types"]:
            if not isinstance(tender, dict):
                continue
            code = str(tender.get("tender_type") or "").strip()
            status = str(tender.get("status") or "").strip().lower()
            if not code or status not in {
                "active",
                "inactive",
                "not_found_in_available_references",
            }:
                continue
            cited_ids = list(
                dict.fromkeys(
                    [
                        *(
                            value
                            for key in ("reference_id",)
                            if isinstance((value := tender.get(key)), str) and value
                        ),
                        *(
                            value
                            for key in (
                                "transaction_tender_ids",
                                "transaction_ids",
                                "source_record_ids",
                            )
                            for value in tender.get(key, [])
                            if isinstance(value, str) and value
                        ),
                    ]
                )
            )
            if not cited_ids:
                continue
            updated_at = tender.get("reference_updated_at")
            updated_after = tender.get("updated_after_case_detection")
            if updated_after is True:
                status_text = "active now" if status == "active" else status.replace("_", " ")
                cause = "Tender reference updated after case detection"
                reasoning = (
                    f"Tender type {code} is {status_text} in the current reference data, which was "
                    f"updated at {updated_at or 'an unrecorded time'} after this case was detected. "
                    "Reference history and effective dates are unavailable, so this does not establish "
                    "whether the tender type was valid when the sale occurred."
                )
            elif status == "active":
                cause = "Tender type is active in current reference data"
                reasoning = (
                    f"Tender type {code} is active in the current reference data. Reference history "
                    "and effective dates are unavailable, so this does not establish whether it was "
                    "valid when the sale occurred."
                )
            elif status == "inactive":
                cause = "Tender type is inactive in current reference data"
                reasoning = (
                    f"Tender type {code} is inactive in the current reference data. Reference history "
                    "and effective dates are unavailable, so this does not establish its status when "
                    "the sale occurred."
                )
            else:
                cause = "Tender type absent from available current reference data"
                reasoning = (
                    f"Tender type {code} was not found in the available current Tender references. "
                    "The available reference set may be incomplete, and historical applicability is "
                    "not recorded; this does not by itself prove why the transaction failed validation."
                )
            findings.append(
                {
                    "cause": cause,
                    "verdict": "supported",
                    "reasoning": reasoning,
                    "cited_ids": cited_ids,
                    "producer": "evidence-validation-fallback",
                }
            )
    return findings


def _missing_tender_source_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Keep a source receipt with no tender rows inconclusive about why payment detail is absent."""
    if "TENDER_MISSING" not in exception_types:
        return []
    findings = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "get_source_record"
            or step.get("status") != "completed"
        ):
            continue
        observation = step.get("observation")
        context = observation.get("source_context") if isinstance(observation, dict) else None
        if (
            not isinstance(observation, dict)
            or str(observation.get("source_system") or "").upper() != "POS"
            or observation.get("truncated") is True
            or not isinstance(context, dict)
            or context.get("tender_row_count") != 0
            or not observation.get("source_record_id")
        ):
            continue
        source_id = observation["source_record_id"]
        findings.extend(
            [
                {
                    "cause": "Selling system omitted tender rows from the sale",
                    "verdict": "inconclusive",
                    "reasoning": (
                        "The linked POS sale payload contains no tender rows, but that does not establish "
                        "whether the selling system omitted them or sends tender detail separately. "
                        "The cause remains unverified until linked receipt or payment detail is available; "
                        "do not infer a tender type or amount from the sale total."
                    ),
                    "cited_ids": [source_id],
                    "producer": "evidence-validation-fallback",
                },
                {
                    "cause": "Tender detail was delivered separately from the sale",
                    "verdict": "inconclusive",
                    "reasoning": (
                        "The POS sale payload has no tender rows, and no separate tender feed or receipt "
                        "is linked to this case. The source delivery pattern and payment detail remain "
                        "unverified; do not propose a correction without them."
                    ),
                    "cited_ids": [source_id],
                    "producer": "evidence-validation-fallback",
                },
            ]
        )
    return findings


def _partial_capture_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Support partial capture only when case-linked POS and processor payloads agree exactly."""
    if "AMOUNT_MISMATCH" not in exception_types:
        return []
    transaction_metadata = {}
    for step in steps:
        if (
            isinstance(step, dict)
            and step.get("tool") == "list_transactions"
            and isinstance(step.get("observation"), dict)
        ):
            transaction_metadata = {
                str(row.get("source_record_id")): row
                for row in step["observation"].get("transactions", [])
                if isinstance(row, dict) and row.get("source_record_id")
            }
            break
    observations = [
        step.get("observation")
        for step in steps
        if isinstance(step, dict)
        and step.get("tool") == "get_source_record"
        and step.get("status") == "completed"
        and isinstance(step.get("observation"), dict)
        and step["observation"].get("truncated") is not True
    ]
    pos_records = [
        record
        for record in observations
        if str(record.get("source_system") or "").upper() == "POS"
        and isinstance(record.get("source_context"), dict)
    ]
    processor_records = [
        record
        for record in observations
        if str(record.get("source_system") or "").upper() == "PROCESSOR"
        and isinstance(record.get("source_context"), dict)
    ]
    if len(pos_records) != 1 or len(processor_records) != 1:
        return []
    pos_metadata = transaction_metadata.get(str(pos_records[0].get("source_record_id")), {})
    processor_metadata = transaction_metadata.get(
        str(processor_records[0].get("source_record_id")), {}
    )
    payment_reference = pos_metadata.get("payment_reference_fingerprint")
    if (
        not payment_reference
        or payment_reference != processor_metadata.get("payment_reference_fingerprint")
        or not pos_metadata.get("currency")
        or str(pos_metadata.get("currency")).upper()
        != str(processor_metadata.get("currency") or "").upper()
    ):
        return []
    findings = []
    for processor in processor_records:
        processor_context = processor["source_context"]
        if str(processor_context.get("capture_status") or "").upper() != "PARTIAL":
            continue
        expected = _fallback_money(processor_context.get("expected_amount"))
        captured = _fallback_money(processor_context.get("captured_amount"))
        if expected is None or captured is None or captured >= expected:
            continue
        matching_pos = []
        for pos in pos_records:
            context = pos["source_context"]
            pos_amount = _fallback_money(context.get("amount"))
            if pos_amount is not None and pos_amount == expected:
                matching_pos.append(pos)
        if len(matching_pos) != 1:
            continue
        pos = matching_pos[0]
        cited_ids = [pos.get("source_record_id"), processor.get("source_record_id")]
        if not all(cited_ids):
            continue
        findings.extend(
            [
                {
                    "cause": "Processor reported a partial capture",
                    "verdict": "supported",
                    "reasoning": (
                        f"The linked POS sale records {expected:.2f}, and the processor payload explicitly "
                        f"reports PARTIAL capture of {captured:.2f} against {expected:.2f}. This supports a "
                        "processor-side partial capture; it does not establish that the POS sale is wrong."
                    ),
                    "cited_ids": cited_ids,
                    "producer": "evidence-validation-fallback",
                },
                {
                    "cause": "Tip or surcharge not in POS",
                    "verdict": "inconclusive",
                    "reasoning": "The linked records do not identify a tip or surcharge amount; the partial-capture status alone cannot establish one.",
                    "cited_ids": cited_ids,
                    "producer": "evidence-validation-fallback",
                },
                {
                    "cause": "Keying error",
                    "verdict": "inconclusive",
                    "reasoning": "The linked records do not identify who entered an incorrect amount; the partial-capture status alone cannot establish a keying error.",
                    "cited_ids": cited_ids,
                    "producer": "evidence-validation-fallback",
                },
            ]
        )
        break
    return findings


def _fallback_money(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _register_cashier_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Report scoped current Register/Cashier lookup facts without inferring mapping correctness."""
    categories = {
        "REGISTER_NOT_FOUND": ("register", "Register", "register ID"),
        "CASHIER_NOT_FOUND": ("cashier", "Cashier", "cashier ID"),
    }
    applicable = [
        (kind, *categories[kind]) for kind in sorted(exception_types) if kind in categories
    ]
    if not applicable:
        return []
    findings = []
    source_ids_by_transaction = {}
    for step in steps:
        if (
            isinstance(step, dict)
            and step.get("tool") == "list_transactions"
            and isinstance(step.get("observation"), dict)
        ):
            source_ids_by_transaction = {
                str(row.get("transaction_id")): str(row.get("source_record_id"))
                for row in step["observation"].get("transactions", [])
                if isinstance(row, dict)
                and row.get("transaction_id")
                and row.get("source_record_id")
                and str(row.get("source_system") or "").upper() == "POS"
            }
            break
    verified_source_ids = {
        str((step.get("observation") or {}).get("source_record_id"))
        for step in steps
        if isinstance(step, dict)
        and step.get("tool") == "get_source_record"
        and step.get("status") == "completed"
        and isinstance(step.get("observation"), dict)
        and (step.get("observation") or {}).get("source_record_id")
    }
    source_operator_codes = {}
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "get_source_record"
            or step.get("status") != "completed"
            or not isinstance(step.get("observation"), dict)
        ):
            continue
        observation = step["observation"]
        source_id = observation.get("source_record_id")
        context = observation.get("source_context")
        if not isinstance(source_id, str) or not isinstance(context, (dict, list)):
            continue
        codes = {"register": set(), "cashier": set()}
        pending = [context]
        while pending:
            current = pending.pop()
            if isinstance(current, list):
                pending.extend(current[:20])
            elif isinstance(current, dict):
                for field in codes:
                    value = current.get(f"{field}_id")
                    if value is not None and str(value).strip():
                        codes[field].add(str(value).strip())
                pending.extend(
                    value for value in current.values() if isinstance(value, (dict, list))
                )
        source_operator_codes[source_id] = codes
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "lookup_register_cashier_references"
            or step.get("status") != "completed"
            or not isinstance(step.get("observation"), dict)
        ):
            continue
        observation = step["observation"]
        for transaction in observation.get("transactions", []):
            if not isinstance(transaction, dict):
                continue
            transaction_id = transaction.get("transaction_id")
            if not isinstance(transaction_id, str) or not transaction_id:
                continue
            for _kind, field, label, id_label in applicable:
                reference = transaction.get(field)
                if not isinstance(reference, dict):
                    continue
                status = str(reference.get("status") or "").lower()
                code = str(reference.get("code") or "").strip()
                reference_id = reference.get("reference_id")
                cited_ids = [transaction_id]
                source_record_id = source_ids_by_transaction.get(transaction_id)
                if source_record_id in verified_source_ids:
                    cited_ids.insert(0, source_record_id)
                if isinstance(reference_id, str) and reference_id:
                    cited_ids.append(reference_id)
                source_codes = source_operator_codes.get(source_record_id, {}).get(field, set())
                if code and source_codes != {code}:
                    findings.append(
                        {
                            "cause": f"The POS {label.lower()} ID differs from or is missing in the original source record",
                            "verdict": "inconclusive",
                            "reasoning": (
                                f"The normalized {label.lower()} ID {code} could not be confirmed as the "
                                "same value in the original POS record. Resolve the source-to-transaction "
                                "lineage before deciding whether the reference or mapping needs correction."
                            ),
                            "cited_ids": cited_ids,
                            "producer": "evidence-validation-fallback",
                        }
                    )
                    continue
                if status == "not_found" and code:
                    findings.extend(
                        [
                            {
                                "cause": f"The POS record contains a {id_label} not present in the active {label} references",
                                "verdict": "supported",
                                "reasoning": (
                                    f"The case-scoped POS transaction carries {label.lower()} ID {code}, "
                                    f"which is not present in the available current {label} references. "
                                    "This does not establish whether the source mapping or reference setup is wrong."
                                ),
                                "cited_ids": cited_ids,
                                "producer": "evidence-validation-fallback",
                            },
                            {
                                "cause": f"The POS {label.lower()} mapping is incorrect",
                                "verdict": "inconclusive",
                                "reasoning": (
                                    f"The current {label} lookup did not find {code}, but the available "
                                    "evidence does not show whether the POS mapping is wrong or the "
                                    "reference is missing. Confirm the POS source mapping and reference with their owners."
                                ),
                                "cited_ids": cited_ids,
                                "producer": "evidence-validation-fallback",
                            },
                        ]
                    )
                elif status in {"inactive", "active"}:
                    validity = reference.get("effective_on_transaction_date")
                    if status == "inactive" or validity is False:
                        state = (
                            "inactive"
                            if status == "inactive"
                            else "outside recorded effective dates"
                        )
                        findings.append(
                            {
                                "cause": f"The {label} reference is {state}",
                                "verdict": "supported",
                                "reasoning": (
                                    f"The case-scoped {label.lower()} ID {code} is {state} in current reference data. "
                                    "Confirm approved historical validity before rerunning audit."
                                ),
                                "cited_ids": cited_ids,
                                "producer": "evidence-validation-fallback",
                            }
                        )
                    elif validity is None:
                        findings.append(
                            {
                                "cause": f"The {label} reference has no recorded effective dates",
                                "verdict": "inconclusive",
                                "reasoning": (
                                    f"The {label.lower()} ID {code} is active now, but its effective dates "
                                    "are not recorded, so validity on the transaction date is unproven."
                                ),
                                "cited_ids": cited_ids,
                                "producer": "evidence-validation-fallback",
                            }
                        )
                elif status in {"not_configured", "not_recorded"}:
                    findings.append(
                        {
                            "cause": f"The {label} reference check is {status.replace('_', ' ')}",
                            "verdict": "inconclusive",
                            "reasoning": (
                                f"The current {label} lookup is {status.replace('_', ' ')} for the "
                                "case-scoped transaction. Confirm reference setup and the original POS record."
                            ),
                            "cited_ids": cited_ids,
                            "producer": "evidence-validation-fallback",
                        }
                    )
    return findings


def _store_reference_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Report Store-reference facts only when the original POS/OMS code is available."""
    if "STORE_NOT_FOUND" not in exception_types:
        return []
    findings = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "lookup_store_references"
            or step.get("status") != "completed"
            or not isinstance(step.get("observation"), dict)
        ):
            continue
        observation = step["observation"]
        for transaction in observation.get("transactions", []):
            if not isinstance(transaction, dict):
                continue
            transaction_id = transaction.get("transaction_id")
            if not isinstance(transaction_id, str) or not transaction_id:
                continue
            source_record_id = transaction.get("source_record_id")
            cited_ids = [transaction_id]
            if isinstance(source_record_id, str) and source_record_id:
                cited_ids.insert(0, source_record_id)
            source_code = str(transaction.get("source_store_id") or "").strip()
            if not source_code:
                findings.append(
                    {
                        "cause": "The POS Store code is unavailable in the original source record",
                        "verdict": "inconclusive",
                        "reasoning": (
                            "The Store Day scope identifies where this case is reviewed, but the original "
                            "POS/OMS Store code was not recovered. Confirm it from the source record before "
                            "deciding whether Store setup or source mapping is wrong."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
                continue
            status = str(transaction.get("status") or "").lower()
            reference_id = transaction.get("reference_id")
            if isinstance(reference_id, str) and reference_id:
                cited_ids.append(reference_id)
            source_system = str(transaction.get("source_system") or "POS").upper()
            label = "OMS" if source_system == "OMS" else "POS"
            if status == "not_found":
                findings.extend(
                    [
                        {
                            "cause": f"The {label} store code is not present in the maintained Store references",
                            "verdict": "supported",
                            "reasoning": (
                                f"The original {label} payload contains Store code {source_code}, which is "
                                "not present in the current maintained Store references. This confirms the "
                                "current reference gap but does not establish whether setup or source mapping "
                                "should change."
                            ),
                            "cited_ids": cited_ids,
                            "producer": "evidence-validation-fallback",
                        },
                        {
                            "cause": "The source store mapping is incorrect",
                            "verdict": "inconclusive",
                            "reasoning": (
                                f"The current Store references do not contain {source_code}, but the available "
                                "evidence does not show whether the source mapping is wrong or the Store "
                                "reference is missing. Ask the source and Store setup owners to confirm."
                            ),
                            "cited_ids": cited_ids,
                            "producer": "evidence-validation-fallback",
                        },
                    ]
                )
            elif status == "inactive" or transaction.get("effective_on_transaction_date") is False:
                state = "inactive" if status == "inactive" else "outside recorded effective dates"
                findings.append(
                    {
                        "cause": f"The Store reference is {state}",
                        "verdict": "supported",
                        "reasoning": (
                            f"The original {label} payload contains Store code {source_code}; its current "
                            f"reference is {state}. Confirm approved historical validity before rerunning audit."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
            elif status == "not_configured":
                findings.append(
                    {
                        "cause": "The Store reference catalog is not configured",
                        "verdict": "inconclusive",
                        "reasoning": (
                            "No maintained Store references are available for comparison. Confirm the "
                            "catalog is configured and review the original source code before deciding."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
            elif status == "active" and transaction.get("effective_date_state") == "not_recorded":
                findings.append(
                    {
                        "cause": "The Store reference has no recorded effective dates",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"Store code {source_code} is active now, but its effective dates are not "
                            "recorded, so validity on the sale date is unproven."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
    return findings


def _future_date_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Compare a flagged date only with the Store-local date computed from synced setup."""
    if "FUTURE_DATED_TRANSACTION" not in exception_types:
        return []
    findings = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "lookup_store_references"
            or step.get("status") != "completed"
            or not isinstance(step.get("observation"), dict)
        ):
            continue
        for transaction in step["observation"].get("transactions", []):
            if not isinstance(transaction, dict):
                continue
            transaction_id = transaction.get("transaction_id")
            if not isinstance(transaction_id, str) or not transaction_id:
                continue
            cited_ids = [transaction_id]
            for key in ("source_record_id", "reference_id"):
                value = transaction.get(key)
                if isinstance(value, str) and value:
                    cited_ids.append(value)
            business_date = transaction.get("business_date")
            local_date = transaction.get("store_local_intake_date")
            status = str(transaction.get("status") or "").lower()
            timezone_state = str(transaction.get("timezone_state") or "missing").lower()
            try:
                parsed_business_date = date.fromisoformat(str(business_date))
                parsed_local_date = date.fromisoformat(str(local_date))
            except (TypeError, ValueError):
                parsed_business_date = parsed_local_date = None
            if (
                status != "active"
                or timezone_state != "valid"
                or parsed_business_date is None
                or parsed_local_date is None
            ):
                reason = (
                    f"The Store-local date comparison is unverified for transaction {transaction_id}: "
                    f"Store reference status is {status or 'unavailable'}, timezone state is "
                    f"{timezone_state}, and the recorded dates are {business_date or 'unavailable'} "
                    f"(business date) and {local_date or 'unavailable'} (Store-local intake date). "
                    "Confirm the ERP-synced Store timezone and transaction processing timestamp before deciding."
                )
                findings.append(
                    {
                        "cause": "Store-local future-date check is unverified",
                        "verdict": "inconclusive",
                        "reasoning": reason,
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
                continue
            if parsed_business_date > parsed_local_date:
                findings.append(
                    {
                        "cause": "The source assigned a business date later than the Store-local date when the transaction was received",
                        "verdict": "supported",
                        "reasoning": (
                            f"Transaction {transaction_id} has business date {parsed_business_date.isoformat()}, "
                            f"later than its Store-local intake date {parsed_local_date.isoformat()} in "
                            f"{transaction.get('iana_timezone')}. The source-assigned date must be corrected "
                            "by its owner and synchronized before a fresh audit; the date and Store setup "
                            "were not changed by this review."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
            else:
                findings.append(
                    {
                        "cause": "Store-local future-date check does not reproduce",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"Transaction {transaction_id} has business date {parsed_business_date.isoformat()} "
                            f"and Store-local intake date {parsed_local_date.isoformat()} in "
                            f"{transaction.get('iana_timezone')}; this comparison does not reproduce a "
                            "future business date. The existing audit finding remains open for rule and "
                            "source-history review."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
    return findings


def _missing_product_source_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Use explicit POS status effects, and keep contradictions with normalized detail inconclusive."""
    if "SKU_NOT_FOUND" not in exception_types:
        return []
    findings = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        observation = step.get("observation") if isinstance(step, dict) else None
        context = observation.get("source_context") if isinstance(observation, dict) else None
        nested_contexts = []
        pending = [context] if isinstance(context, (dict, list)) else []
        while pending:
            current = pending.pop()
            if isinstance(current, list):
                pending.extend(current[:20])
                continue
            nested_contexts.append(current)
            pending.extend(
                value
                for key, value in current.items()
                if str(key).lower()
                in {"item", "items", "line", "lines", "product", "products", "details"}
                and isinstance(value, (dict, list))
            )
        suppression_statuses = set()
        for values in nested_contexts:
            status = next(
                (
                    str(values.get(key) or "").strip()
                    for key in ("item_status", "product_status", "status_code")
                    if str(values.get(key) or "").strip()
                ),
                "",
            )
            effect = re.sub(r"\s+", " ", str(values.get("item_status_effect") or "").casefold())
            effect = effect.replace("the ", "").strip(" .,:;")
            if status and effect == "product code omitted from normalized transaction":
                suppression_statuses.add(status)
        if (
            step.get("tool") != "get_source_record"
            or step.get("status") != "completed"
            or not isinstance(observation, dict)
            or str(observation.get("source_system") or "").upper() != "POS"
            or not isinstance(context, dict)
            or not suppression_statuses
            or not observation.get("source_record_id")
        ):
            continue
        source_id = observation["source_record_id"]
        normalized_lines = {}
        for lookup in steps:
            if (
                not isinstance(lookup, dict)
                or lookup.get("tool") != "lookup_item_catalog"
                or lookup.get("status") != "completed"
                or not isinstance(lookup.get("observation"), dict)
            ):
                continue
            for item in lookup["observation"].get("items", []):
                item_source_ids = item.get("source_record_ids") if isinstance(item, dict) else None
                if (
                    not isinstance(item, dict)
                    or not isinstance(item_source_ids, list)
                    or source_id not in item_source_ids
                    or not isinstance(item.get("item_code"), str)
                    or not item["item_code"].strip()
                ):
                    continue
                normalized_lines[item["item_code"].strip()] = [
                    line_id
                    for line_id in item.get("transaction_line_ids", [])
                    if isinstance(line_id, str) and line_id
                ]
        if normalized_lines:
            statuses = ", ".join(sorted(suppression_statuses))
            for normalized_code, line_ids in sorted(normalized_lines.items()):
                findings.append(
                    {
                        "cause": "POS status effect conflicts with normalized Product detail",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"The POS record reports status {statuses} and says the status omitted the "
                            f"Product code, but the linked normalized transaction line contains "
                            f"{normalized_code}. Confirm the source mapping and receipt before deciding "
                            "whether the code was suppressed or transformed."
                        ),
                        "cited_ids": list(dict.fromkeys([source_id, *line_ids])),
                        "producer": "evidence-validation-fallback",
                    }
                )
            continue
        status_label = ", ".join(sorted(suppression_statuses))
        findings.extend(
            [
                {
                    "cause": "POS status or source mapping suppressed the Product code",
                    "verdict": "supported",
                    "reasoning": (
                        f"The linked POS source record reports status {status_label} and explicitly states "
                        "that this status caused the Product code to be omitted from the normalized transaction. "
                        "This confirms the source-status effect, but does not identify the intended Product."
                    ),
                    "cited_ids": [source_id],
                    "producer": "evidence-validation-fallback",
                },
                {
                    "cause": "Item keyed with no SKU",
                    "verdict": "contradicted",
                    "reasoning": (
                        f"The linked POS payload explicitly attributes the blank Product code to status "
                        f"{status_label}, so the blank normalized code is not evidence that an "
                        "operator keyed an empty code."
                    ),
                    "cited_ids": [source_id],
                    "producer": "evidence-validation-fallback",
                },
                {
                    "cause": "Product missing from the Product table",
                    "verdict": "inconclusive",
                    "reasoning": (
                        "The normalized transaction has no Product code to look up. The POS status "
                        "evidence does not establish whether a Product record exists or was valid on "
                        "the sale date."
                    ),
                    "cited_ids": [source_id],
                    "producer": "evidence-validation-fallback",
                },
            ]
        )
    return findings


def _product_catalog_fallback_findings(steps: list[dict], exception_types: set[str]) -> list[dict]:
    """Report exact Product lookup results without inferring sale-date applicability."""
    if "SKU_NOT_FOUND" not in exception_types:
        return []
    findings = []
    for step in steps:
        if (
            not isinstance(step, dict)
            or step.get("tool") != "lookup_item_catalog"
            or step.get("status") != "completed"
        ):
            continue
        observation = step.get("observation")
        if not isinstance(observation, dict):
            continue
        for item in observation.get("items", []):
            if not isinstance(item, dict) or not item.get("item_code"):
                continue
            source_ids = [
                value
                for value in item.get("source_record_ids", [])
                if isinstance(value, str) and value
            ]
            reference_id = item.get("catalog_reference_id")
            if (
                item.get("status") == "active"
                and item.get("updated_after_case_detection") is True
                and item.get("effective_date_support") != "recorded"
                and reference_id
            ):
                cited_ids = list(
                    dict.fromkeys(
                        [
                            reference_id,
                            *(
                                [item["catalog_snapshot_id"]]
                                if isinstance(item.get("catalog_snapshot_id"), str)
                                and item["catalog_snapshot_id"]
                                else []
                            ),
                            *source_ids,
                        ]
                    )
                )
                findings.append(
                    {
                        "cause": "Product exists now; sale-date availability is unverified",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"Product {item['item_code']} is active in the current Product references "
                            "and was updated after the case was detected. No effective-date history is "
                            "recorded, so this lookup cannot establish whether it was valid on the "
                            "transaction business date. Ask the Product owner to confirm the approved "
                            "start date, then revalidate the linked transaction, re-total the Store Day, "
                            "and rerun audit."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
                continue
            if item.get("status") == "not_effective_on_business_date" and reference_id:
                start = item.get("effective_from") or "an unrecorded start date"
                end = item.get("effective_to") or "no recorded end date"
                findings.append(
                    {
                        "cause": "Product was not effective on the transaction business date",
                        "verdict": "supported",
                        "reasoning": (
                            f"Product {item['item_code']} has a recorded effective range from {start} "
                            f"through {end}, which excludes the transaction business date. Confirm the "
                            "approved Product dates or propose a correction to a Product valid on that "
                            "date, then revalidate every linked line, re-total the Store Day, and rerun audit."
                        ),
                        "cited_ids": list(dict.fromkeys([reference_id, *source_ids])),
                        "producer": "evidence-validation-fallback",
                    }
                )
                continue
            if item.get("status") == "invalid_effective_dates" and reference_id:
                findings.append(
                    {
                        "cause": "Product effective dates cannot be verified",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"Product {item['item_code']} has invalid recorded effective dates. Confirm the "
                            "approved Product validity with the catalog owner before revalidating the transaction."
                        ),
                        "cited_ids": list(dict.fromkeys([reference_id, *source_ids])),
                        "producer": "evidence-validation-fallback",
                    }
                )
                continue
            if (
                observation.get("catalog_status") != "applied_snapshot"
                or item.get("status") != "not_found_in_applied_snapshot"
                or not item.get("catalog_snapshot_id")
            ):
                continue
            cited_ids = list(dict.fromkeys([item["catalog_snapshot_id"], *source_ids]))
            revision = observation.get("catalog_revision")
            revision_text = f" at revision {revision}" if revision is not None else ""
            findings.append(
                {
                    "cause": "Product code absent from applied Product snapshot",
                    "verdict": "supported",
                    "reasoning": (
                        f"Product code {item['item_code']} is absent from the applied Product snapshot{revision_text}. "
                        "This confirms snapshot absence only; sale-date validity is unknown because effective-date "
                        "history is not recorded. After approved Product setup or code correction, revalidate linked "
                        "lines, re-total the Store Day, and rerun audit before closing the case."
                    ),
                    "cited_ids": cited_ids,
                    "producer": "evidence-validation-fallback",
                }
            )
    return findings


def _product_source_code_mismatch_findings(
    steps: list[dict], exception_types: set[str]
) -> list[dict]:
    """Flag a single, linked POS code that differs from the normalized Product code."""
    if "SKU_NOT_FOUND" not in exception_types:
        return []
    lookups = [
        step
        for step in steps
        if isinstance(step, dict)
        and step.get("tool") == "lookup_item_catalog"
        and step.get("status") == "completed"
        and isinstance(step.get("observation"), dict)
    ]
    source_steps = [
        step
        for step in steps
        if isinstance(step, dict)
        and step.get("tool") == "get_source_record"
        and step.get("status") == "completed"
        and isinstance(step.get("observation"), dict)
        and str(step["observation"].get("source_system") or "").upper() == "POS"
    ]
    findings = []
    for lookup in lookups:
        observation = lookup["observation"]
        for item in observation.get("items", []):
            if not isinstance(item, dict) or not isinstance(item.get("item_code"), str):
                continue
            source_ids = {
                value
                for value in item.get("source_record_ids", [])
                if isinstance(value, str) and value
            }
            line_ids = [
                value
                for value in item.get("transaction_line_ids", [])
                if isinstance(value, str) and value
            ]
            if not source_ids:
                continue
            for source_step in source_steps:
                source = source_step["observation"]
                source_id = source.get("source_record_id")
                context = source.get("source_context")
                if source_id not in source_ids or not isinstance(context, (dict, list)):
                    continue
                pos_codes = set()
                pending = [context]
                while pending:
                    current = pending.pop()
                    if isinstance(current, list):
                        pending.extend(current[:20])
                    elif isinstance(current, dict):
                        for key, value in current.items():
                            normalized_key = str(key).lower()
                            if normalized_key in {
                                "item_code",
                                "product_code",
                                "sku",
                            } and isinstance(value, str):
                                code = value.strip()
                                if code:
                                    pos_codes.add(code)
                            elif normalized_key in {
                                "item",
                                "items",
                                "line",
                                "lines",
                                "product",
                                "products",
                                "details",
                            } and isinstance(value, (dict, list)):
                                pending.append(value)
                if len(pos_codes) != 1:
                    continue
                pos_code = next(iter(pos_codes))
                normalized_code = item["item_code"].strip()
                if not normalized_code or pos_code.casefold() == normalized_code.casefold():
                    continue
                cited_ids = list(dict.fromkeys([source_id, *line_ids]))
                findings.append(
                    {
                        "cause": "POS source code differs from normalized Product code",
                        "verdict": "inconclusive",
                        "reasoning": (
                            f"The linked POS payload contains Product code {pos_code}, while the normalized "
                            f"transaction line uses {normalized_code}. The available evidence does not "
                            "establish that the source mapping is authorized or that these codes identify "
                            "the same Product. Confirm the receipt and source mapping before proposing "
                            "Product setup or a line correction."
                        ),
                        "cited_ids": cited_ids,
                        "producer": "evidence-validation-fallback",
                    }
                )
    return findings


async def run_evidence_fallback(
    db: AsyncSession,
    case: Case,
    exceptions: list[DBException],
    enabled_tools: list[str] | None = None,
) -> list[dict]:
    """Run transparent, read-only case-scoped lookups when agents return no structured finding."""
    from apps.agents.agent_tools import TOOL_SPECS, EvidenceTools, safe_tool_input_summary

    allowed = (
        set(enabled_tools) if enabled_tools is not None else {spec["name"] for spec in TOOL_SPECS}
    )
    exception_types = {str(exception.exception_type).upper() for exception in exceptions}
    finance_posting_references = {"GL_VARIANCE", "MISSING_GL_POSTING"}
    names = (
        ["get_store_day_totals", "list_audited_totals_exports"]
        if exception_types and exception_types <= finance_posting_references
        else ["list_transactions", "lookup_store_references"]
        if exception_types == {"FUTURE_DATED_TRANSACTION"}
        else [
            "list_transactions",
            "list_transaction_details",
            "get_store_day_totals",
            "list_control_manifests",
            "list_register_events",
            "lookup_ontology",
        ]
    )
    if any("SHOPIFY" in kind or "ORDER" in kind for kind in exception_types):
        names.extend(
            [
                "list_shopify_day_totals",
                "list_shopify_order_revisions",
                "list_related_shopify_decisions",
                "list_connector_logs",
            ]
        )
    if any(
        any(word in kind for word in ("PAYMENT", "REFUND", "TENDER", "SETTLEMENT", "BANK"))
        for kind in exception_types
    ):
        names.append("list_bank_settlement_records")
    if any(any(word in kind for word in ("RULE", "TOTAL", "TAX")) for kind in exception_types):
        names.append("list_configured_rule_definitions")
    if exception_types != {"FUTURE_DATED_TRANSACTION"} and any(
        not ontology.get(kind) for kind in exception_types
    ):
        names.append("list_configured_transaction_rule_context")
    if any(any(term in kind for term in ("ITEM", "SKU", "PRODUCT")) for kind in exception_types):
        names.append("lookup_item_catalog")
    if exception_types & {"REGISTER_NOT_FOUND", "CASHIER_NOT_FOUND"}:
        names.append("lookup_register_cashier_references")
    if "STORE_NOT_FOUND" in exception_types:
        names.append("lookup_store_references")
    if "FUTURE_DATED_TRANSACTION" in exception_types:
        names.append("lookup_store_references")
    if any("TAX" in kind for kind in exception_types):
        names.append("lookup_tax_code_references")
    if any("TENDER" in kind for kind in exception_types):
        names.append("lookup_tender_references")
    tools = EvidenceTools(db, case, allowed)
    steps = []
    transaction_rows = []
    detail_tenders = []
    for name in dict.fromkeys(names):
        if name not in allowed:
            continue
        if (
            name
            in {
                "list_transaction_details",
                "lookup_item_catalog",
                "lookup_tax_code_references",
                "lookup_tender_references",
                "lookup_register_cashier_references",
                "lookup_store_references",
            }
            and not tools.seen_transaction_ids
        ):
            steps.append(
                {
                    "tool": name,
                    "input_summary": "Skipped: no scoped transaction records were returned.",
                    "status": "not_applicable",
                    "reason": "No scoped transaction records were returned.",
                }
            )
            continue
        args = (
            {"term": exceptions[0].exception_type}
            if name == "lookup_ontology" and exceptions
            else {}
        )
        try:
            async with db.begin_nested():
                result = await tools.call(name, args)
            if name == "list_transactions":
                transaction_rows = result.get("transactions", [])
            elif name == "list_transaction_details":
                detail_tenders = result.get("tenders", [])
            rows = sum(len(value) for value in result.values() if isinstance(value, list))
            step = {
                "tool": name,
                "input_summary": safe_tool_input_summary(name, args),
                "status": "failed" if result.get("error") else "completed",
            }
            if not result.get("error"):
                step["records_returned"] = rows
                observation = _safe_fallback_observation(name, result)
                if observation is not None:
                    step["observation"] = observation
            else:
                step["error"] = str(result["error"])[:160]
        except Exception as error:
            step = {
                "tool": name,
                "input_summary": safe_tool_input_summary(name, args),
                "status": "failed",
                "error": type(error).__name__,
            }
        steps.append(step)

    operator_exception_ids = [
        getattr(exception, "id", None)
        for exception in exceptions
        if str(getattr(exception, "exception_type", "")).upper()
        in {"REGISTER_NOT_FOUND", "CASHIER_NOT_FOUND"}
        and getattr(exception, "id", None)
    ]
    if operator_exception_ids and transaction_rows:
        linked_ids_result = await db.execute(
            select(ExceptionTransaction.transaction_id).where(
                ExceptionTransaction.exception_id.in_(operator_exception_ids)
            )
        )
        linked_ids = set(linked_ids_result.scalars().all())
        source_rows = [
            row
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("transaction_id") in linked_ids
            and str(row.get("source_system") or "").upper() == "POS"
            and row.get("source_record_id")
        ]
        for row in source_rows[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE]:
            source_record_id = row["source_record_id"]
            if "get_source_record" not in allowed:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS payload for a transaction linked to this Register/Cashier finding",
                        "status": "not_permitted",
                        "reason": "The configured evidence tools do not allow source-record lookup.",
                    }
                )
                break
            try:
                async with db.begin_nested():
                    result = await tools.call(
                        "get_source_record", {"source_record_id": source_record_id}
                    )
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS payload for a transaction linked to this Register/Cashier finding",
                    "status": "failed" if result.get("error") else "completed",
                }
                if result.get("error"):
                    step["error"] = str(result["error"])[:160]
                else:
                    step["records_returned"] = 1
                    step["observation"] = _safe_fallback_observation("get_source_record", result)
                steps.append(step)
            except Exception as error:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS payload for a transaction linked to this Register/Cashier finding",
                        "status": "failed",
                        "error": type(error).__name__,
                    }
                )

    store_exception_ids = [
        getattr(exception, "id", None)
        for exception in exceptions
        if str(getattr(exception, "exception_type", "")).upper() == "STORE_NOT_FOUND"
        and getattr(exception, "id", None)
    ]
    if store_exception_ids and transaction_rows:
        linked_ids_result = await db.execute(
            select(ExceptionTransaction.transaction_id).where(
                ExceptionTransaction.exception_id.in_(store_exception_ids)
            )
        )
        linked_ids = set(linked_ids_result.scalars().all())
        source_rows = [
            row
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("transaction_id") in linked_ids
            and str(row.get("source_system") or "").upper() in {"POS", "OMS"}
            and row.get("source_record_id")
        ]
        for row in source_rows[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE]:
            source_record_id = row["source_record_id"]
            if "get_source_record" not in allowed:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS/OMS payload for a transaction linked to this Store finding",
                        "status": "not_permitted",
                        "reason": "The configured evidence tools do not allow source-record lookup.",
                    }
                )
                break
            try:
                async with db.begin_nested():
                    result = await tools.call(
                        "get_source_record", {"source_record_id": source_record_id}
                    )
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS/OMS payload for a transaction linked to this Store finding",
                    "status": "failed" if result.get("error") else "completed",
                }
                if result.get("error"):
                    step["error"] = str(result["error"])[:160]
                else:
                    step["records_returned"] = 1
                    step["observation"] = _safe_fallback_observation("get_source_record", result)
                steps.append(step)
            except Exception as error:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS/OMS payload for a transaction linked to this Store finding",
                        "status": "failed",
                        "error": type(error).__name__,
                    }
                )

    if "SKU_NOT_FOUND" in exception_types and transaction_rows:
        linked_transaction_ids = set()
        exception_ids = [getattr(exception, "id", None) for exception in exceptions]
        exception_ids = [exception_id for exception_id in exception_ids if exception_id]
        if exception_ids:
            linked_result = await db.execute(
                select(ExceptionTransaction.transaction_id).where(
                    ExceptionTransaction.exception_id.in_(exception_ids),
                )
            )
            linked_transaction_ids = set(linked_result.scalars().all())
        source_record_ids = {
            row.get("source_record_id")
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("transaction_id") in linked_transaction_ids
            and str(row.get("source_system") or "").upper() == "POS"
            and row.get("source_record_id")
        }
        for source_record_id in sorted(source_record_ids):
            if "get_source_record" not in allowed:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS payload for a transaction linked to this Product finding",
                        "status": "not_permitted",
                        "reason": "The configured evidence tools do not allow source-record lookup.",
                    }
                )
                break
            try:
                async with db.begin_nested():
                    result = await tools.call(
                        "get_source_record", {"source_record_id": source_record_id}
                    )
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS payload for a transaction linked to this Product finding",
                    "status": "failed" if result.get("error") else "completed",
                }
                if result.get("error"):
                    step["error"] = str(result["error"])[:160]
                else:
                    step["records_returned"] = 1
                    step["observation"] = _safe_fallback_observation("get_source_record", result)
            except Exception as error:
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS payload for a transaction linked to this Product finding",
                    "status": "failed",
                    "error": type(error).__name__,
                }
            steps.append(step)
    missing_tender_exception_ids = [
        getattr(exception, "id", None)
        for exception in exceptions
        if str(getattr(exception, "exception_type", "")).upper() == "TENDER_MISSING"
        and getattr(exception, "id", None)
    ]
    detail_lookup_completed = any(
        isinstance(step, dict)
        and step.get("tool") == "list_transaction_details"
        and step.get("status") == "completed"
        for step in steps
    )
    if missing_tender_exception_ids and transaction_rows and detail_lookup_completed:
        linked_result = await db.execute(
            select(ExceptionTransaction.transaction_id).where(
                ExceptionTransaction.exception_id.in_(missing_tender_exception_ids)
            )
        )
        linked_transaction_ids = set(linked_result.scalars().all())
        tendered_transaction_ids = {
            str(row.get("transaction_id"))
            for row in detail_tenders
            if isinstance(row, dict) and row.get("transaction_id")
        }
        source_record_ids = {
            row.get("source_record_id")
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("transaction_id") in linked_transaction_ids
            and row.get("transaction_id") not in tendered_transaction_ids
            and str(row.get("source_system") or "").upper() == "POS"
            and row.get("source_record_id")
        }
        for source_record_id in sorted(source_record_ids)[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE]:
            if "get_source_record" not in allowed:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Original POS payload for a linked sale with no tender rows",
                        "status": "not_permitted",
                        "reason": "The configured evidence tools do not allow source-record lookup.",
                    }
                )
                break
            try:
                async with db.begin_nested():
                    result = await tools.call(
                        "get_source_record", {"source_record_id": source_record_id}
                    )
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS payload for a linked sale with no tender rows",
                    "status": "failed" if result.get("error") else "completed",
                }
                if result.get("error"):
                    step["error"] = str(result["error"])[:160]
                else:
                    step["records_returned"] = 1
                    step["observation"] = _safe_fallback_observation("get_source_record", result)
            except Exception as error:
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Original POS payload for a linked sale with no tender rows",
                    "status": "failed",
                    "error": type(error).__name__,
                }
            steps.append(step)

    amount_exception_ids = [
        getattr(exception, "id", None)
        for exception in exceptions
        if str(getattr(exception, "exception_type", "")).upper() == "AMOUNT_MISMATCH"
        and getattr(exception, "id", None)
    ]
    if amount_exception_ids and transaction_rows:
        linked_result = await db.execute(
            select(ExceptionTransaction.transaction_id).where(
                ExceptionTransaction.exception_id.in_(amount_exception_ids)
            )
        )
        linked_transaction_ids = set(linked_result.scalars().all())
        linked_rows = [
            row
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("transaction_id") in linked_transaction_ids
            and str(row.get("source_system") or "").upper() == "POS"
            and row.get("source_record_id")
        ]
        payment_references = {
            str(row.get("payment_reference")) for row in linked_rows if row.get("payment_reference")
        }
        source_ids = {
            row.get("source_record_id")
            for row in transaction_rows
            if isinstance(row, dict)
            and row.get("source_record_id")
            and (
                row.get("transaction_id") in linked_transaction_ids
                or (
                    str(row.get("source_system") or "").upper() == "PROCESSOR"
                    and row.get("payment_reference")
                    and str(row.get("payment_reference")) in payment_references
                )
            )
        }
        for source_record_id in sorted(source_ids)[:MAX_SOURCE_EVIDENCE_ROWS_PER_SCOPE]:
            if "get_source_record" not in allowed:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Linked POS and processor records for the amount mismatch",
                        "status": "not_permitted",
                        "reason": "The configured evidence tools do not allow source-record lookup.",
                    }
                )
                break
            try:
                async with db.begin_nested():
                    result = await tools.call(
                        "get_source_record", {"source_record_id": source_record_id}
                    )
                step = {
                    "tool": "get_source_record",
                    "input_summary": "Linked POS and processor records for the amount mismatch",
                    "status": "failed" if result.get("error") else "completed",
                }
                if result.get("error"):
                    step["error"] = str(result["error"])[:160]
                else:
                    step["records_returned"] = 1
                    step["observation"] = _safe_fallback_observation("get_source_record", result)
                steps.append(step)
            except Exception as error:
                steps.append(
                    {
                        "tool": "get_source_record",
                        "input_summary": "Linked POS and processor records for the amount mismatch",
                        "status": "failed",
                        "error": type(error).__name__,
                    }
                )
    return steps


async def _apply_judgment_rules(
    db: AsyncSession, case: Case, exception_type: str | None, recommendation
) -> None:
    """Steer the new recommendation with Active judgment rules. Never lets a rule problem fail the investigation."""
    if not exception_type:
        return
    try:
        async with db.begin_nested():
            from apps.agents import agent_settings, judgment_rules

            await judgment_rules.apply_to_recommendation(
                db, case, exception_type, recommendation, await agent_settings.load(db)
            )
    except Exception:  # noqa: BLE001 - guidance is optional; the recommendation stands without it
        logging.getLogger(__name__).exception(
            "judgment rules could not be applied to case %s", case.id
        )


async def _auto_handle(
    db: AsyncSession, case: Case, exception_type: str | None, recommendation
) -> None:
    """Approve without a person only when an approved policy allows it. A failure leaves the case for an auditor."""
    if not exception_type:
        return
    try:
        async with db.begin_nested():
            from apps.agents import agent_settings, approval_policies

            settings = await agent_settings.load(db)
            if settings.get("approval_bypass_enabled"):
                await approval_policies.auto_handle(
                    db, case, exception_type, recommendation, settings
                )
    except Exception:  # noqa: BLE001 - the case simply waits for a person
        logging.getLogger(__name__).exception("automatic handling failed for case %s", case.id)


async def run_investigation(
    db: AsyncSession,
    case: Case,
    exceptions,
    use_agent: bool = True,
    evidence_cache: InvestigationEvidenceCache | None = None,
    run_source: str = "manual",
    agent_batch_state: dict | None = None,
) -> object:
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == case.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if case.amount_needs_review:
        raise HTTPException(
            status_code=409, detail="Case amounts require finance review before investigation"
        )
    deferred_reason = (agent_batch_state or {}).get("provider_pause_reason")
    if deferred_reason == "provider_rate_limit":
        use_agent = False
    from integrations.ontology.ontology_integration import integration

    await integration.refresh()
    ontology_context = integration.context()
    exception_definition = ontology.definition_for(exceptions[0])
    agent_run_id = str(uuid.uuid4())
    agent_run_recorded = {}
    narrative = await _investigation_narrative(
        db,
        case,
        exceptions,
        use_agent,
        ontology_context,
        exception_definition,
        run_source,
        agent_run_id=agent_run_id,
        agent_run_recorded=agent_run_recorded,
        provider_pause_reason=deferred_reason,
    )
    if agent_batch_state is not None:
        provider_pause_reason = agent_run_recorded.get("provider_pause_reason")
        if provider_pause_reason == "provider_rate_limit":
            agent_batch_state["provider_pause_reason"] = provider_pause_reason
        if deferred_reason == "provider_rate_limit":
            nimbus.audit(
                db,
                "AI_REVIEW_DEFERRED",
                case.id,
                "Case",
                case.id,
                "AI review deferred after a provider rate limit",
                actor="investigation-agent",
                after={
                    "reason": deferred_reason,
                    "run_source": run_source,
                    "deterministic_checks_active": True,
                },
            )
    evidence_cache = evidence_cache or InvestigationEvidenceCache(db)
    required = (
        exception_definition["evidence"] if exception_definition else ontology.DEFAULT_EVIDENCE
    )
    rows = await evidence_cache.source_rows(case, required)
    totals, totals_stale, totals_audited = await evidence_cache.store_day_totals(case)
    etype = exceptions[0].exception_type if exceptions else None
    evidence = {
        requirement: evidence_for_requirement(
            requirement,
            rows,
            totals,
            etype,
            totals_stale=totals_stale,
            totals_audited=totals_audited,
        )
        for requirement in required
    }
    provided = await provided_evidence(db, case)
    for requirement in required:
        evidence[requirement].extend(provided.get(requirement.strip().lower(), []))
    # Serialize investigations and all other proposal writers on the case row.
    # The partial unique index is the final guard, while this lock ensures the
    # old proposal is superseded before the replacement is inserted.
    case = (
        await db.execute(
            select(Case)
            .where(Case.id == case.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    previous_conflicts = (
        (
            await db.execute(
                select(EvidenceConflict)
                .where(EvidenceConflict.case_id == case.id, EvidenceConflict.status == "Open")
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for conflict in previous_conflicts:
        conflict.status = "Superseded"
    if previous_conflicts:
        nimbus.audit(
            db,
            "CASE_EVIDENCE_CONFLICT_SUPERSEDED",
            case.id,
            "Case",
            case.id,
            "A new investigation replaced the prior evidence conflict review set",
            actor="investigation-agent",
            after={"conflict_ids": [conflict.id for conflict in previous_conflicts]},
        )
    for old in (
        (
            await db.execute(
                select(Recommendation)
                .where(Recommendation.case_id == case.id, Recommendation.status == "Proposed")
                .with_for_update()
            )
        )
        .scalars()
        .all()
    ):
        old.status = "Superseded"
    recommendation = nimbus.investigate(
        db,
        case,
        exceptions,
        evidence,
        narrative,
        agent_run_id=agent_run_id if agent_run_recorded.get("recorded") else None,
        evidence_findings=agent_run_recorded.get("evidence_findings", []),
    )
    await _apply_judgment_rules(db, case, etype, recommendation)
    await _auto_handle(db, case, etype, recommendation)
    return recommendation


AGENT_BATCH_LIMIT = int(os.getenv("NIMBUS_AGENT_BATCH_LIMIT", "25"))


async def _record_automatic_investigation_failure(
    db: AsyncSession, case_id: str, business_date: str, phase: str, error_type: str | None = None
) -> None:
    """Persist a safe case-timeline marker after an automatic investigation rollback."""
    resumption = phase == "evidence_resumption"
    description = (
        "Automatic evidence recheck stopped before producing findings"
        if resumption
        else "Automatic investigation stopped before producing findings"
    )
    summary = (
        "Automatic evidence recheck stopped before producing findings. The case remains open for review."
        if resumption
        else "Automatic investigation stopped before producing findings. The case remains open for review."
    )
    try:
        case = await db.get(Case, case_id)
        if case is None:
            return
        nimbus.audit(
            db,
            "AGENT_RUN",
            case.id,
            "Case",
            case.id,
            description,
            actor="investigation-agent",
            after={
                "status": "failed",
                "failure_code": "investigation_runtime_error",
                "failure_summary": summary,
                "failure_phase": phase,
                "failure_type": error_type,
                "run_source": "automatic_batch",
                "phase": phase,
                "business_date": business_date,
            },
        )
        await db.commit()
    except Exception:
        logger.exception("Could not record automatic investigation failure for case %s", case_id)
        await db.rollback()


async def auto_investigate(
    db: AsyncSession,
    business_date: str,
    limit: int = 200,
    store_ids: set[str] | None = None,
    *,
    outcomes: dict[str, int] | None = None,
) -> int:
    """Investigate newly raised cases for a batch date. Per-case failures are isolated and never fail the batch.

    The LLM agent handles the highest-exposure cases first, up to NIMBUS_AGENT_BATCH_LIMIT per batch, so an unattended
    run has bounded time and cost. The rest get the deterministic investigation and can be run by the agent on demand."""
    query = select(Case.id).where(
        Case.business_date == business_date,
        Case.status == "Open",
        Case.investigation_status == "Pending",
        Case.amount_needs_review.is_(False),
    )
    if store_ids is not None:
        query = query.where(Case.store_id.in_(store_ids))
    case_ids = (
        (await db.execute(query.order_by(Case.total_exposure.desc(), Case.id).limit(limit)))
        .scalars()
        .all()
    )
    exceptions_by_case: dict[str, list[InvestigationException]] = {}
    if case_ids:
        exception_rows = (
            await db.execute(
                select(
                    DBException.id,
                    DBException.case_id,
                    DBException.exception_type,
                    DBException.exception_amount,
                )
                .where(DBException.case_id.in_(case_ids))
                .order_by(DBException.case_id, DBException.created_at, DBException.id)
            )
        ).all()
        for exception_id, case_id, exception_type, amount in exception_rows:
            exceptions_by_case.setdefault(case_id, []).append(
                InvestigationException(exception_id, exception_type, amount)
            )
    done = 0
    failed = 0
    agent_batch_state: dict[str, str] = {}
    if outcomes is not None:
        outcomes.update({"selected": len(case_ids), "investigated": 0, "failed": 0})
    evidence_cache = InvestigationEvidenceCache(db)
    for i, case_id in enumerate(case_ids):
        try:
            case = await db.get(Case, case_id)
            if case is None:
                continue
            excs = exceptions_by_case.get(case_id, [])
            if excs:
                await run_investigation(
                    db,
                    case,
                    excs,
                    use_agent=(
                        i < AGENT_BATCH_LIMIT
                        and agent_batch_state.get("provider_pause_reason") != "provider_rate_limit"
                    ),
                    evidence_cache=evidence_cache,
                    run_source="automatic_batch",
                    agent_batch_state=agent_batch_state,
                )
                await db.commit()
                done += 1
        except Exception as exc:
            logger.exception("Automatic investigation failed for case %s", case_id)
            await db.rollback()
            evidence_cache.clear()
            failed += 1
            if outcomes is not None:
                outcomes["failed"] = failed
            await _record_automatic_investigation_failure(
                db, case_id, business_date, "initial_investigation", type(exc).__name__
            )
        if outcomes is not None:
            outcomes["investigated"] = done
    if outcomes is not None:
        outcomes["failed"] = failed
    return done


async def resume_waiting_cases(
    db: AsyncSession,
    business_date: str,
    store_ids: set[str] | None = None,
    limit: int = 200,
    *,
    outcomes: dict[str, int] | None = None,
) -> int:
    """Resume waiting investigations only when a newly ingested record meets a required source."""
    query = (
        select(Case.id)
        .where(
            Case.business_date == business_date,
            Case.status == "Open",
            Case.investigation_status.in_(("Awaiting Evidence", "Escalation Required")),
            Case.amount_needs_review.is_(False),
        )
        .order_by(Case.total_exposure.desc(), Case.id)
        .limit(limit)
    )
    if store_ids:
        query = query.where(Case.store_id.in_(store_ids))
    case_ids = (await db.execute(query)).scalars().all()
    if outcomes is not None:
        outcomes.update({"selected": len(case_ids), "resumed": 0, "failed": 0})
    exceptions_by_case: dict[str, list[InvestigationException]] = {}
    if case_ids:
        exception_rows = (
            await db.execute(
                select(
                    DBException.id,
                    DBException.case_id,
                    DBException.exception_type,
                    DBException.exception_amount,
                )
                .where(DBException.case_id.in_(case_ids))
                .order_by(DBException.case_id, DBException.created_at, DBException.id)
            )
        ).all()
        for exception_id, case_id, exception_type, amount in exception_rows:
            exceptions_by_case.setdefault(case_id, []).append(
                InvestigationException(exception_id, exception_type, amount)
            )

    done = 0
    failed = 0
    evidence_cache = InvestigationEvidenceCache(db)
    for case_id in case_ids:
        try:
            case = await db.get(Case, case_id)
            exceptions = exceptions_by_case.get(case_id, [])
            if case is None or not exceptions:
                continue
            definition = ontology.definition_for(exceptions[0])
            requirements = definition["evidence"] if definition else ontology.DEFAULT_EVIDENCE
            rows = await evidence_cache.source_rows(case, requirements)
            totals, totals_stale, totals_audited = await evidence_cache.store_day_totals(case)
            current = {
                requirement: evidence_for_requirement(
                    requirement,
                    rows,
                    totals,
                    exceptions[0].exception_type,
                    totals_stale=totals_stale,
                    totals_audited=totals_audited,
                )
                for requirement in requirements
            }
            previous_rows = (
                (
                    await db.execute(
                        select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case_id)
                    )
                )
                .scalars()
                .all()
            )
            previous: dict[str, set[str]] = {}
            for snapshot in previous_rows:
                previous.setdefault(snapshot.evidence_type, set()).update(
                    snapshot.evidence_data.get("source_record_ids", [])
                )
            has_new_source_evidence = any(
                record["source_record_id"] not in previous.get(requirement, set())
                for requirement, records in current.items()
                for record in records
                if not record.get("missing")
            )
            if not has_new_source_evidence:
                continue
            await run_investigation(
                db,
                case,
                exceptions,
                use_agent=False,
                evidence_cache=evidence_cache,
                run_source="automatic_batch",
            )
            await db.commit()
            evidence_cache.clear()
            done += 1
        except Exception as exc:
            logger.exception("Waiting evidence resumption failed for case %s", case_id)
            await db.rollback()
            evidence_cache.clear()
            failed += 1
            if outcomes is not None:
                outcomes["failed"] = failed
            await _record_automatic_investigation_failure(
                db, case_id, business_date, "evidence_resumption", type(exc).__name__
            )
        if outcomes is not None:
            outcomes["resumed"] = done
    if outcomes is not None:
        outcomes["failed"] = failed
    return done


async def escalate_overdue_refund_evidence(db: AsyncSession, limit: int = 500) -> int:
    """Mark overdue missing-refund evidence cases for analyst follow-up, without deciding them."""
    from model_base import utcnow

    from apps.audit.models import AuditEvent

    now = utcnow()
    case_ids = (
        (
            await db.execute(
                select(Case.id)
                .join(DBException, DBException.case_id == Case.id)
                .where(
                    Case.status == "Open",
                    Case.investigation_status == "Awaiting Evidence",
                    Case.amount_needs_review.is_(False),
                    Case.sla_due_at.is_not(None),
                    Case.sla_due_at <= now,
                    DBException.exception_type == "MISSING_REFUND",
                )
                .order_by(Case.sla_due_at, Case.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    escalated = 0
    for case_id in case_ids:
        case = (
            await db.execute(
                select(Case)
                .where(Case.id == case_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        due_at = case.sla_due_at if case is not None else None
        if due_at is not None and due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=UTC)
        if (
            case is None
            or case.status != "Open"
            or case.investigation_status != "Awaiting Evidence"
            or due_at is None
            or due_at > now
        ):
            continue
        before = {
            "status": case.status,
            "investigation_status": case.investigation_status,
            "priority": case.priority,
            "sla_due_at": case.sla_due_at.isoformat(),
        }
        case.investigation_status = "Escalation Required"
        case.priority = "Critical"
        db.add(
            AuditEvent(
                id=str(uuid.uuid4()),
                event_type="CASE_EVIDENCE_DEADLINE_ESCALATED",
                actor="case-sla-agent",
                object_type="Case",
                object_id=case.id,
                case_id=case.id,
                action_description=(
                    f"Missing-refund evidence deadline passed for {case.case_number}; "
                    "analyst follow-up is required"
                ),
                before_state=before,
                after_state={
                    **before,
                    "investigation_status": "Escalation Required",
                    "priority": "Critical",
                    "reason": "MISSING_REFUND evidence remained incomplete at the case SLA deadline",
                },
            )
        )
        escalated += 1
    if escalated:
        await db.commit()
    return escalated
