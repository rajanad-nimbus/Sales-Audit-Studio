"""Read-only helpers for evidence that is not stored as canonical transactions."""

import json
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import and_, func, or_, select

from apps.audit.models import AuditEvent
from apps.cases.models import Case as DBCase
from apps.cases.models import (
    Exception as DBException,
)
from apps.cases.models import (
    ExceptionTransaction,
    HumanDecision,
    Recommendation,
)
from apps.controls.rules.models import ConfiguredAuditRule
from apps.ingest.common import LINEAGE
from apps.ingest.manifests import iter_manifests
from apps.ingest.models import ReconciliationMatch, SourceRecord
from apps.store_days.models import StoreDay
from apps.transactions.models import CanonicalTransaction

MAX_CONTROL_MANIFESTS_PER_CASE = 100
MAX_SHOPIFY_DAY_TOTALS_PER_CASE = 100
SHOPIFY_DAY_TOTAL_PAGE_SIZE = 500
MAX_SETTLEMENT_EVIDENCE_ROWS_PER_SOURCE = 100
MAX_CONNECTOR_LOGS_PER_CASE = 100
MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE = 50


async def related_shopify_decisions_for_case(db, case, records):
    """Find earlier case decisions and approved manual matches for exact Shopify orders."""
    order_references = {
        transaction.payment_reference
        for transaction, source in records
        if source.source_system == "Shopify"
        and transaction.transaction_type in {"Order", "Refund"}
        and transaction.payment_reference
    }
    if not order_references:
        return [], False
    refund_event_times = [
        transaction.event_timestamp
        for transaction, source in records
        if source.source_system == "Shopify"
        and transaction.transaction_type == "Refund"
        and transaction.payment_reference in order_references
        and transaction.event_timestamp is not None
    ]
    if not refund_event_times:
        refund_event_times = [
            transaction.event_timestamp
            for transaction, source in records
            if source.source_system == "Shopify"
            and transaction.transaction_type == "Order"
            and transaction.payment_reference in order_references
            and transaction.event_timestamp is not None
        ]
    decision_cutoff = min(refund_event_times) if refund_event_times else None
    candidates = (
        select(
            HumanDecision.id.label("decision_id"),
            CanonicalTransaction.id.label("transaction_id"),
            func.row_number()
            .over(
                partition_by=HumanDecision.id,
                order_by=(CanonicalTransaction.event_timestamp, CanonicalTransaction.id),
            )
            .label("rank"),
        )
        .join(DBCase, DBCase.id == HumanDecision.case_id)
        .join(Recommendation, Recommendation.id == HumanDecision.recommendation_id)
        .join(DBException, DBException.case_id == DBCase.id)
        .join(ExceptionTransaction, ExceptionTransaction.exception_id == DBException.id)
        .join(
            CanonicalTransaction,
            CanonicalTransaction.id == ExceptionTransaction.transaction_id,
        )
        .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
        .where(
            DBCase.id != case.id,
            DBCase.store_id == case.store_id,
            Recommendation.action_class == "Manual Review",
            CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
            CanonicalTransaction.store_id == case.store_id,
            CanonicalTransaction.payment_reference.in_(order_references),
        )
    ).subquery()
    query = (
        select(HumanDecision, DBCase, Recommendation, CanonicalTransaction, SourceRecord)
        .join(candidates, candidates.c.decision_id == HumanDecision.id)
        .join(DBCase, DBCase.id == HumanDecision.case_id)
        .join(Recommendation, Recommendation.id == HumanDecision.recommendation_id)
        .join(CanonicalTransaction, CanonicalTransaction.id == candidates.c.transaction_id)
        .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
        .where(candidates.c.rank == 1)
        .order_by(HumanDecision.created_at.desc(), HumanDecision.id.desc())
    )
    rows = (await db.execute(query.limit(MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE + 1))).all()
    decisions = []
    seen_decisions = set()
    for decision, prior_case, recommendation, transaction, source in rows[
        :MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE
    ]:
        if decision.id in seen_decisions:
            continue
        seen_decisions.add(decision.id)
        decisions.append(
            {
                "decision_id": decision.id,
                "case_id": prior_case.id,
                "case_number": prior_case.case_number,
                "case_status": prior_case.status,
                "business_date": prior_case.business_date,
                "recommendation_id": recommendation.id,
                "disposition_type": recommendation.disposition_type,
                "action_class": recommendation.action_class,
                "decision_type": decision.decision_type,
                "decision": decision.decision,
                "authority_check": decision.authority_check,
                "actor": decision.actor,
                "decided_at": decision.created_at.isoformat(),
                "transaction_id": transaction.id,
                "source_record_id": source.id,
                "source_system": source.source_system,
                "payment_reference": transaction.payment_reference,
            }
        )

    # Approved transaction matches are operational reconciliation decisions too. Include
    # only matches that contain an exact Shopify transaction for this order/store; a
    # proposed or rejected match is not evidence that the order was reconciled.
    order_transactions = (
        await db.execute(
            select(CanonicalTransaction, SourceRecord)
            .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
            .where(
                CanonicalTransaction.store_id == case.store_id,
                CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                CanonicalTransaction.transaction_type.in_(("Order", "Refund")),
                CanonicalTransaction.payment_reference.in_(order_references),
                SourceRecord.source_system == "Shopify",
            )
            .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
        )
    ).all()
    shopify_transactions = {
        transaction.id: (transaction, source) for transaction, source in order_transactions
    }
    manual_matches = (
        (
            await db.execute(
                select(ReconciliationMatch)
                .where(
                    ReconciliationMatch.store_id == case.store_id,
                    ReconciliationMatch.status == "Approved",
                    ReconciliationMatch.reviewed_at.is_not(None),
                    *(
                        (ReconciliationMatch.reviewed_at <= decision_cutoff,)
                        if decision_cutoff is not None
                        else ()
                    ),
                )
                .order_by(ReconciliationMatch.reviewed_at, ReconciliationMatch.id)
                .limit(MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE * 10 + 1)
            )
        )
        .scalars()
        .all()
    )
    manual_matches_truncated = len(manual_matches) > MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE * 10
    seen_matches = set()
    for match in manual_matches[: MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE * 10]:
        match_ids = match.transaction_ids if isinstance(match.transaction_ids, list) else []
        for transaction_id in match_ids:
            linked = shopify_transactions.get(transaction_id)
            if linked is None:
                continue
            transaction, source = linked
            match_key = (match.id, transaction.payment_reference)
            if match_key in seen_matches:
                continue
            seen_matches.add(match_key)
            decisions.append(
                {
                    "decision_id": match.id,
                    "case_id": None,
                    "case_number": None,
                    "case_status": None,
                    "business_date": transaction.business_date,
                    "recommendation_id": None,
                    "disposition_type": "Manual Reconciliation",
                    "action_class": "Approved Match",
                    "decision_type": match.match_type,
                    "decision": "Approved",
                    "authority_check": "FinanceApproval",
                    "actor": match.reviewed_by,
                    "decided_at": match.reviewed_at.isoformat() if match.reviewed_at else None,
                    "transaction_id": transaction.id,
                    "source_record_id": source.id,
                    "source_system": "Reconciliation Match",
                    "evidence_source": "Reconciliation Match",
                    "payment_reference": transaction.payment_reference,
                    "rationale": match.rationale,
                }
            )
    decisions_by_order = {}
    decisions_by_signature = {}
    decisions.sort(key=lambda item: item["decided_at"] or "", reverse=True)
    decisions_truncated = len(decisions) > MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE
    decisions = decisions[:MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE]
    for decision in decisions:
        order_id = decision["payment_reference"]
        signature = (
            decision["decision"].casefold(),
            decision["authority_check"].casefold(),
            decision["action_class"].casefold(),
        )
        decisions_by_order.setdefault(order_id, set()).add(decision["decision"].casefold())
        key = (order_id, signature)
        decisions_by_signature[key] = decisions_by_signature.get(key, 0) + 1
    for decision in decisions:
        order_id = decision["payment_reference"]
        signature = (
            decision["decision"].casefold(),
            decision["authority_check"].casefold(),
            decision["action_class"].casefold(),
        )
        decision["conflict_detected"] = len(decisions_by_order[order_id]) > 1
        decision["duplicate_decision"] = decisions_by_signature[(order_id, signature)] > 1
    return decisions, (
        len(rows) > MAX_RELATED_SHOPIFY_DECISIONS_PER_CASE
        or manual_matches_truncated
        or decisions_truncated
    )


async def connector_logs_for_case(db, store_id: str, business_date: str):
    """Return scoped Shopify scheduler outcomes whose fetch window includes this store day."""
    day_start = datetime.combine(date.fromisoformat(business_date), time.min, tzinfo=UTC)
    day_end = day_start + timedelta(days=1)
    query = (
        select(AuditEvent)
        .where(
            AuditEvent.object_type == "ShopifySync",
            AuditEvent.event_type.in_(
                (
                    "SHOPIFY_SCHEDULED_SYNC",
                    "SHOPIFY_SCHEDULED_SYNC_FAILED",
                    "SHOPIFY_SCHEDULED_SYNC_SKIPPED",
                )
            ),
            AuditEvent.after_state["source_system"].as_string() == "Shopify",
            AuditEvent.after_state["store_id"].as_string() == store_id,
            AuditEvent.after_state["window_start"].as_string() <= day_end.isoformat(),
            AuditEvent.after_state["window_end"].as_string() >= day_start.isoformat(),
        )
        .order_by(AuditEvent.created_at, AuditEvent.id)
    )
    rows = (await db.execute(query.limit(MAX_CONNECTOR_LOGS_PER_CASE + 1))).scalars().all()
    return rows[:MAX_CONNECTOR_LOGS_PER_CASE], len(rows) > MAX_CONNECTOR_LOGS_PER_CASE


async def configured_rules_for_case(db, case_id: str) -> list[ConfiguredAuditRule]:
    """Return only configured total rules named by this case's CONFIGURED_RULE_VARIANCE errors."""
    detection_rule_ids = (
        (
            await db.execute(
                select(DBException.detection_rule_id)
                .where(
                    DBException.case_id == case_id,
                    DBException.exception_type == "CONFIGURED_RULE_VARIANCE",
                    DBException.detection_rule_id != "",
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    if not detection_rule_ids:
        return []
    return (
        (
            await db.execute(
                select(ConfiguredAuditRule)
                .where(ConfiguredAuditRule.id.in_(detection_rule_ids))
                .order_by(ConfiguredAuditRule.execution_order, ConfiguredAuditRule.id)
            )
        )
        .scalars()
        .all()
    )


def _valid_rule_evaluation_results(outcomes) -> bool:
    """Reject malformed or internally contradictory configured-total outcomes."""
    if not isinstance(outcomes, list):
        return False
    allowed_statuses = {"Breach", "WithinThreshold", "NotEvaluated", "Skipped"}
    by_id = {}
    for result in outcomes:
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("rule_id"), str)
            or not result["rule_id"]
            or not isinstance(result.get("name"), str)
            or not isinstance(result.get("execution_order"), int)
            or isinstance(result.get("execution_order"), bool)
            or result.get("status") not in allowed_statuses
            or result["rule_id"] in by_id
        ):
            return False
        by_id[result["rule_id"]] = result

    for result in outcomes:
        status = result["status"]
        if status == "Skipped":
            stopped_by = result.get("stopped_by_rule_id")
            reason = result.get("reason")
            if not isinstance(stopped_by, str) or not stopped_by or not isinstance(reason, str):
                return False
            if reason == "An earlier total rule breached and stopped processing.":
                stopping_rule = by_id.get(stopped_by)
                if (
                    stopping_rule is None
                    or stopping_rule.get("status") != "Breach"
                    or stopping_rule.get("stop_processing") is not True
                    or (
                        stopping_rule["execution_order"],
                        stopping_rule["name"],
                        stopping_rule["rule_id"],
                    )
                    >= (
                        result["execution_order"],
                        result["name"],
                        result["rule_id"],
                    )
                ):
                    return False
            elif reason != "A prior transaction rule stopped processing before this rule.":
                return False
        elif status in {"Breach", "WithinThreshold"}:
            dimensions = result.get("dimensions")
            if not isinstance(dimensions, list):
                return False
            if any(
                not isinstance(dimension, dict)
                or not isinstance(dimension.get("breached"), bool)
                or not isinstance(dimension.get("observed"), str)
                for dimension in dimensions
            ):
                return False
            has_breach = any(dimension["breached"] for dimension in dimensions)
            if has_breach != (status == "Breach"):
                return False
        elif status == "NotEvaluated" and not isinstance(result.get("reason"), str):
            return False
    return True


async def configured_rule_evaluation_for_day(db, store_id: str, business_date: str) -> dict:
    """Return rule outcomes only when their snapshot matches the current non-stale totals."""
    day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == store_id,
                StoreDay.business_date == business_date,
            )
        )
    ).scalar_one_or_none()
    if day is None:
        return {"status": "unavailable", "reason": "No Store Day exists for this case."}
    if day.totals_stale:
        return {
            "status": "stale",
            "audit_version": day.audit_version,
            "reason": "Store Day totals are stale; configured rule outcomes cannot be applied.",
        }
    event = (
        await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.object_type == "StoreDay",
                AuditEvent.object_id == day.id,
                AuditEvent.event_type == "STORE_DAY_RULE_EVALUATION",
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    state = event.after_state if event and isinstance(event.after_state, dict) else {}
    outcomes = state.get("rule_results")
    if (
        state.get("audit_version") != day.audit_version
        or state.get("store_id") != store_id
        or state.get("business_date") != business_date
        or not _valid_rule_evaluation_results(outcomes)
    ):
        return {
            "status": "unavailable",
            "audit_version": day.audit_version,
            "reason": "No valid rule-evaluation snapshot matches the current Store Day audit version and scope.",
        }
    return {
        "status": "current",
        "audit_version": day.audit_version,
        "rule_results": outcomes,
    }


async def control_manifests_for_case(db, store_id: str, business_date: str):
    """Return archived or processed POS controls for one store day, bounded and ordered."""
    matches: list[tuple[SourceRecord, dict]] = []
    async for record in iter_manifests(
        db,
        business_date,
        ("Archived", "Processed"),
        source_system="POSControl",
    ):
        try:
            payload = json.loads(record.payload)
        except (UnicodeDecodeError, TypeError, ValueError):
            continue
        if (
            not isinstance(payload, dict)
            or payload.get("store_id") != store_id
            or payload.get("business_date") != business_date
        ):
            continue
        matches.append((record, payload))
        if len(matches) > MAX_CONTROL_MANIFESTS_PER_CASE:
            return matches[:MAX_CONTROL_MANIFESTS_PER_CASE], True
    return matches, False


async def shopify_day_totals_for_case(db, store_id: str, business_date: str):
    """Return scoped Shopify day-control revisions, including superseded/quarantined evidence."""
    day = date.fromisoformat(business_date)
    start = datetime.combine(day, time.min, tzinfo=UTC)
    end = start + timedelta(days=1)
    query = select(SourceRecord).where(
        SourceRecord.source_system == "Shopify",
        SourceRecord.status.in_(("Archived", "Processed", "Superseded", "Quarantined")),
        SourceRecord.source_event_time >= start,
        SourceRecord.source_event_time < end,
    )
    matches: list[tuple[SourceRecord, dict]] = []
    cursor: tuple[datetime, str] | None = None
    while True:
        page_query = query
        if cursor:
            received_at, record_id = cursor
            page_query = page_query.where(
                or_(
                    SourceRecord.received_at < received_at,
                    and_(SourceRecord.received_at == received_at, SourceRecord.id < record_id),
                )
            )
        page = (
            (
                await db.execute(
                    page_query.order_by(
                        SourceRecord.received_at.desc(), SourceRecord.id.desc()
                    ).limit(SHOPIFY_DAY_TOTAL_PAGE_SIZE)
                )
            )
            .scalars()
            .all()
        )
        if not page:
            return matches, False
        for record in page:
            try:
                payload = json.loads(record.payload)
            except (UnicodeDecodeError, TypeError, ValueError):
                continue
            if (
                not isinstance(payload, dict)
                or payload.get("record_type") != "DayTotal"
                or payload.get("store_id") != store_id
                or payload.get("business_date") != business_date
            ):
                continue
            matches.append((record, payload))
            if len(matches) > MAX_SHOPIFY_DAY_TOTALS_PER_CASE:
                return matches[:MAX_SHOPIFY_DAY_TOTALS_PER_CASE], True
        if len(page) < SHOPIFY_DAY_TOTAL_PAGE_SIZE:
            return matches, False
        last = page[-1]
        cursor = (last.received_at, last.id)


async def settlement_records_for_case(
    db, store_id: str, settlement_date: str, *, include_next_day: bool = False
):
    """Return bounded processor and bank records for the relevant settlement window."""
    by_source: dict[str, list[tuple[CanonicalTransaction, SourceRecord]]] = {}
    truncated_sources: set[str] = set()
    settlement_dates = (settlement_date,)
    if include_next_day:
        next_day = date.fromisoformat(settlement_date) + timedelta(days=1)
        settlement_dates = (settlement_date, next_day.isoformat())
    for source in ("Processor", "Bank"):
        rows = (
            await db.execute(
                select(CanonicalTransaction, SourceRecord)
                .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                .where(
                    CanonicalTransaction.store_id == store_id,
                    CanonicalTransaction.settlement_date.in_(settlement_dates),
                    SourceRecord.source_system == source,
                )
                .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
                .limit(MAX_SETTLEMENT_EVIDENCE_ROWS_PER_SOURCE + 1)
            )
        ).all()
        by_source[source] = rows[:MAX_SETTLEMENT_EVIDENCE_ROWS_PER_SOURCE]
        if len(rows) > MAX_SETTLEMENT_EVIDENCE_ROWS_PER_SOURCE:
            truncated_sources.add(source)
    return by_source, truncated_sources
