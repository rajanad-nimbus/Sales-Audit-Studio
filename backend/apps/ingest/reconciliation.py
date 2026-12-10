"""Deterministic transaction matching and sales audit control evaluation."""

import json
import logging
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from integrations.ontology import ontology
from integrations.ontology.nimbus import audit, sla_due
from model_base import utcnow
from sqlalchemy import func, or_, select, text, tuple_

from apps.cases.identifiers import generate_case_number
from apps.cases.models import (
    Case,
    ExceptionTransaction,
    Recommendation,
)
from apps.cases.models import (
    Exception as DBException,
)
from apps.corrections.effects import effective_amounts
from apps.corrections.models import TransactionAdjustment
from apps.ingest.audit_rules import (
    reaudit_returns_linked_to_sales,
    run_configured_transaction_rules,
    run_detail_rules,
)
from apps.ingest.common import (
    LINEAGE,
    RECONCILIATION_LOCK_KEY,
    ReconciliationCapacityError,
)
from apps.ingest.limits import MAX_RECONCILIATION_TRANSACTIONS
from apps.ingest.manifests import validate_business_date
from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.ingest.register_events import run_register_event_rules
from apps.ingest.sequence import run_sequence_rules
from apps.ingest.shopify.day_controls import run_shopify_day_controls
from apps.ingest.transaction_counts import run_transaction_count_rules
from apps.store_days.freshness import lock_store_day_identities
from apps.system.options import duplicate_missing_transaction_checks_enabled
from apps.totals.models import SalesAuditErrorDefinition
from apps.transactions import detail as transaction_detail
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionTender,
)
from apps.transactions.scope import post_voided

logger = logging.getLogger(__name__)


async def lock_reconciliation(db) -> None:
    """Serialize reconciliation runs, including manifest-only scopes with no row locks."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": RECONCILIATION_LOCK_KEY}
        )


async def record_failed_run(
    db,
    *,
    operation: str,
    date_kind: str,
    run_date: str,
    store_ids: set[str] | None,
    error: Exception,
) -> None:
    """Persist a failed attempt after releasing the reconciliation transaction."""
    await db.rollback()
    run_id = str(uuid.uuid4())
    event_type = (
        "BANK_SETTLEMENT_RECONCILIATION_FAILED"
        if operation == "bank-settlement"
        else "RECONCILIATION_RUN_FAILED"
    )
    try:
        audit(
            db,
            event_type,
            None,
            "ReconciliationRun",
            run_id,
            f"{operation.replace('-', ' ').capitalize()} reconciliation failed for {run_date} ({type(error).__name__})",
            actor="reconciliation-engine",
            after={
                date_kind: run_date,
                "store_ids": sorted(store_ids) if store_ids is not None else None,
                "status": "Failed",
                "error_type": type(error).__name__,
            },
        )
        await db.commit()
    except Exception:
        logger.exception("Could not persist failed reconciliation audit event")
        await db.rollback()


async def active_reconciliation_policy(db) -> ReconciliationPolicy | None:
    return (
        await db.execute(
            select(ReconciliationPolicy)
            .where(ReconciliationPolicy.active.is_(True))
            .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


_ACTIVE_POLICY = object()


async def reconcile(
    db,
    business_date: str | None = None,
    *,
    store_ids: set[str] | None = None,
    store_day_lock: bool = False,
    policy=_ACTIVE_POLICY,
) -> dict:
    """Reconcile unmatched transactions and raise findings as cases.

    By default the whole run holds the global reconciliation lock. An audit job instead passes
    ``store_day_lock=True`` for one date and explicit stores, holding only those Store Days'
    locks, and the policy it read at its start.
    """
    if business_date is not None:
        validate_business_date(business_date)
    if store_day_lock:
        if business_date is None or store_ids is None:
            raise ValueError("A store-day locked reconciliation needs a date and explicit stores")
        await lock_store_day_identities(db, {(store, business_date) for store in store_ids})
    else:
        await lock_reconciliation(db)
    q = select(CanonicalTransaction).where(
        CanonicalTransaction.reconciliation_status == "Unmatched",
        ~post_voided(),
    )
    if business_date:
        q = q.where(CanonicalTransaction.business_date == business_date)
    if store_ids is not None:
        q = q.where(CanonicalTransaction.store_id.in_(store_ids))
    q = (
        q.order_by(CanonicalTransaction.id)
        .limit(MAX_RECONCILIATION_TRANSACTIONS + 1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    txns = (await db.execute(q)).scalars().all()
    if len(txns) > MAX_RECONCILIATION_TRANSACTIONS:
        scope = f" for {business_date}" if business_date else " across all business dates"
        raise ReconciliationCapacityError(
            f"Reconciliation{scope} exceeds the {MAX_RECONCILIATION_TRANSACTIONS:,}-transaction limit; "
            "resolve a smaller date scope or reduce the unmatched backlog."
        )
    lineage_sources = {lineage: source for source, lineage in LINEAGE.items()}
    transactions_by_source = dict(
        sorted(Counter(lineage_sources.get(txn.source_lineage, "Unknown") for txn in txns).items())
    )
    if policy is _ACTIVE_POLICY:
        policy = await active_reconciliation_policy(db)
    amount_tolerance = policy.amount_tolerance if policy else Decimal("0")
    tolerance_currency = policy.amount_tolerance_currency if policy else "USD"
    integrity_checks_enabled = await duplicate_missing_transaction_checks_enabled(db)
    findings, matched, duplicate_transaction_ids = await match_processor_transactions(
        db,
        txns,
        amount_tolerance,
        tolerance_currency,
        policy.settlement_day_tolerance if policy else 0,
        policy.duplicate_lookback_days if policy else 0,
        integrity_checks_enabled,
    )

    def add(
        etype,
        store,
        bdate,
        amount,
        currency,
        detection_rule_id=None,
        detection_rule_name=None,
    ):
        finding = (etype, store, bdate, amount, [], currency)
        findings.append(
            (*finding, detection_rule_id, detection_rule_name) if detection_rule_id else finding
        )

    def add_control_finding(etype, store, bdate, amount, currency, control_source):
        findings.append((etype, store, bdate, amount, [], currency, None, None, control_source))

    def flag(
        etype,
        amount,
        *group,
        detection_rule_id=None,
        detection_rule_name=None,
        store_id=None,
        business_date=None,
        currency=None,
    ):
        if group:
            store_id = group[0].store_id
            business_date = group[0].business_date
            currency = group[0].currency
        finding = (etype, store_id, business_date, amount, [t.id for t in group], currency)
        findings.append(
            (*finding, detection_rule_id, detection_rule_name) if detection_rule_id else finding
        )
        for t in group:
            t.reconciliation_status, t.disposition = "Exception", "Awaiting"

    await reconcile_shopify(db, txns, flag)
    defer_return_reaudit = None
    if store_day_lock:
        from apps.jobs.store_day_jobs import enqueue_return_reaudit

        async def defer_return_reaudit(store_id, day, transaction_ids):
            await enqueue_return_reaudit(db, store_id, day, transaction_ids)

    await run_transaction_audit(
        db,
        txns,
        flag,
        business_date=business_date,
        store_ids=store_ids,
        defer_return_reaudit=defer_return_reaudit,
    )
    await run_transaction_count_rules(
        db,
        add,
        business_date=business_date,
        store_ids=store_ids,
        candidate_scopes={(txn.store_id, txn.business_date) for txn in txns},
    )
    await run_register_event_rules(db, add, business_date, store_ids)
    if integrity_checks_enabled:
        await run_sequence_rules(db, add, business_date, store_ids)
    await run_controls(
        db,
        business_date,
        add,
        policy,
        store_ids=store_ids,
        duplicate_transaction_ids=duplicate_transaction_ids,
        source_system_finding=add_control_finding,
    )
    await run_shopify_day_controls(db, business_date, add, policy, store_ids=store_ids)
    await run_settlement_controls(db, txns, add, amount_tolerance, tolerance_currency)

    counts, cases = await create_reconciliation_cases(db, findings)
    result = {
        "transactions_examined": len(txns),
        "unmatched_transactions_by_source": transactions_by_source,
        "matched_pairs": matched,
        "exceptions": dict(counts),
        "cases_created": cases,
    }
    run_id = str(uuid.uuid4())
    audit(
        db,
        "RECONCILIATION_RUN_COMPLETED",
        None,
        "ReconciliationRun",
        run_id,
        f"Source and sales reconciliation completed: {len(txns)} transaction(s), "
        f"{matched} matched pair(s), {cases} case(s) created",
        actor="reconciliation-engine",
        after={
            "business_date": business_date,
            "store_ids": sorted(store_ids) if store_ids is not None else None,
            **result,
        },
    )
    return result


async def reconcile_bank_settlements(
    db,
    settlement_date: str,
    *,
    store_ids: set[str] | None = None,
    store_day_lock: bool = False,
) -> dict:
    """Reconcile bank evidence for one settlement date without rerunning the sales audit.

    By default the run holds the global reconciliation lock. A bank-settlement job instead
    passes ``store_day_lock=True`` with explicit stores: it takes no global lock, and the Store
    Day locks taken when its cases are created keep it from racing that day's audit.
    """
    validate_business_date(settlement_date)
    if store_day_lock:
        if store_ids is None:
            raise ValueError("A store-day locked bank reconciliation needs explicit stores")
    else:
        await lock_reconciliation(db)
    policy = (
        await db.execute(
            select(ReconciliationPolicy)
            .where(ReconciliationPolicy.active.is_(True))
            .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    amount_tolerance = policy.amount_tolerance if policy else Decimal("0")
    tolerance_currency = policy.amount_tolerance_currency if policy else "USD"
    findings = []

    def add(exception_type, store, business_date, amount, currency):
        findings.append((exception_type, store, business_date, amount, [], currency))

    result = await run_bank_settlement_controls(
        db,
        settlement_date,
        store_ids,
        add,
        amount_tolerance,
        tolerance_currency,
    )
    exceptions, cases_created = await create_reconciliation_cases(db, findings)
    result = {
        "settlement_date": settlement_date,
        **result,
        "exceptions": dict(exceptions),
        "cases_created": cases_created,
    }
    run_id = str(uuid.uuid4())
    audit(
        db,
        "BANK_SETTLEMENT_RECONCILIATION_COMPLETED",
        None,
        "ReconciliationRun",
        run_id,
        f"Bank settlement reconciliation completed for {settlement_date}: "
        f"{result['bank_records_examined']} bank record(s), "
        f"{result['processor_settlements_examined']} processor settlement(s), "
        f"{cases_created} case(s) created",
        actor="reconciliation-engine",
        after={
            "settlement_date": settlement_date,
            "store_ids": sorted(store_ids) if store_ids is not None else None,
            **result,
        },
    )
    return result


async def match_processor_transactions(
    db,
    transactions,
    amount_tolerance,
    tolerance_currency,
    settlement_day_tolerance,
    duplicate_lookback_days=0,
    integrity_checks_enabled=True,
):
    """Match POS, OMS, and Shopify payment transactions to processor activity."""
    amounts = await effective_amounts(db, transactions)
    shopify_store_ids = sorted(
        {t.store_id for t in transactions if t.source_lineage == LINEAGE["Shopify"]}
    )
    adjusted_revision_rows = (
        (
            await db.execute(
                select(
                    TransactionAdjustment.transaction_id,
                    SourceRecord.payload,
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.payment_reference,
                )
                .join(SourceRecord, SourceRecord.id == TransactionAdjustment.source_record_id)
                .join(
                    CanonicalTransaction,
                    CanonicalTransaction.id == TransactionAdjustment.transaction_id,
                )
                .where(
                    TransactionAdjustment.status == "Approved",
                    TransactionAdjustment.source_record_id.is_not(None),
                    CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                    CanonicalTransaction.transaction_type == "Order",
                    CanonicalTransaction.store_id.in_(shopify_store_ids),
                    SourceRecord.source_system == "Shopify",
                    SourceRecord.status == "Quarantined",
                )
            )
        ).all()
        if shopify_store_ids
        else []
    )
    adjusted_transaction_ids = {row[0] for row in adjusted_revision_rows}
    cancelled_order_references = {
        (store_id, currency, payment_reference)
        for transaction_id, payload, store_id, currency, payment_reference in adjusted_revision_rows
        if _shopify_revision_is_cancelled(payload) and payment_reference
    }
    sales_transactions = sorted(
        (
            transaction
            for transaction in transactions
            if transaction.source_lineage in (LINEAGE["POS"], LINEAGE["OMS"])
            or (
                transaction.source_lineage == LINEAGE["Shopify"]
                and (
                    transaction.transaction_type == "Order"
                    and transaction.id in adjusted_transaction_ids
                    or transaction.transaction_type == "Refund"
                    and (
                        transaction.store_id,
                        transaction.currency,
                        transaction.payment_reference,
                    )
                    in cancelled_order_references
                )
            )
        ),
        key=lambda t: t.event_timestamp,
    )
    pos_and_oms_sales = [
        t
        for t in sales_transactions
        if t.source_lineage in (LINEAGE["POS"], LINEAGE["OMS"]) and t.transaction_type == "Sale"
    ]
    processors = [t for t in transactions if t.source_lineage == LINEAGE["Processor"]]
    tenders = await load_tenders(db, sales_transactions)
    processor_index = defaultdict(list)
    for processor in processors:
        if processor.payment_reference:
            key = (
                processor.store_id,
                processor.currency,
                processor.payment_reference,
                processor.transaction_type,
            )
            processor_index[key].append(processor)

    findings, matched, used_processors = [], 0, set()

    def flag(exception_type, amount, *group):
        findings.append(
            (
                exception_type,
                group[0].store_id,
                group[0].business_date,
                amount,
                [transaction.id for transaction in group],
                group[0].currency,
            )
        )
        for transaction in group:
            transaction.reconciliation_status, transaction.disposition = "Exception", "Awaiting"

    duplicate_sales = (
        flag_duplicate_sales(pos_and_oms_sales, amounts, flag)
        if integrity_checks_enabled
        else set()
    )
    if integrity_checks_enabled:
        prior_same_day_keys = await find_same_day_duplicate_keys(db, pos_and_oms_sales)
        for transaction in pos_and_oms_sales:
            key = duplicate_transaction_key(transaction)
            if (
                key is not None
                and key in prior_same_day_keys
                and transaction.id not in duplicate_sales
            ):
                flag("DUPLICATE_SALES", abs(amounts[transaction.id]), transaction)
                duplicate_sales.add(transaction.id)
    if integrity_checks_enabled and duplicate_lookback_days:
        historical_duplicates = await find_historical_duplicate_sales(
            db, pos_and_oms_sales, amounts, duplicate_lookback_days
        )
        for transaction, prior in historical_duplicates:
            if transaction.id in duplicate_sales:
                continue
            findings.append(
                (
                    "DUPLICATE_SALES",
                    transaction.store_id,
                    transaction.business_date,
                    abs(amounts[transaction.id]),
                    [transaction.id, prior.id],
                    transaction.currency,
                )
            )
            transaction.reconciliation_status, transaction.disposition = "Exception", "Awaiting"
            duplicate_sales.add(transaction.id)

    for transaction in sales_transactions:
        if transaction.id in duplicate_sales:
            continue
        outcome = match_transaction_to_processor(
            transaction,
            amounts,
            tenders,
            processor_index,
            used_processors,
            flag,
            amount_tolerance,
            tolerance_currency,
            settlement_day_tolerance,
        )
        if outcome is not None:
            matched += 1
            processor, expected_card_amount, difference = outcome
            if difference:
                audit(
                    db,
                    "CARD_TOLERANCE_MATCHED",
                    None,
                    "CanonicalTransaction",
                    transaction.id,
                    "Card processor amount difference accepted within configured tolerance",
                    actor="reconciliation-engine",
                    after={
                        "sales_transaction_id": transaction.id,
                        "sales_source_lineage": transaction.source_lineage,
                        "processor_transaction_id": processor.id,
                        "currency": transaction.currency,
                        "expected_card_amount": str(expected_card_amount),
                        "processor_amount": str(amounts[processor.id]),
                        "difference": str(difference),
                        "tolerance": str(
                            amount_tolerance
                            if transaction.currency == tolerance_currency
                            else Decimal("0")
                        ),
                        "tolerance_currency": tolerance_currency,
                    },
                )

    for processor in processors:
        if processor.id not in used_processors:
            flag("ORPHAN_PAYMENT", abs(amounts[processor.id]), processor)
    return findings, matched, duplicate_sales


def flag_duplicate_sales(pos_transactions, amounts, flag):
    """Mark repeat same-source POS/OMS sales and return the duplicate transaction IDs."""
    seen, duplicates = set(), set()
    for transaction in pos_transactions:
        if transaction.transaction_type != "Sale":
            continue
        if transaction.transaction_number:
            key = duplicate_transaction_key(transaction)
        elif transaction.payment_reference:
            key = (
                "payment_reference",
                transaction.source_lineage,
                transaction.store_id,
                transaction.business_date,
                transaction.register_id,
                transaction.currency,
                amounts[transaction.id],
                transaction.payment_reference,
            )
        else:
            continue
        if key in seen:
            duplicates.add(transaction.id)
            flag("DUPLICATE_SALES", abs(amounts[transaction.id]), transaction)
        seen.add(key)
    return duplicates


def duplicate_transaction_key(transaction):
    """Source-local transaction identity for one store day and register."""
    if not transaction.transaction_number:
        return None
    return (
        transaction.source_lineage,
        transaction.store_id,
        transaction.business_date,
        transaction.register_id or "",
        transaction.transaction_number,
    )


async def find_same_day_duplicate_keys(db, transactions):
    """Find current POS/OMS sale identities already stored, including previously reconciled rows."""
    keys = sorted(
        {key for transaction in transactions if (key := duplicate_transaction_key(transaction))}
    )
    if not keys:
        return set()
    current_ids = {transaction.id for transaction in transactions}
    found = set()
    for offset in range(0, len(keys), 100):
        query = (
            select(
                CanonicalTransaction.id,
                CanonicalTransaction.source_lineage,
                CanonicalTransaction.store_id,
                CanonicalTransaction.business_date,
                CanonicalTransaction.register_id,
                CanonicalTransaction.transaction_number,
            )
            .where(
                CanonicalTransaction.transaction_type == "Sale",
                CanonicalTransaction.source_lineage.in_((LINEAGE["POS"], LINEAGE["OMS"])),
                CanonicalTransaction.disposition != "Deleted",
                ~post_voided(),
                tuple_(
                    CanonicalTransaction.source_lineage,
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.business_date,
                    func.coalesce(CanonicalTransaction.register_id, ""),
                    CanonicalTransaction.transaction_number,
                ).in_(keys[offset : offset + 100]),
            )
            .limit(10_001)
        )
        rows = (await db.execute(query)).all()
        if len(rows) > 10_000:
            raise ReconciliationCapacityError(
                "Same-day duplicate lookup exceeds 10,000 matching sales; narrow the reconciliation scope."
            )
        found.update(
            (lineage, store, business_date, register or "", number)
            for row_id, lineage, store, business_date, register, number in rows
            if row_id not in current_ids
        )
    return found


async def find_historical_duplicate_sales(db, pos_transactions, amounts, lookback_days):
    """Find POS or OMS sale identities repeated earlier within the same source lineage."""
    current_sales = [
        transaction
        for transaction in pos_transactions
        if transaction.transaction_type == "Sale"
        and (transaction.transaction_number or transaction.payment_reference)
    ]
    if not current_sales:
        return []

    current_dates = [date.fromisoformat(transaction.business_date) for transaction in current_sales]
    earliest = min(current_dates)
    latest = max(current_dates)
    start_date = (earliest - timedelta(days=lookback_days)).isoformat()
    end_date = latest.isoformat()
    candidates_by_id = {}
    for offset in range(0, len(current_sales), 200):
        batch = current_sales[offset : offset + 200]
        references = {
            transaction.payment_reference for transaction in batch if transaction.payment_reference
        }
        numbers = {
            transaction.transaction_number
            for transaction in batch
            if transaction.transaction_number
        }
        identities = []
        if references:
            identities.append(CanonicalTransaction.payment_reference.in_(references))
        if numbers:
            identities.append(CanonicalTransaction.transaction_number.in_(numbers))
        if not identities:
            continue
        query = (
            select(CanonicalTransaction)
            .where(
                CanonicalTransaction.source_lineage.in_((LINEAGE["POS"], LINEAGE["OMS"])),
                CanonicalTransaction.transaction_type == "Sale",
                or_(*identities),
                CanonicalTransaction.disposition != "Deleted",
                ~post_voided(),
                CanonicalTransaction.business_date >= start_date,
                CanonicalTransaction.business_date < end_date,
            )
            .order_by(CanonicalTransaction.business_date.desc(), CanonicalTransaction.id)
            .limit(MAX_RECONCILIATION_TRANSACTIONS - len(candidates_by_id) + 1)
        )
        candidates_by_id.update(
            {candidate.id: candidate for candidate in (await db.execute(query)).scalars().all()}
        )
        if len(candidates_by_id) > MAX_RECONCILIATION_TRANSACTIONS:
            raise ReconciliationCapacityError(
                "Historical duplicate search exceeds the 50,000-transaction limit; "
                "reduce the lookback window or narrow the reconciliation scope."
            )

    candidates = list(candidates_by_id.values())
    if not candidates:
        return []
    candidate_amounts = await effective_amounts(db, candidates)

    indexed = defaultdict(list)
    for candidate in candidates:
        for key in historical_duplicate_keys(candidate, candidate_amounts[candidate.id]):
            indexed[key].append(candidate)

    duplicates = []
    for transaction in current_sales:
        current_date = date.fromisoformat(transaction.business_date)
        keys = historical_duplicate_keys(transaction, amounts[transaction.id])
        if not keys:
            continue
        prior = next(
            (
                candidate
                for key in keys
                for candidate in indexed.get(key, [])
                if 0
                < (current_date - date.fromisoformat(candidate.business_date)).days
                <= lookback_days
            ),
            None,
        )
        if prior is not None:
            duplicates.append((transaction, prior))
    return duplicates


def historical_duplicate_keys(transaction, amount):
    """Return source-local transaction-number and exact-reference identities when available."""
    base = (
        transaction.source_lineage,
        transaction.store_id,
        transaction.register_id or "",
        transaction.currency,
        amount,
    )
    keys = []
    if transaction.transaction_number:
        keys.append(("transaction_number", *base, transaction.transaction_number))
    if transaction.payment_reference:
        keys.append(("payment_reference", *base, transaction.payment_reference))
    return keys


async def load_tenders(db, transactions):
    """Load tenders in bounded batches for POS and OMS transactions."""
    tenders = defaultdict(list)
    transaction_ids = [transaction.id for transaction in transactions]
    for offset in range(0, len(transaction_ids), 500):
        query = select(TransactionTender).where(
            TransactionTender.transaction_id.in_(transaction_ids[offset : offset + 500])
        )
        for tender in (await db.execute(query)).scalars().all():
            tenders[tender.transaction_id].append(
                {"tender_type": tender.tender_type, "amount": tender.amount}
            )
    return tenders


def match_transaction_to_processor(
    transaction,
    amounts,
    tenders,
    processor_index,
    used_processors,
    flag,
    amount_tolerance,
    tolerance_currency,
    settlement_day_tolerance,
):
    """Match one POS or OMS transaction and return one when a counterpart is accepted."""
    transaction_tenders = tenders.get(transaction.id, [])
    expected = transaction_detail.card_amount(transaction_tenders, amounts[transaction.id])
    if transaction_tenders and expected == 0:
        transaction.reconciliation_status, transaction.disposition = "Matched", "Closed"
        return (None, expected, Decimal("0"))

    expected_type = "Capture" if transaction.transaction_type in {"Sale", "Order"} else "Refund"
    key = (transaction.store_id, transaction.currency, transaction.payment_reference, expected_type)
    candidates = processor_index.get(key, []) if transaction.payment_reference else []
    if transaction.source_lineage == LINEAGE["Shopify"] and len(candidates) > 1:
        tolerance = amount_tolerance if transaction.currency == tolerance_currency else Decimal("0")
        exact_candidates = [
            candidate
            for candidate in candidates
            if abs(amounts[candidate.id] - expected) <= tolerance
        ]
        candidates = exact_candidates if len(exact_candidates) == 1 else []
    if len(candidates) != 1:
        if transaction.source_lineage == LINEAGE["Shopify"]:
            # Shopify order/refund controls own unmatched Shopify findings. The
            # processor matcher only supplements an approved revision re-audit.
            return None
        exception_type = (
            "MISSING_REFUND" if transaction.transaction_type == "Return" else "UNMATCHED_SALE"
        )
        flag(exception_type, abs(amounts[transaction.id]), transaction)
        return None

    processor = candidates.pop()
    used_processors.add(processor.id)
    tolerance = amount_tolerance if transaction.currency == tolerance_currency else Decimal("0")
    if abs(amounts[processor.id] - expected) > tolerance:
        flag("AMOUNT_MISMATCH", abs(amounts[processor.id] - expected), transaction, processor)
        return None
    settlement_delay = (
        datetime.fromisoformat(processor.settlement_date).date()
        - datetime.fromisoformat(transaction.business_date).date()
    ).days
    if settlement_delay > settlement_day_tolerance:
        flag("TIMING_DIFFERENCE", abs(amounts[transaction.id]), transaction, processor)
        return None
    for matched_transaction in (transaction, processor):
        matched_transaction.reconciliation_status, matched_transaction.disposition = (
            "Matched",
            "Closed",
        )
    return processor, expected, amounts[processor.id] - expected


def _shopify_revision_is_cancelled(payload: str) -> bool:
    try:
        revision = json.loads(payload)
    except (TypeError, ValueError):
        return False
    return isinstance(revision, dict) and bool(revision.get("cancelled_at"))


async def error_definition(db, exception_type: str) -> dict:
    """The built-in definition, else one built from the error code table (codes a rule can raise)."""
    definition = ontology.get(exception_type)
    if definition is not None:
        return definition
    row = await db.get(SalesAuditErrorDefinition, exception_type)
    if row is None:
        raise ValueError(f"No definition for audit error code {exception_type}")
    return {
        "label": row.short_description,
        "family": row.form or "Transaction Audit",
        "exposure": "zero",
        "evidence": ontology.DEFAULT_EVIDENCE,
        "known_causes": [],
    }


async def create_reconciliation_cases(db, findings: list[tuple]) -> tuple[dict, int]:
    """Group findings and persist their cases, exceptions, and audit events."""
    groups = defaultdict(list)
    for finding in findings:
        detection_rule_id = finding[6] if len(finding) > 6 else None
        detection_rule_name = finding[7] if len(finding) > 7 else None
        source_system = finding[8] if len(finding) > 8 else None
        groups[
            (
                finding[0],
                finding[1],
                finding[2],
                finding[5],
                detection_rule_id,
                detection_rule_name,
                source_system,
            )
        ].append(finding)

    counts, cases = defaultdict(int), 0
    # Finding or creating a case is check-then-insert, so hold each Store Day's lock first.
    await lock_store_day_identities(
        db,
        {
            (store, business_date[:10])
            for _, store, business_date, *_ in groups
            if isinstance(store, str) and isinstance(business_date, str)
        },
    )
    for (
        exception_type,
        store,
        business_date,
        currency,
        detection_rule_id,
        detection_rule_name,
        source_system,
    ), items in groups.items():
        await db.flush()
        definition = await error_definition(db, exception_type)
        amount = sum((item[3] for item in items), Decimal("0"))
        exposure = Decimal("0") if definition["exposure"] == "zero" else amount
        priority = "Critical" if amount > 3000 else "High" if amount > 1000 else "Normal"
        rule_id = detection_rule_id or f"RECON-{exception_type}"
        rule_name_filter = (
            DBException.detection_rule_name.is_(None)
            if detection_rule_name is None
            else DBException.detection_rule_name == detection_rule_name
        )
        case_query = (
            select(Case)
            .where(
                Case.id.in_(
                    select(DBException.case_id).where(
                        DBException.exception_type == exception_type,
                        DBException.detection_rule_id == rule_id,
                        rule_name_filter,
                    )
                )
            )
            .where(
                Case.status == "Open",
                Case.business_date == business_date[:10],
                Case.store_id == store,
                Case.currency == currency,
            )
            .order_by(Case.created_at, Case.id)
            .limit(1)
        )
        await db.flush()
        existing = await db.execute(case_query)
        case = existing.scalars().first()
        is_new_case = case is None
        case_id = str(uuid.uuid4()) if is_new_case else case.id
        if is_new_case:
            case = Case(
                id=case_id,
                case_number=generate_case_number(business_date),
                status="Open",
                case_type=definition["label"],
                business_date=business_date,
                store_id=store,
                currency=currency,
                total_exception_amount=amount,
                total_exposure=exposure,
                investigation_status="Pending",
                evidence_completeness=0,
                priority=priority,
                sla_due_at=(
                    utcnow() + timedelta(hours=24)
                    if exception_type == "MISSING_REFUND"
                    else sla_due(priority)
                ),
            )
            db.add(case)
            await db.flush()
            await db.refresh(case)
        transaction_ids = sorted({transaction_id for item in items for transaction_id in item[4]})
        existing_exception = None
        if not is_new_case:
            # A rerun finds the same variance again. Update the exception already open for this
            # case and rule instead of adding a copy, and leave the case alone when nothing changed.
            existing_exception = (
                await db.execute(
                    select(DBException)
                    .where(
                        DBException.case_id == case_id,
                        DBException.exception_type == exception_type,
                        DBException.detection_rule_id == rule_id,
                        rule_name_filter,
                        DBException.status.not_in(("Overridden", "Closed", "Resolved")),
                    )
                    .order_by(DBException.created_at, DBException.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
        linked: set[str] = set()
        if existing_exception is not None:
            linked = set(
                (
                    await db.execute(
                        select(ExceptionTransaction.transaction_id).where(
                            ExceptionTransaction.exception_id == existing_exception.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not set(transaction_ids) <= linked:
                # New transactions joined the case: they get their own exception.
                existing_exception, linked = None, set()
            elif (
                existing_exception.exception_amount == amount
                and existing_exception.estimated_exposure == exposure
            ):
                counts[exception_type] += len(items)
                continue
        if not is_new_case:
            amount_changed = (
                case.total_exception_amount != amount or case.total_exposure != exposure
            )
            case.total_exception_amount = amount
            case.total_exposure = exposure
            case.priority = priority
            case.investigation_status = "Pending"
            case.evidence_completeness = 0
            case.amount_needs_review = case.amount_needs_review or (
                (amount_changed or existing_exception is None)
                and exception_type != "CONNECTOR_TIMEOUT"
            )
            recommendations = (
                (
                    await db.execute(
                        select(Recommendation).where(
                            Recommendation.case_id == case_id,
                            Recommendation.status == "Proposed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for recommendation in recommendations:
                recommendation.status = "Needs Review"
        if existing_exception is not None:
            existing_exception.exception_amount = amount
            existing_exception.estimated_exposure = exposure
            existing_exception.severity = "High" if amount > 1000 else "Medium"
            existing_exception.close_impact = "Yes" if amount else "No"
            exception_id = existing_exception.id
        else:
            exception_id = str(uuid.uuid4())
            db.add(
                DBException(
                    id=exception_id,
                    case_id=case_id,
                    exception_type=exception_type,
                    exception_family=definition["family"],
                    source_system=source_system
                    or ("Configured Rule" if detection_rule_id else "Reconciliation"),
                    detection_origin=(
                        "Connector"
                        if source_system
                        else "Configured Rule"
                        if detection_rule_id
                        else "Reconciliation"
                    ),
                    detection_rule_id=rule_id,
                    detection_rule_name=detection_rule_name,
                    exception_amount=amount,
                    estimated_exposure=exposure,
                    severity="High" if amount > 1000 else "Medium",
                    confidence="High",
                    close_impact="Yes" if amount else "No",
                )
            )
        db.add_all(
            ExceptionTransaction(exception_id=exception_id, transaction_id=transaction_id)
            for transaction_id in transaction_ids
            if transaction_id not in linked
        )
        # The audit event references the case, and the models have no relationship to order the inserts.
        await db.flush()
        audit(
            db,
            "CASE_CREATED" if is_new_case else "CASE_UPDATED",
            case_id,
            "Case",
            case_id,
            f"Reconciliation {'raised' if is_new_case else 'updated'} {definition['label']} ({len(items)} item(s), {amount})",
            actor=(
                "shopify-scheduler"
                if source_system == "Shopify"
                else "transaction-audit-engine"
                if detection_rule_id
                else "reconciliation-engine"
            ),
            after={
                "transaction_ids": transaction_ids,
                "detection_rule_id": detection_rule_id,
            },
        )
        counts[exception_type] += len(items)
        if is_new_case:
            cases += 1
    return dict(counts), cases


async def run_transaction_audit(
    db,
    txns,
    flag,
    *,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
    defer_return_reaudit=None,
):
    """Per-transaction audit errors from stored detail: out of balance, a manual discount with no reason, and the line rules."""
    all_pos = [
        t for t in txns if t.source_lineage in (LINEAGE["POS"], LINEAGE["OMS"], LINEAGE["Shopify"])
    ]
    # Keep evaluating the transaction after an earlier matching rule flags it. All applicable
    # findings must be recorded on the first audit pass (for example, an unmatched sale and
    # missing tender detail can coexist).
    pos = all_pos
    for t in pos:
        if t.detail_status == "Unbalanced":
            flag("TRAN_OUT_BAL", abs(t.signed_amount), t)
    ids = [t.id for t in pos]
    by_id = {t.id: t for t in pos}
    for i in range(0, len(ids), 500):
        rows = (
            (
                await db.execute(
                    select(TransactionDiscount).where(
                        TransactionDiscount.transaction_id.in_(ids[i : i + 500]),
                        TransactionDiscount.kind == "Manual",
                    )
                )
            )
            .scalars()
            .all()
        )
        for d in rows:
            if not (d.description or "").strip():
                flag("DISC_REASON_REQ", Decimal("0"), by_id[d.transaction_id])
    await run_detail_rules(db, pos, flag)
    await run_configured_transaction_rules(
        db, pos, flag, business_date=business_date, store_ids=store_ids
    )
    own_store_days = None
    if defer_return_reaudit is not None:
        own_store_days = {(store, business_date) for store in store_ids}
    await reaudit_returns_linked_to_sales(
        db, all_pos, flag, own_store_days=own_store_days, defer=defer_return_reaudit
    )


from apps.ingest.controls import (
    accumulate_reconciliation_amounts,
    collect_daily_feed_amounts,
    mark_referenced_bank_deposits,
    reconcile_control_manifest_batch,
    reconcile_daily_feed,
    reconcile_referenced_bank_batches,
    report_referenced_bank_variances,
    run_bank_settlement_controls,
    run_controls,
    run_settlement_controls,
    update_daily_feed_statuses,
)
from apps.ingest.shopify.reconciliation import (
    accumulate_shopify_refund_history,
    close_paid_orders,
    current_shopify_refund_amounts,
    flag_unmatched_shopify_refunds,
    group_shopify_refunds,
    load_earliest_shopify_orders,
    load_shopify_order_context,
    reconcile_shopify,
    reconcile_shopify_refund_group,
    shopify_refund_through_dates,
)

__all__ = [
    "accumulate_reconciliation_amounts",
    "collect_daily_feed_amounts",
    "mark_referenced_bank_deposits",
    "reconcile_control_manifest_batch",
    "reconcile_daily_feed",
    "reconcile_referenced_bank_batches",
    "report_referenced_bank_variances",
    "run_controls",
    "run_settlement_controls",
    "update_daily_feed_statuses",
    "accumulate_shopify_refund_history",
    "close_paid_orders",
    "current_shopify_refund_amounts",
    "flag_unmatched_shopify_refunds",
    "group_shopify_refunds",
    "load_earliest_shopify_orders",
    "load_shopify_order_context",
    "reconcile_shopify",
    "reconcile_shopify_refund_group",
    "shopify_refund_through_dates",
]
