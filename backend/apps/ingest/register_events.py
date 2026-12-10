"""Store and audit register events: till and drawer activity with no sale behind it."""

import uuid
from collections import Counter
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from integrations.ontology.audit_controls import AuditRulesUnavailable, RegisterEventRule
from integrations.ontology.ontology_integration import integration
from sqlalchemy import and_, func, or_, select

from apps.exports.models import ExportItem
from apps.ingest.models import RegisterEvent
from apps.ingest.pos_formats import standard
from apps.security.sensitive_data import (
    contains_sensitive_payment_data,
    mask_pan_value,
    redact_sensitive_fields,
)
from apps.store_days.freshness import invalidate_totals_many, lock_store_days
from apps.system.options import credit_card_number_mask, credit_card_security_level
from apps.totals.calculation import store_location_traits
from apps.transactions.models import CanonicalTransaction, TransactionLine

CENT = Decimal("0.01")
BATCH = 400
# A declared total adds a value to the day, a post void takes its original out of the totals, and a paid in or
# paid out moves tender totals.
TOTALS_AFFECTING = (standard.TOTAL, standard.POST_VOID, standard.PAID_IN, standard.PAID_OUT)


def event_amount(tx: dict) -> Decimal | None:
    """Cash moved by a paid-in/out, pull or loan (its tenders), or the value a TOTAL record carries."""
    if tx["type"] in standard.CASH_MOVEMENT_TYPES and tx["tenders"]:
        moved = sum((abs(Decimal(t["amount"])) for t in tx["tenders"]), Decimal("0"))
    elif tx.get("value"):
        value = Decimal(tx["value"])
        moved = value if tx["type"] == standard.TOTAL else abs(value)
    else:
        return None
    return moved.quantize(CENT, rounding=ROUND_HALF_UP)


def movement_tender(tx: dict) -> dict:
    """Which tender a paid in or paid out moved; a log that names none moved cash."""
    if tx["type"] not in (standard.PAID_IN, standard.PAID_OUT) or not tx["tenders"]:
        return {}
    tender = tx["tenders"][0]
    return {
        "movement_tender": {
            "tender_type": tender.get("tender_type"),
            "client_tender_code": tender.get("client_tender_code"),
        }
    }


async def ingest_register_events(db, log: standard.StandardLog, currency: str = "USD") -> dict:
    """Store a log's register events; one already stored (same source record id) is skipped."""
    events = standard.register_events(log)
    block_card_data = await credit_card_security_level(db) == "Block"
    mask_character = await credit_card_number_mask(db)
    for event in events:
        event["_card_data_blocked"] = block_card_data and contains_sensitive_payment_data(event)
        if not event["_card_data_blocked"]:
            for field in ("source_record_id", "transaction_number", "original_transaction_number"):
                event[field] = mask_pan_value(event.get(field), mask_character)
    total_days = {
        (tx["store_id"], tx["business_date"])
        for tx in events
        if tx["type"] in TOTALS_AFFECTING and not tx["_card_data_blocked"]
    }
    days = await lock_store_days(db, total_days)
    changed_total_days = set()
    known: set[str] = set()
    for start in range(0, len(events), BATCH):
        ids = [e["source_record_id"] for e in events[start : start + BATCH]]
        known |= set(
            (
                await db.execute(
                    select(RegisterEvent.source_record_id).where(
                        RegisterEvent.source_record_id.in_(ids)
                    )
                )
            )
            .scalars()
            .all()
        )
    created = 0
    quarantined = 0
    duplicates_skipped = 0
    day_closes: set[tuple[str, str]] = set()
    for tx in events:
        if tx["_card_data_blocked"]:
            quarantined += 1
            continue
        if tx["source_record_id"] in known:
            duplicates_skipped += 1
            continue
        known.add(tx["source_record_id"])
        db.add(
            RegisterEvent(
                id=str(uuid.uuid4()),
                source_record_id=tx["source_record_id"],
                source_format=log.source_format,
                store_id=tx["store_id"],
                business_date=tx["business_date"],
                register_id=tx["register_id"] or None,
                cashier_id=tx["cashier_id"] or None,
                event_time=datetime.fromisoformat(tx["event_time"]),
                event_type=tx["type"],
                sub_type=tx["sub_type"] or None,
                transaction_number=tx["transaction_number"],
                original_transaction_number=tx["original_transaction_number"],
                original_register_id=tx["original_register_id"],
                reason_code=tx["reason_code"],
                details=redact_sensitive_fields(
                    (tx.get("details") or {}) | movement_tender(tx), mask_character
                ),
                amount=event_amount(tx),
                currency=currency,
            )
        )
        if tx["type"] in TOTALS_AFFECTING:
            changed_total_days.add((tx["store_id"], tx["business_date"]))
        if tx["type"] == standard.DAY_CLOSE:
            day_closes.add((tx["store_id"], tx["business_date"]))
        created += 1
    await invalidate_totals_many(
        db, [days[key] for key in changed_total_days if key in days], "ingest:POS"
    )
    await db.flush()
    from apps.jobs.store_day_jobs import day_closes_arrived

    await day_closes_arrived(db, day_closes)
    return {
        "received": len(events),
        "created": created,
        "duplicates_skipped": duplicates_skipped,
        "quarantined": quarantined,
    }


async def original_is_on_file(db, event: RegisterEvent) -> bool:
    """Is the transaction a post-void cancels stored, as a sale or return or as another register event?"""
    register = event.original_register_id or event.register_id
    number = event.original_transaction_number
    sale = await db.execute(
        select(func.count())
        .select_from(CanonicalTransaction)
        .where(
            CanonicalTransaction.store_id == event.store_id,
            CanonicalTransaction.register_id == register,
            CanonicalTransaction.payment_reference.like(f"%-{register}-{number}"),
        )
    )
    if sale.scalar_one():
        return True
    other = await db.execute(
        select(func.count())
        .select_from(RegisterEvent)
        .where(
            RegisterEvent.store_id == event.store_id,
            RegisterEvent.register_id == register,
            RegisterEvent.transaction_number == number,
            RegisterEvent.id != event.id,
        )
    )
    return bool(other.scalar_one())


async def exported_original_amount(db, event: RegisterEvent) -> Decimal | None:
    """Value of a post void's original if it was already sent, or reserved to be sent, downstream."""
    sales = (
        await db.scalars(
            select(CanonicalTransaction).where(
                CanonicalTransaction.store_id == event.store_id,
                CanonicalTransaction.business_date == event.business_date,
                CanonicalTransaction.register_id
                == (event.original_register_id or event.register_id),
                or_(
                    CanonicalTransaction.transaction_number == event.original_transaction_number,
                    func.ltrim(CanonicalTransaction.transaction_number, "0")
                    == event.original_transaction_number,
                ),
            )
        )
    ).all()
    for sale in sales:
        lines = select(TransactionLine.id).where(TransactionLine.transaction_id == sale.id)
        exported = await db.scalar(
            select(ExportItem.id)
            .where(or_(ExportItem.object_id == sale.id, ExportItem.object_id.in_(lines)))
            .limit(1)
        )
        if exported:
            return abs(sale.signed_amount)
    return None


async def run_register_event_rules(
    db, add, business_date: str | None = None, store_ids: set[str] | None = None
):
    """Audit register activity using approved event-count rules and fixed event checks."""
    query = select(RegisterEvent).where(RegisterEvent.audited.is_(False))
    if business_date:
        query = query.where(RegisterEvent.business_date == business_date)
    if store_ids is not None:
        query = query.where(RegisterEvent.store_id.in_(store_ids))
    events = (
        (await db.execute(query.order_by(RegisterEvent.event_time, RegisterEvent.id)))
        .scalars()
        .all()
    )

    # A scoped reconciliation may need to re-evaluate already audited events against a
    # newly approved release, even when there are no unaudited events left in the day.
    rules = ()
    if events or business_date or store_ids is not None:
        try:
            rules = integration.audit_controls().register_event_rules
        except AuditRulesUnavailable:
            # Missing ontology policy must stop configurable No Sale evaluation. The
            # independent post-void original-reference check remains deterministic.
            if any(event.event_type == standard.NO_SALE for event in events):
                raise
    count_event_types = {rule.event_type for rule in rules}
    pending_count_days = {
        (event.store_id, event.business_date)
        for event in events
        if event.event_type in count_event_types
    }
    if count_event_types and (business_date or store_ids is not None or pending_count_days):
        all_count_query = select(RegisterEvent).where(
            RegisterEvent.event_type.in_(count_event_types)
        )
        if business_date:
            all_count_query = all_count_query.where(RegisterEvent.business_date == business_date)
        if store_ids is not None:
            all_count_query = all_count_query.where(RegisterEvent.store_id.in_(store_ids))
        elif not business_date:
            all_count_query = all_count_query.where(
                or_(
                    *[
                        and_(
                            RegisterEvent.store_id == store_id,
                            RegisterEvent.business_date == day,
                        )
                        for store_id, day in pending_count_days
                    ]
                )
            )
        stored_count_events = (
            (
                await db.execute(
                    all_count_query.order_by(RegisterEvent.event_time, RegisterEvent.id)
                )
            )
            .scalars()
            .all()
        )
        events_by_id = {event.id: event for event in events}
        events_by_id.update({event.id: event for event in stored_count_events})
        events = sorted(events_by_id.values(), key=lambda event: (event.event_time, event.id))

    count_event_keys = {
        (event.event_type, event.store_id, event.business_date)
        for event in events
        if event.event_type in count_event_types
    }
    count_findings: dict[str, list[RegisterEventRule]] = {}
    if count_event_keys:
        active_by_day: dict[tuple[str, str, str], list[RegisterEventRule]] = {}
        trait_scoped_stores = {
            store_id
            for _event_type, store_id, _day in count_event_keys
            if any(rule.location_traits for rule in rules)
        }
        traits_by_store = {}
        for store_id in trait_scoped_stores:
            try:
                traits_by_store[store_id] = await store_location_traits(db, store_id)
            except ValueError:
                traits_by_store[store_id] = set()
        for event_type, store_id, day in count_event_keys:
            applicable = [
                rule
                for rule in rules
                if rule.event_type == event_type
                if (rule.start_date is None or rule.start_date <= day)
                and (rule.end_date is None or rule.end_date >= day)
                and (
                    not rule.location_traits
                    or bool(set(rule.location_traits) & traits_by_store.get(store_id, set()))
                )
            ]
            active_by_day[(event_type, store_id, day)] = applicable

        flagged_scopes: set[tuple[str, str, str, str, str | None]] = set()
        for event in events:
            if event.event_type not in count_event_types:
                continue
            for rule in active_by_day.get((event.event_type, event.store_id, event.business_date), ()):
                if event.audit_rule_id != rule.id and event.audit_code != rule.error_code:
                    continue
                dimension = {
                    "Store": None,
                    "Register": event.register_id,
                    "Cashier": event.cashier_id,
                }[rule.balance_level]
                if rule.balance_level == "Store" or dimension:
                    flagged_scopes.add(
                        (
                            event.event_type,
                            event.store_id,
                            event.business_date,
                            rule.balance_level,
                            dimension,
                        )
                    )

        def breaches(observed: int, rule: RegisterEventRule) -> bool:
            return {
                "GT": observed > rule.threshold,
                "GTE": observed >= rule.threshold,
            }[rule.comparison]

        observed_counts: Counter = Counter()
        for event in events:
            if event.event_type not in count_event_types:
                continue
            for rule in active_by_day.get((event.event_type, event.store_id, event.business_date), ()):
                dimension = {
                    "Store": None,
                    "Register": event.register_id,
                    "Cashier": event.cashier_id,
                }[rule.balance_level]
                if rule.balance_level != "Store" and not dimension:
                    continue
                scope = (
                    event.event_type,
                    event.store_id,
                    event.business_date,
                    rule.balance_level,
                    dimension,
                )
                count_key = (*scope, rule.id)
                observed_counts[count_key] += 1
                if scope in flagged_scopes:
                    continue
                count = observed_counts[count_key]
                if breaches(count, rule):
                    count_findings.setdefault(event.id, []).append(rule)
                    flagged_scopes.add(scope)

    for event in events:
        code = None
        amount = event.amount or Decimal("0")
        if event.event_type == standard.POST_VOID:
            # As in Oracle, a post void cancels a named earlier transaction: one that names
            # none, or whose original is not on file, is an audit error.
            if not event.original_transaction_number or not await original_is_on_file(db, event):
                code = "VOID_NO_ORIG"
            # Checked once: a voided sale is never selected for export after its post void is on file.
            elif not event.audited:
                exported = await exported_original_amount(db, event)
                if exported is not None:
                    code, amount = "PVOID_AFTER_EXPORT", exported
        elif event.event_type in (standard.PAID_IN, standard.PAID_OUT) and not event.reason_code:
            code = "PAIDOUT_REASON_REQ"
        if code:
            event.audit_code = code
            add(
                code,
                event.store_id,
                event.business_date,
                amount,
                event.currency,
            )
        event_rules = count_findings.get(event.id, [])
        if event_rules:
            # Keep a missing-original event code intact. The independent count finding
            # carries its rule identity through the Store Day exception record.
            if event.audit_code is None:
                event.audit_code = event_rules[0].error_code
                event.audit_rule_id = event_rules[0].id
                event.audit_rule_name = event_rules[0].name
            for event_rule in event_rules:
                add(
                    event_rule.error_code,
                    event.store_id,
                    event.business_date,
                    Decimal("0"),
                    event.currency,
                    event_rule.id,
                    event_rule.name,
                )
        event.audited = True
    await db.flush()
