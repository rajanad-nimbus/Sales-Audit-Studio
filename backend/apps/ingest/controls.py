"""Completeness, balancing, and settlement controls for reconciliation."""

import json
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select, tuple_, update

from apps.corrections.effects import effective_amounts
from apps.ingest.common import (
    COMPOSITE_SCOPE_BATCH_SIZE,
    LINEAGE,
    MAX_SETTLEMENT_GROUPS,
    SETTLEMENT_QUERY_PAGE_SIZE,
    ReconciliationCapacityError,
)
from apps.ingest.limits import MAX_RECONCILIATION_TRANSACTIONS
from apps.ingest.manifests import iter_manifests
from apps.transactions.models import CanonicalTransaction
from apps.transactions.scope import counts_in_audit


async def run_controls(
    db,
    business_date,
    add,
    policy=None,
    *,
    store_ids: set[str] | None = None,
    duplicate_transaction_ids: set[str] | None = None,
    source_system_finding=None,
):
    """Compare POS and OMS control manifests to transactions from the same source."""
    for control_source, transaction_source in (("POSControl", "POS"), ("OMSControl", "OMS")):
        totals_by_scope: dict[tuple[str, str, str], tuple[int, Decimal]] = {}
        # Processed manifests remain part of the Store Day declaration. Reconcile the
        # complete scope each time so a later file cannot be compared to the day's
        # transactions as if it were the only declaration.
        async for m in iter_manifests(db, business_date, ("Archived", "Processed"), control_source):
            d = json.loads(m.payload)
            store, bd = d["store_id"], str(d["business_date"])[:10]
            if store_ids is not None and store not in store_ids:
                continue
            if business_date and bd != business_date:
                continue
            key = (store, d.get("currency", "USD"), bd)
            previous = totals_by_scope.get(key, (0, Decimal("0")))
            totals_by_scope[key] = (
                previous[0] + int(d["declared_count"]),
                previous[1] + Decimal(str(d["declared_total"])),
            )
            if len(totals_by_scope) > MAX_SETTLEMENT_GROUPS:
                raise ReconciliationCapacityError(
                    "Control reconciliation exceeds the bounded Store, currency, and date "
                    f"scope limit of {MAX_SETTLEMENT_GROUPS:,}. Narrow the reconciliation scope."
                )
            m.status = "Processed"

        scopes = sorted(totals_by_scope)
        for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
            batch = [
                (
                    None,
                    store,
                    day,
                    currency,
                    totals_by_scope[(store, currency, day)][0],
                    totals_by_scope[(store, currency, day)][1],
                )
                for store, currency, day in scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
            ]
            await reconcile_control_manifest_batch(
                db,
                batch,
                add,
                policy,
                transaction_source=transaction_source,
                duplicate_transaction_ids=duplicate_transaction_ids,
                source_system_finding=source_system_finding,
                control_source=control_source,
            )


async def reconcile_control_manifest_batch(
    db,
    manifests,
    add,
    policy=None,
    *,
    transaction_source="POS",
    duplicate_transaction_ids: set[str] | None = None,
    source_system_finding=None,
    control_source: str | None = None,
):
    """Compare a bounded group of control manifests using grouped counts and paged corrected totals."""
    scopes = sorted(
        {
            (store, currency, business_date)
            for _manifest, store, business_date, currency, _count, _total in manifests
        }
    )
    transaction_counts = {}
    transaction_totals: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)

    for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
        scope_batch = scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
        scope_filter = tuple_(
            CanonicalTransaction.store_id,
            CanonicalTransaction.currency,
            CanonicalTransaction.business_date,
        ).in_(scope_batch)
        count_rows = (
            await db.execute(
                select(
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.business_date,
                    func.count(),
                )
                .where(
                    CanonicalTransaction.source_lineage == LINEAGE[transaction_source],
                    counts_in_audit(),
                    *(
                        [CanonicalTransaction.id.not_in(duplicate_transaction_ids)]
                        if duplicate_transaction_ids
                        else []
                    ),
                    scope_filter,
                )
                .group_by(
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.business_date,
                )
            )
        ).all()
        transaction_counts.update(
            {(store, currency, day): count for store, currency, day, count in count_rows}
        )

        transaction_query = select(CanonicalTransaction).where(
            CanonicalTransaction.source_lineage == LINEAGE[transaction_source],
            counts_in_audit(),
            *(
                [CanonicalTransaction.id.not_in(duplicate_transaction_ids)]
                if duplicate_transaction_ids
                else []
            ),
            scope_filter,
        )
        await accumulate_reconciliation_amounts(
            db,
            transaction_query,
            lambda transaction: (
                transaction.store_id,
                transaction.currency,
                transaction.business_date,
            ),
            transaction_totals,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="control manifest totals",
        )

    for manifest, store, business_date, currency, declared_count, declared_total in manifests:
        key = (store, currency, business_date)
        count = transaction_counts.get(key, 0)
        total = transaction_totals.get(key, Decimal("0"))
        if count < declared_count:
            gap_min, gap_share = (
                (policy.gap_min_count, policy.gap_share) if policy else (10, Decimal("0.1"))
            )
            if declared_count - count >= max(gap_min, declared_count * gap_share):
                emit = source_system_finding or add
                args = (
                    "MISSING_TRAN_BIG_GAP",
                    store,
                    business_date,
                    abs(declared_total - total),
                    currency,
                )
                if source_system_finding:
                    emit(*args, control_source)
                else:
                    emit(*args)
            emit = source_system_finding or add
            args = ("INCOMPLETE_FEED", store, business_date, abs(declared_total - total), currency)
            if source_system_finding:
                emit(*args, control_source)
            else:
                emit(*args)
        elif count != declared_count or total != declared_total:
            emit = source_system_finding or add
            args = (
                "BALANCING_VARIANCE",
                store,
                business_date,
                abs(total - declared_total),
                currency,
            )
            if source_system_finding:
                emit(*args, control_source)
            else:
                emit(*args)
        if manifest is not None:
            manifest.status = "Processed"


async def run_settlement_controls(
    db, txns, add, amount_tolerance=Decimal("0"), tolerance_currency="USD"
):
    """Reconcile Bank deposits against matched Processor settlements."""
    bank = [t for t in txns if t.source_lineage == LINEAGE["Bank"]]
    referenced_banks = [t for t in bank if t.settlement_reference]
    if referenced_banks:
        await reconcile_referenced_bank_batches(
            db, referenced_banks, add, amount_tolerance, tolerance_currency
        )
    feed = [
        txn
        for txn in txns
        if txn.source_lineage == LINEAGE["Bank"] and not txn.settlement_reference
    ]
    if feed:
        await reconcile_daily_feed(
            db,
            feed,
            "Processor",
            "BANK_VARIANCE",
            "MISSING_DEPOSIT",
            add,
            amount_tolerance,
            tolerance_currency,
        )


async def reconcile_referenced_bank_batches(
    db,
    referenced_banks,
    add,
    amount_tolerance,
    tolerance_currency,
    *,
    settlement_scopes=None,
):
    """Compare referenced bank deposits with matched processor settlements."""
    expected, actual = defaultdict(Decimal), defaultdict(Decimal)
    scopes = sorted(
        {(row.store_id, row.currency, row.settlement_date) for row in referenced_banks}
        | set(settlement_scopes or ())
    )
    # Three bind parameters per scope keep these queries below SQLite's traditional limit.
    for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
        scope_batch = scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
        await accumulate_reconciliation_amounts(
            db,
            select(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == LINEAGE["Processor"],
                CanonicalTransaction.reconciliation_status == "Matched",
                tuple_(
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.settlement_date,
                ).in_(scope_batch),
                CanonicalTransaction.settlement_reference.is_not(None),
            ),
            lambda row: (row.store_id, row.currency, row.settlement_date, row.settlement_reference),
            expected,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="processor settlement totals",
        )
        await accumulate_reconciliation_amounts(
            db,
            select(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == LINEAGE["Bank"],
                tuple_(
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.settlement_date,
                ).in_(scope_batch),
                CanonicalTransaction.settlement_reference.is_not(None),
            ),
            lambda row: (
                row.store_id,
                row.currency,
                row.settlement_date,
                row.settlement_reference,
            ),
            actual,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="bank settlement totals",
        )
    report_referenced_bank_variances(expected, actual, add, amount_tolerance, tolerance_currency)
    mark_referenced_bank_deposits(
        referenced_banks, expected, actual, amount_tolerance, tolerance_currency
    )


async def run_bank_settlement_controls(
    db,
    settlement_date,
    store_ids,
    add,
    amount_tolerance=Decimal("0"),
    tolerance_currency="USD",
):
    """Reconcile one bank settlement date independently of POS/GL audit work."""
    bank_rows = await _settlement_rows(
        db, LINEAGE["Bank"], settlement_date, store_ids, date_field="settlement_date"
    )
    referenced_processors = await _settlement_rows(
        db,
        LINEAGE["Processor"],
        settlement_date,
        store_ids,
        date_field="settlement_date",
        matched_only=True,
        referenced_only=True,
    )
    daily_processors = await _settlement_rows(
        db,
        LINEAGE["Processor"],
        settlement_date,
        store_ids,
        date_field="settlement_date",
        matched_only=True,
        unreferenced_only=True,
    )
    referenced_banks = [row for row in bank_rows if row.settlement_reference]
    unreferenced_banks = [row for row in bank_rows if not row.settlement_reference]
    settlement_scopes = {
        (row.store_id, row.currency, settlement_date) for row in referenced_processors
    }
    await reconcile_referenced_bank_batches(
        db,
        referenced_banks,
        add,
        amount_tolerance,
        tolerance_currency,
        settlement_scopes=settlement_scopes,
    )

    expected, actual = defaultdict(Decimal), defaultdict(Decimal)
    scopes = {
        (row.store_id, row.currency, settlement_date)
        for row in (*daily_processors, *unreferenced_banks)
    }
    if scopes:
        scope_filter = tuple_(
            CanonicalTransaction.store_id,
            CanonicalTransaction.currency,
            CanonicalTransaction.settlement_date,
        ).in_(sorted(scopes))
        await accumulate_reconciliation_amounts(
            db,
            select(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == LINEAGE["Processor"],
                CanonicalTransaction.reconciliation_status == "Matched",
                CanonicalTransaction.settlement_reference.is_(None),
                scope_filter,
            ),
            lambda row: (row.store_id, row.currency, row.settlement_date),
            expected,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="daily processor settlement totals",
        )
        await accumulate_reconciliation_amounts(
            db,
            select(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == LINEAGE["Bank"],
                CanonicalTransaction.settlement_reference.is_(None),
                scope_filter,
            ),
            lambda row: (row.store_id, row.currency, row.settlement_date),
            actual,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="daily bank settlement totals",
        )
    status_by_scope = {}
    for scope in expected.keys() | actual.keys():
        expected_amount = expected.get(scope, Decimal("0"))
        bank_amount = actual.get(scope, Decimal("0"))
        tolerance = amount_tolerance if scope[1] == tolerance_currency else Decimal("0")
        if abs(expected_amount - bank_amount) > tolerance:
            add(
                "MISSING_DEPOSIT" if expected_amount and not bank_amount else "BANK_VARIANCE",
                scope[0],
                scope[2],
                abs(expected_amount - bank_amount),
                scope[1],
            )
        status_by_scope[scope] = (
            "Matched" if abs(expected_amount - bank_amount) <= tolerance else "Exception"
        )
    for row in unreferenced_banks:
        status = status_by_scope.get((row.store_id, row.currency, settlement_date))
        if status:
            row.reconciliation_status = status
            row.disposition = "Closed" if status == "Matched" else "Awaiting"
    return {
        "bank_records_examined": len(bank_rows),
        "processor_settlements_examined": len(referenced_processors) + len(daily_processors),
    }


async def _settlement_rows(
    db,
    lineage,
    business_date,
    store_ids,
    *,
    date_field,
    matched_only=False,
    referenced_only=False,
    unreferenced_only=False,
):
    date_column = getattr(CanonicalTransaction, date_field)
    query = select(CanonicalTransaction).where(
        CanonicalTransaction.source_lineage == lineage,
        date_column == business_date,
    )
    if store_ids is not None:
        query = query.where(CanonicalTransaction.store_id.in_(store_ids))
    if matched_only:
        query = query.where(CanonicalTransaction.reconciliation_status == "Matched")
    if referenced_only:
        query = query.where(CanonicalTransaction.settlement_reference.is_not(None))
    if unreferenced_only:
        query = query.where(CanonicalTransaction.settlement_reference.is_(None))
    rows = (
        (
            await db.execute(
                query.order_by(CanonicalTransaction.id)
                .limit(MAX_RECONCILIATION_TRANSACTIONS + 1)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    if len(rows) > MAX_RECONCILIATION_TRANSACTIONS:
        raise ReconciliationCapacityError(
            f"Bank settlement reconciliation exceeds the {MAX_RECONCILIATION_TRANSACTIONS:,}-record limit; "
            "narrow the settlement date or store scope."
        )
    return rows


def report_referenced_bank_variances(expected, actual, add, amount_tolerance, tolerance_currency):
    """Emit one finding per referenced settlement with an out-of-tolerance variance."""
    for key in expected.keys() | actual.keys():
        variance = expected.get(key, Decimal("0")) - actual.get(key, Decimal("0"))
        tolerance = amount_tolerance if key[1] == tolerance_currency else Decimal("0")
        if abs(variance) > tolerance:
            code = "MISSING_DEPOSIT" if key not in actual else "BANK_VARIANCE"
            add(code, key[0], key[2], abs(variance), key[1])


def mark_referenced_bank_deposits(
    referenced_banks, expected, actual, amount_tolerance, tolerance_currency
):
    """Set referenced deposit reconciliation state from its batch comparison."""
    for row in referenced_banks:
        key = (row.store_id, row.currency, row.settlement_date, row.settlement_reference)
        tolerance = amount_tolerance if row.currency == tolerance_currency else Decimal("0")
        balanced = abs(expected.get(key, Decimal("0")) - actual.get(key, Decimal("0"))) <= tolerance
        row.reconciliation_status, row.disposition = (
            ("Matched", "Closed") if balanced else ("Exception", "Awaiting")
        )


async def reconcile_daily_feed(
    db, feed, basis, variance_code, missing_code, add, amount_tolerance, tolerance_currency
):
    """Compare unreferenced bank or ERP totals with matched source transactions."""
    date_field = "settlement_date" if feed[0].source_lineage == LINEAGE["Bank"] else "business_date"
    actual, expected = await collect_daily_feed_amounts(db, feed, basis, date_field)
    feed_lineage = feed[0].source_lineage
    unreferenced_only = all(row.settlement_reference is None for row in feed)
    scope_statuses = {}
    for key in expected.keys() | actual.keys():
        store, currency, reconciliation_date = key
        expected_amount, feed_amount = expected.get(key, Decimal("0")), actual.get(key)
        if feed_amount is None:
            if expected_amount != 0:
                add(missing_code, store, reconciliation_date, abs(expected_amount), currency)
            continue
        tolerance = amount_tolerance if currency == tolerance_currency else Decimal("0")
        balanced = abs(expected_amount - feed_amount) <= tolerance
        if not balanced:
            add(
                variance_code,
                store,
                reconciliation_date,
                abs(expected_amount - feed_amount),
                currency,
            )
        scope_statuses[key] = "Matched" if balanced else "Exception"

    await update_daily_feed_statuses(
        db, feed_lineage, scope_statuses, unreferenced_only, date_field
    )
    for row in feed:
        status = scope_statuses.get((row.store_id, row.currency, getattr(row, date_field)))
        if status:
            row.reconciliation_status = status
            row.disposition = "Closed" if status == "Matched" else "Awaiting"


async def collect_daily_feed_amounts(db, feed, basis, date_field="business_date"):
    """Aggregate actual feed values and matched source values in bounded scope batches."""
    actual, expected = defaultdict(Decimal), defaultdict(Decimal)
    if not feed:
        return actual, expected
    date_column = getattr(CanonicalTransaction, date_field)
    scopes = sorted({(row.store_id, row.currency, getattr(row, date_field)) for row in feed})
    unreferenced_only = all(row.settlement_reference is None for row in feed)
    for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
        scope_batch = scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
        feed_query = select(CanonicalTransaction).where(
            CanonicalTransaction.source_lineage == feed[0].source_lineage,
            tuple_(
                CanonicalTransaction.store_id,
                CanonicalTransaction.currency,
                date_column,
            ).in_(scope_batch),
        )
        if unreferenced_only:
            feed_query = feed_query.where(CanonicalTransaction.settlement_reference.is_(None))
        await accumulate_reconciliation_amounts(
            db,
            feed_query,
            lambda row: (row.store_id, row.currency, getattr(row, date_field)),
            actual,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="daily feed totals",
        )

    # Restrict reads to represented feed scopes and keep all-dates scans bounded.
    for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
        scope_batch = scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
        expected_query = select(CanonicalTransaction).where(
            CanonicalTransaction.source_lineage == LINEAGE[basis],
            CanonicalTransaction.reconciliation_status == "Matched",
            tuple_(
                CanonicalTransaction.store_id,
                CanonicalTransaction.currency,
                date_column,
            ).in_(scope_batch),
        )
        await accumulate_reconciliation_amounts(
            db,
            expected_query,
            lambda row: (row.store_id, row.currency, getattr(row, date_field)),
            expected,
            max_groups=MAX_SETTLEMENT_GROUPS,
            group_description="daily source totals",
        )
    return actual, expected


async def update_daily_feed_statuses(
    db, feed_lineage, scope_statuses, unreferenced_only, date_field="business_date"
):
    """Update every feed row represented by the recalculated daily scopes in bounded batches."""
    scopes_by_status = defaultdict(list)
    for scope, status in scope_statuses.items():
        scopes_by_status[status].append(scope)

    for status, scopes in scopes_by_status.items():
        disposition = "Closed" if status == "Matched" else "Awaiting"
        for offset in range(0, len(scopes), COMPOSITE_SCOPE_BATCH_SIZE):
            scope_batch = scopes[offset : offset + COMPOSITE_SCOPE_BATCH_SIZE]
            date_column = getattr(CanonicalTransaction, date_field)
            statement = update(CanonicalTransaction).where(
                CanonicalTransaction.source_lineage == feed_lineage,
                tuple_(
                    CanonicalTransaction.store_id,
                    CanonicalTransaction.currency,
                    date_column,
                ).in_(scope_batch),
                CanonicalTransaction.reconciliation_status.in_(
                    ("Unmatched", "Matched", "Exception")
                ),
            )
            if unreferenced_only:
                statement = statement.where(CanonicalTransaction.settlement_reference.is_(None))
            await db.execute(
                statement.values(
                    reconciliation_status=status,
                    disposition=disposition,
                ).execution_options(synchronize_session=False)
            )
            for row in db.identity_map.values():
                if (
                    isinstance(row, CanonicalTransaction)
                    and row.source_lineage == feed_lineage
                    and (row.store_id, row.currency, getattr(row, date_field)) in scope_batch
                    and (not unreferenced_only or row.settlement_reference is None)
                    and row.reconciliation_status in ("Unmatched", "Matched", "Exception")
                ):
                    row.reconciliation_status = status
                    row.disposition = disposition


async def accumulate_reconciliation_amounts(
    db,
    query,
    key_for,
    totals,
    *,
    max_groups: int,
    group_description: str,
) -> None:
    """Aggregate corrected amounts in bounded primary-key pages."""
    last_id = None
    while True:
        page_query = query
        if last_id is not None:
            page_query = page_query.where(CanonicalTransaction.id > last_id)
        rows = (
            (
                await db.execute(
                    page_query.order_by(CanonicalTransaction.id).limit(SETTLEMENT_QUERY_PAGE_SIZE)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return
        amounts = await effective_amounts(db, rows)
        for row in rows:
            key = key_for(row)
            if key not in totals and len(totals) >= max_groups:
                raise ReconciliationCapacityError(
                    f"{group_description.capitalize()} exceed the {max_groups:,}-group working limit; "
                    "narrow the reconciliation date scope."
                )
            totals[key] += amounts[row.id]
        last_id = rows[-1].id
