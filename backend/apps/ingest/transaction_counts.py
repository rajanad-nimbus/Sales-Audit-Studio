"""Evaluate approved refund activity thresholds over canonical transactions."""

from collections import defaultdict
from decimal import Decimal

from integrations.ontology.audit_controls import AuditRulesUnavailable
from integrations.ontology.ontology_integration import integration
from sqlalchemy import and_, func, or_, select

from apps.totals.calculation import store_location_traits
from apps.transactions.models import CanonicalTransaction

MAX_REFUND_COUNT_SCOPES = 100


def _breaches(count: int, comparison: str, threshold: int) -> bool:
    return count > threshold if comparison == "GT" else count >= threshold


async def refund_activity_evidence(db, store_id: str, business_date: str) -> dict:
    """Return a clearly scoped view of the current approved refund count policy and evidence."""
    try:
        controls = integration.audit_controls()
        rules = controls.transaction_count_rules
    except AuditRulesUnavailable:
        return {"policy_status": "unavailable", "counts": []}
    candidates = [
        rule
        for rule in rules
        if (rule.start_date is None or rule.start_date <= business_date)
        and (rule.end_date is None or rule.end_date >= business_date)
    ]
    if any(rule.location_traits for rule in candidates):
        try:
            traits = await store_location_traits(db, store_id)
        except ValueError:
            return {
                "policy_status": "location_traits_unverified",
                "release_id": controls.release_id,
                "counts": [],
            }
        candidates = [
            rule
            for rule in candidates
            if not rule.location_traits or bool(set(rule.location_traits) & traits)
        ]
    if not candidates:
        return {
            "policy_status": "no_active_rule",
            "release_id": controls.release_id,
            "counts": [],
        }

    counts = []
    for rule in candidates:
        rows = (
            await db.execute(
                select(
                    CanonicalTransaction.register_id,
                    CanonicalTransaction.cashier_id,
                    func.count(CanonicalTransaction.id),
                )
                .where(
                    CanonicalTransaction.store_id == store_id,
                    CanonicalTransaction.business_date == business_date,
                    CanonicalTransaction.transaction_type.in_(rule.transaction_types),
                )
                .group_by(
                    CanonicalTransaction.register_id,
                    CanonicalTransaction.cashier_id,
                )
                .order_by(CanonicalTransaction.register_id, CanonicalTransaction.cashier_id)
            )
        ).all()
        grouped: dict[str | None, int] = defaultdict(int)
        for register_id, cashier_id, count in rows:
            dimension = {
                "Store": None,
                "Register": register_id,
                "Cashier": cashier_id,
            }[rule.balance_level]
            if rule.balance_level == "Store" or dimension:
                grouped[dimension] += count
        counts.extend(
            {
                "rule_id": rule.id,
                "rule_name": rule.name,
                "transaction_types": list(rule.transaction_types),
                "balance_level": rule.balance_level,
                "dimension_value": dimension,
                "currency": None,
                "count": count,
                "comparison": rule.comparison,
                "limit": rule.threshold,
                "over_limit": _breaches(count, rule.comparison, rule.threshold),
                "effective_start_date": rule.start_date,
                "effective_end_date": rule.end_date,
            }
            for dimension, count in sorted(grouped.items(), key=lambda item: item[0] or "")
        )
    truncated = len(counts) > MAX_REFUND_COUNT_SCOPES
    return {
        "policy_status": "active",
        "release_id": controls.release_id,
        "scope": "canonical Return/Refund transactions currently stored for this Store Day",
        "counts": counts[:MAX_REFUND_COUNT_SCOPES],
        "truncated": truncated,
    }


async def run_transaction_count_rules(
    db,
    add,
    *,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
    candidate_scopes: set[tuple[str, str]] | None = None,
) -> None:
    """Raise one rule-linked finding per breached Store Day and approved scope."""
    rules = integration.audit_controls().transaction_count_rules
    if not rules:
        return
    if business_date is None and store_ids is None and not candidate_scopes:
        return

    by_rule = defaultdict(list)
    for rule in rules:
        query = select(
            CanonicalTransaction.store_id,
            CanonicalTransaction.business_date,
            CanonicalTransaction.register_id,
            CanonicalTransaction.cashier_id,
            func.count(CanonicalTransaction.id),
        ).where(CanonicalTransaction.transaction_type.in_(rule.transaction_types))
        if business_date:
            query = query.where(CanonicalTransaction.business_date == business_date)
        if store_ids is not None:
            query = query.where(CanonicalTransaction.store_id.in_(store_ids))
        elif not business_date and candidate_scopes:
            query = query.where(
                or_(
                    *[
                        and_(
                            CanonicalTransaction.store_id == store_id,
                            CanonicalTransaction.business_date == day,
                        )
                        for store_id, day in candidate_scopes
                    ]
                )
            )
        query = query.group_by(
            CanonicalTransaction.store_id,
            CanonicalTransaction.business_date,
            CanonicalTransaction.register_id,
            CanonicalTransaction.cashier_id,
        )
        by_rule[rule.id] = (rule, (await db.execute(query)).all())

    traits_by_store = {}
    needs_traits = any(rule.location_traits for rule in rules)
    if needs_traits:
        stores = {
            store_id
            for _rule, rows in by_rule.values()
            for store_id, *_ in rows
        }
        for store_id in stores:
            try:
                traits_by_store[store_id] = await store_location_traits(db, store_id)
            except ValueError:
                traits_by_store[store_id] = set()

    for rule, rows in by_rule.values():
        grouped_counts: dict[tuple[str, str, str | None], int] = defaultdict(int)
        for store_id, day, register_id, cashier_id, count in rows:
            if rule.start_date and day < rule.start_date:
                continue
            if rule.end_date and day > rule.end_date:
                continue
            if rule.location_traits and not (
                set(rule.location_traits) & traits_by_store.get(store_id, set())
            ):
                continue
            dimension = {
                "Store": None,
                "Register": register_id,
                "Cashier": cashier_id,
            }[rule.balance_level]
            if rule.balance_level != "Store" and not dimension:
                continue
            grouped_counts[(store_id, day, dimension)] += count

        for (store_id, day, _dimension), count in grouped_counts.items():
            if _breaches(count, rule.comparison, rule.threshold):
                add(
                    rule.error_code,
                    store_id,
                    day,
                    Decimal("0"),
                    None,
                    rule.id,
                    rule.name,
                )

