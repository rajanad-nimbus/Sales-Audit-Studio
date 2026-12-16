"""Sales Audit rules over stored detail: unknown item or tender, return over sold, tax mismatch."""

import json
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from integrations.ontology.audit_controls import AuditRulesUnavailable
from integrations.ontology.ontology_integration import integration
from sqlalchemy import exists, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.models import Case
from apps.cases.models import Exception as DBException
from apps.controls.foundation.models import FoundationReference
from apps.controls.foundation.product_effectivity import (
    BARCODE,
    PRODUCT_REFERENCE_CATEGORIES,
    preferred_product_references,
    reference_validity,
    resolve_transaction_item,
)
from apps.controls.rules.transaction_logic import condition_matches, sql_condition
from apps.ingest.common import LINEAGE
from apps.ingest.limits import return_link_window
from apps.ingest.models import SourceRecord
from apps.store_days.models import StoreDay
from apps.totals.calculation import store_location_traits
from apps.transactions.detail_completeness import expected_line_count_from_source_payload
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from apps.transactions.scope import counts_in_audit

CHUNK = 400
NON_MERCHANDISE = {"SHIPPING"}
CENT = Decimal("0.01")
STORE_LOCAL_INTAKE_DATE_OPERATOR = "after_store_local_intake_date"


async def store_timezone_by_store(db, store_ids: set[str]) -> dict[str, ZoneInfo]:
    """Resolve timezones from active ERP-synced Store reference attributes."""
    if not store_ids:
        return {}
    references = (
        await db.execute(
            select(FoundationReference).where(
                FoundationReference.category == "Store",
                FoundationReference.active.is_(True),
                FoundationReference.code.in_(store_ids),
            )
        )
    ).scalars()
    zones = {}
    for reference in references:
        attributes = reference.attributes if isinstance(reference.attributes, dict) else {}
        timezone = attributes.get("iana_timezone")
        if not isinstance(timezone, str) or not timezone.strip():
            raise AuditRulesUnavailable(
                f"Active Store {reference.code!r} is missing its ERP-synced iana_timezone"
            )
        try:
            zone = ZoneInfo(timezone.strip())
        except (ZoneInfoNotFoundError, ValueError):
            raise AuditRulesUnavailable(
                f"Active Store {reference.code!r} has an invalid ERP-synced iana_timezone"
            ) from None
        zones[reference.code] = zone
    return zones


def store_local_intake_date(transaction, zone: ZoneInfo | None) -> date | None:
    """Convert the recorded ingestion instant to the Store's local calendar date."""
    if zone is None:
        return None
    timestamp = getattr(transaction, "processing_timestamp", None)
    if not isinstance(timestamp, datetime):
        raise AuditRulesUnavailable(
            f"Transaction {getattr(transaction, 'id', 'unknown')!r} has no processing timestamp"
        )
    # SQLite returns timezone-aware columns as naive datetimes; stored values are UTC.
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(zone).date()


def chunks(items, size=CHUNK):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def load_lines(db, transaction_ids) -> dict[str, list]:
    lines = defaultdict(list)
    for batch in chunks(transaction_ids):
        rows = await db.execute(
            select(TransactionLine).where(TransactionLine.transaction_id.in_(batch))
        )
        for line in rows.scalars():
            lines[line.transaction_id].append(line)
    return lines


async def matching_transaction_line_amounts(db, rule, transactions) -> dict[str, Decimal]:
    """Find Sale transactions with at least one item line satisfying an approved line rule."""
    candidates = [
        transaction
        for transaction in transactions
        if transaction.transaction_type == "Sale"
        and (not rule.record_type or transaction.transaction_type == rule.record_type)
    ]
    lines_by_transaction = await load_lines(db, [transaction.id for transaction in candidates])
    matched_amounts = {}
    for transaction in candidates:
        matched_lines = [
            line
            for line in lines_by_transaction.get(transaction.id, ())
            if all(condition_matches(condition, line) for condition in rule.conditions)
        ]
        if matched_lines:
            matched_amounts[transaction.id] = sum(
                (abs(line.gross_amount or Decimal("0")) for line in matched_lines), Decimal("0")
            )
    return matched_amounts


async def matching_transaction_discount_excesses(db, rule, transactions) -> dict[str, Decimal]:
    """Find Sale transactions whose recorded discounts exceed the transaction amount."""
    candidates = [
        transaction
        for transaction in transactions
        if transaction.transaction_type == "Sale"
        and (not rule.record_type or transaction.transaction_type == rule.record_type)
    ]
    totals = await transaction_discount_totals(db, candidates)
    excess_by_transaction = {}
    for transaction in candidates:
        total = totals.get(transaction.id, Decimal("0"))
        if total <= 0 or any(
            not condition_matches(condition, transaction, discount_total=total)
            for condition in rule.conditions
        ):
            continue
        excess_by_transaction[transaction.id] = total - abs(transaction.signed_amount)
    return excess_by_transaction


async def transaction_discount_totals(db, transactions) -> dict[str, Decimal]:
    """Sum all signed discount detail by canonical Sale transaction."""
    totals = {}
    for batch in chunks([transaction.id for transaction in transactions]):
        rows = await db.execute(
            select(
                TransactionDiscount.transaction_id,
                func.sum(func.abs(TransactionDiscount.amount)),
            )
            .where(TransactionDiscount.transaction_id.in_(batch))
            .group_by(TransactionDiscount.transaction_id)
        )
        totals.update(
            {transaction_id: Decimal(str(amount or 0)) for transaction_id, amount in rows}
        )
    return totals


async def recheck_correctable_detail(db, transactions, error_code: str) -> set[str]:
    """Re-evaluate supported detail errors without changing reconciliation state.

    Missing item detail cannot prove a clean result. Callers must also establish
    complete case lineage and retain the result as evidence before resolution.
    """
    tender_errors = {"TENDER_MISSING", "TENDER_NOT_FOUND", "TENDER_REF_REQ", "TENDER_OVER_LIMIT"}
    operator_reference_errors = {"REGISTER_NOT_FOUND", "CASHIER_NOT_FOUND"}
    if (
        error_code
        not in {
            "SKU_NOT_FOUND",
            "ITEM_DETAIL_MISSING",
            "TAX_MISMATCH",
            "DISCOUNT_EXCEEDS_ITEM_PRICE",
            "DISCOUNT_EXCEEDS_TRANSACTION",
            "NEGATIVE_SELLING_PRICE",
            "DISC_REASON_REQ",
            "TRAN_OUT_BAL",
            "STORE_NOT_FOUND",
        }
        | tender_errors
        | operator_reference_errors
    ):
        raise ValueError("Unsupported error for targeted detail review")
    transactions = list(transactions)
    if not transactions:
        raise ValueError("Transaction evidence is required")
    ids = [row.id for row in transactions]
    lines = await load_lines(db, ids) if error_code not in tender_errors else {}
    if error_code not in tender_errors | {"ITEM_DETAIL_MISSING"} and any(
        not lines.get(transaction_id) for transaction_id in ids
    ):
        raise ValueError("Item detail is required for every transaction")
    if error_code in tender_errors:
        catalog_exists = await db.scalar(
            select(
                exists().where(
                    FoundationReference.category == "Tender", FoundationReference.active.is_(True)
                )
            )
        )
        if not catalog_exists:
            raise ValueError("An active tender catalog is required to verify tenders")
        if error_code != "TENDER_MISSING":
            tender_ids = set(
                (
                    await db.execute(
                        select(TransactionTender.transaction_id).where(
                            TransactionTender.transaction_id.in_(ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if set(ids) != tender_ids:
                raise ValueError("Tender detail is required for every transaction")
    if error_code in operator_reference_errors:
        category = "Register" if error_code == "REGISTER_NOT_FOUND" else "Cashier"
        catalog_exists = await db.scalar(
            select(
                exists().where(
                    FoundationReference.category == category,
                    FoundationReference.active.is_(True),
                )
            )
        )
        if not catalog_exists:
            raise ValueError(
                f"An active {category.lower()} reference catalog is required to verify IDs"
            )
    if error_code == "STORE_NOT_FOUND":
        catalog_exists = await db.scalar(
            select(
                exists().where(
                    FoundationReference.category == "Store", FoundationReference.active.is_(True)
                )
            )
        )
        if not catalog_exists:
            raise ValueError("An active Store reference catalog is required to verify store IDs")
    if error_code == "SKU_NOT_FOUND":
        catalog_exists = await db.scalar(
            select(
                exists().where(
                    FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES),
                    FoundationReference.active.is_(True),
                )
            )
        )
        if not catalog_exists:
            raise ValueError("An active item catalog is required to verify item codes")
    if error_code == "TAX_MISMATCH" and any(
        line.tax_amount and not line.tax_rate for rows in lines.values() for line in rows
    ):
        raise ValueError("Tax rates are required to verify taxed item lines")
    failed = set()

    def flag(code, _amount, *rows):
        if code == error_code:
            failed.update(row.id for row in rows)

    if error_code == "TRAN_OUT_BAL":
        failed.update(row.id for row in transactions if row.detail_status != "Balanced")
    elif error_code in tender_errors:
        await flag_tender_rules(db, transactions, flag)
    elif error_code in operator_reference_errors:
        await flag_unknown_register_cashier(db, transactions, flag)
    elif error_code == "STORE_NOT_FOUND":
        await flag_unknown_stores(db, transactions, flag)
    elif error_code == "SKU_NOT_FOUND":
        await flag_unknown_items(db, transactions, lines, flag)
    elif error_code == "ITEM_DETAIL_MISSING":
        failed.update(transaction_id for transaction_id in ids if not lines.get(transaction_id))
        failed.update(await source_line_count_mismatches(db, transactions, lines))
    elif error_code == "TAX_MISMATCH":
        await flag_tax_mismatches(db, transactions, lines, flag)
    elif error_code == "DISCOUNT_EXCEEDS_ITEM_PRICE":
        failed.update(await discounts_over_item_price(db, transactions))
    elif error_code == "DISCOUNT_EXCEEDS_TRANSACTION":
        excess = await transaction_discount_totals(db, transactions)
        failed.update(
            transaction.id
            for transaction in transactions
            if transaction.transaction_type == "Sale"
            and excess.get(transaction.id, Decimal("0")) > abs(transaction.signed_amount)
        )
    elif error_code == "NEGATIVE_SELLING_PRICE":
        failed.update(
            transaction_id
            for transaction_id, rows in lines.items()
            if any(row.unit_price is not None and row.unit_price < 0 for row in rows)
        )
    else:
        for batch in chunks(ids):
            discounts = (
                await db.execute(
                    select(TransactionDiscount).where(
                        TransactionDiscount.transaction_id.in_(batch),
                        TransactionDiscount.kind == "Manual",
                    )
                )
            ).scalars()
            failed.update(
                row.transaction_id for row in discounts if not (row.description or "").strip()
            )
    return failed


async def source_line_count_mismatches(db, transactions, lines) -> set[str]:
    """Return POS/OMS transactions with fewer canonical lines than an explicit source count."""
    transactions_by_source = {
        transaction.source_record_id: transaction
        for transaction in transactions
        if transaction.source_record_id
    }
    if not transactions_by_source:
        return set()
    rows = await db.execute(
        select(SourceRecord.id, SourceRecord.source_system, SourceRecord.payload).where(
            SourceRecord.id.in_(transactions_by_source),
            SourceRecord.source_system.in_(("POS", "OMS")),
        )
    )
    mismatches = set()
    for source_record_id, _source_system, raw_payload in rows:
        transaction = transactions_by_source[source_record_id]
        expected = expected_line_count_from_source_payload(raw_payload)
        if expected is None:
            continue
        if len(lines.get(transaction.id, ())) < expected:
            mismatches.add(transaction.id)
    return mismatches


async def run_detail_rules(db, transactions, flag):
    """Raise missing-detail and line-level findings for audited transactions."""
    await flag_tender_rules(db, transactions, flag)
    await flag_unknown_stores(db, transactions, flag)
    await flag_unknown_register_cashier(db, transactions, flag)
    lines = await load_lines(db, [t.id for t in transactions])
    no_lines = [transaction for transaction in transactions if not lines.get(transaction.id)]
    if no_lines:
        source_ids = {transaction.source_record_id for transaction in no_lines}
        rows = await db.execute(
            select(SourceRecord.id, SourceRecord.source_system, SourceRecord.payload).where(
                SourceRecord.id.in_(source_ids)
            )
        )
        declared_empty: set[str] = set()
        transaction_by_source = {
            transaction.source_record_id: transaction for transaction in no_lines
        }
        for source_id, source_system, payload in rows:
            if source_system not in {"POS", "OMS"}:
                continue
            try:
                source_record = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if isinstance(source_record, dict) and source_record.get("lines") == []:
                declared_empty.add(source_id)
        for source_id in declared_empty:
            transaction = transaction_by_source.get(source_id)
            if transaction is not None:
                flag("ITEM_DETAIL_MISSING", abs(transaction.signed_amount), transaction)
    count_mismatches = await source_line_count_mismatches(db, transactions, lines)
    for transaction in transactions:
        if transaction.id in count_mismatches:
            flag("ITEM_DETAIL_MISSING", abs(transaction.signed_amount), transaction)
    audited = [t for t in transactions if lines.get(t.id)]
    await flag_unknown_items(db, audited, lines, flag)
    await flag_tax_mismatches(db, audited, lines, flag)
    await flag_returns_over_sold(db, audited, lines, flag)
    await flag_unresolved_return_links(transactions, flag)


async def flag_unresolved_return_links(transactions, flag):
    """Flag POS/OMS returns whose supplied original reference has no unique approved link."""
    for transaction in transactions:
        reference = (transaction.original_reference or "").strip()
        if (
            transaction.source_lineage in {LINEAGE["POS"], LINEAGE["OMS"]}
            and transaction.transaction_type == "Return"
            and reference
            and transaction.original_transaction_id is None
        ):
            flag("RETURN_LINK_UNRESOLVED", abs(transaction.signed_amount), transaction)


async def flag_unknown_stores(db, transactions, flag):
    """Check POS/OMS store IDs when a Store reference catalog is maintained."""
    retail_transactions = [
        transaction
        for transaction in transactions
        if transaction.source_lineage in {"pos-map-v1", "oms-map-v1"} and transaction.store_id
    ]
    if not retail_transactions:
        return
    references = (
        (
            await db.execute(
                select(FoundationReference).where(FoundationReference.category == "Store")
            )
        )
        .scalars()
        .all()
    )
    # An unconfigured catalog cannot establish that a store identity is invalid.
    if not references:
        return
    references_by_code = {reference.code: reference for reference in references}
    for transaction in retail_transactions:
        reference = references_by_code.get(str(transaction.store_id).strip())
        valid_on_day = bool(reference and reference.active)
        if valid_on_day and reference.attributes:
            valid_on_day, _ = reference_validity(
                reference.attributes, str(transaction.business_date)
            )
        if not valid_on_day:
            flag("STORE_NOT_FOUND", abs(transaction.signed_amount), transaction)


async def flag_unknown_register_cashier(db, transactions, flag):
    """Check observed POS register and cashier IDs when matching reference data is maintained."""
    checks = (
        ("Register", "register_id", "REGISTER_NOT_FOUND"),
        ("Cashier", "cashier_id", "CASHIER_NOT_FOUND"),
    )
    for category, field, error_code in checks:
        observed = {
            str(getattr(transaction, field)).strip()
            for transaction in transactions
            if getattr(transaction, field, None) is not None
            and str(getattr(transaction, field)).strip()
        }
        if not observed:
            continue
        references = (
            (
                await db.execute(
                    select(FoundationReference).where(FoundationReference.category == category)
                )
            )
            .scalars()
            .all()
        )
        if not any(reference.active for reference in references):
            # An unconfigured reference table is not evidence that every observed ID is invalid.
            continue
        references_by_code = {reference.code: reference for reference in references}
        for transaction in transactions:
            value = getattr(transaction, field, None)
            if value is None or not str(value).strip():
                continue
            reference = references_by_code.get(str(value).strip())
            valid_on_day = bool(reference and reference.active)
            if valid_on_day and reference.attributes:
                valid_on_day, _ = reference_validity(
                    reference.attributes, str(transaction.business_date)
                )
            if not valid_on_day:
                flag(error_code, abs(transaction.signed_amount), transaction)


async def run_configured_transaction_rules(
    db: AsyncSession,
    transactions,
    flag,
    *,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
    only_rule_ids: set[str] | None = None,
) -> None:
    """Run approved transaction predicates and Store Day presence/absence rules.

    `only_rule_ids` narrows the run to those rules (used by the read-only dry run).
    """
    controls = integration.audit_controls()
    rules = [
        rule
        for rule in controls.transaction_rules
        if only_rule_ids is None or rule.id in only_rule_ids
    ]
    if not rules:
        return
    by_day: dict[tuple[str, str], list] = defaultdict(list)
    for transaction in transactions:
        by_day[(transaction.store_id, transaction.business_date)].append(transaction)
    if any(rule.evaluation_scope == "StoreDayAbsence" for rule in rules):
        # Absence is meaningful after the source day has been audited. Normal scheduled
        # reconciliation runs after operational close, so do not limit these checks to Open days.
        day_query = select(StoreDay.store_id, StoreDay.business_date).where(
            StoreDay.status.in_(("Auditing", "Closed", "Reopened"))
        )
        if business_date:
            day_query = day_query.where(StoreDay.business_date == business_date)
        if store_ids is not None:
            day_query = day_query.where(StoreDay.store_id.in_(store_ids))
        for store_id, day in (await db.execute(day_query)).all():
            by_day.setdefault((store_id, day), [])
    traits_by_store: dict[str, set[str]] = {}
    for store_id, _business_date in by_day:
        if any(rule.location_traits for rule in rules):
            try:
                traits_by_store[store_id] = await store_location_traits(db, store_id)
            except ValueError:
                traits_by_store[store_id] = set()

    # An Order is an online record: a rule that expects Orders on a Store Day applies only to online
    # stores. A physical store (POS only) is never expected to have any.
    online_stores: set[str] = set()
    if any(_expects_online_orders(rule) for rule in rules):
        from apps.store_days.readiness import online_store_ids

        online_stores = await online_store_ids(db, {store for store, _day in by_day})

    date_rules = [
        rule
        for rule in rules
        if any(
            condition.get("operator") == STORE_LOCAL_INTAKE_DATE_OPERATOR
            for condition in rule.conditions or ()
        )
    ]
    if date_rules:
        required_store_ids = {
            store_id
            for (store_id, day), day_transactions in by_day.items()
            if any(
                (
                    not rule.record_type
                    or any(row.transaction_type == rule.record_type for row in day_transactions)
                )
                and (not rule.start_date or day >= rule.start_date)
                and (not rule.end_date or day <= rule.end_date)
                and (
                    not rule.location_traits
                    or set(rule.location_traits).intersection(traits_by_store.get(store_id, set()))
                )
                for rule in date_rules
            )
        }
        store_timezones = await store_timezone_by_store(db, required_store_ids)
    else:
        store_timezones = {}

    transaction_stop_by_day = {}
    if any(rule.stop_processing for rule in rules):
        for (store_id, day), day_transactions in by_day.items():
            transaction_stop_by_day[(store_id, day)] = await first_failing_stop_rule_key(
                db,
                day_transactions,
                store_id=store_id,
                business_date=day,
            )

    total_stop_by_day = {}
    if any(rule.stop_processing for rule in controls.total_rules):
        from apps.store_days.rule_evaluation import first_failing_total_stop_rule_key

        for store_id, day in by_day:
            total_stop_key = await first_failing_total_stop_rule_key(
                db,
                store_id,
                day,
                before_rule_key=transaction_stop_by_day.get((store_id, day)),
            )
            if total_stop_key is not None:
                total_stop_by_day[(store_id, day)] = total_stop_key

    for (store_id, _business_date), day_transactions in by_day.items():
        for rule in rules:
            total_stop_key = total_stop_by_day.get((store_id, _business_date))
            transaction_stop_key = transaction_stop_by_day.get((store_id, _business_date))
            stopping_key = min(
                (key for key in (total_stop_key, transaction_stop_key) if key is not None),
                default=None,
            )
            if stopping_key and (rule.execution_order, rule.name, rule.id) > stopping_key:
                break
            if rule.start_date and _business_date < rule.start_date:
                continue
            if rule.end_date and _business_date > rule.end_date:
                continue
            if rule.location_traits and not set(rule.location_traits).intersection(
                traits_by_store.get(store_id, set())
            ):
                continue
            if _expects_online_orders(rule) and store_id not in online_stores:
                continue
            if rule.evaluation_scope == "TransactionLine":
                matched_amounts = await matching_transaction_line_amounts(
                    db, rule, day_transactions
                )
                matched = [
                    transaction
                    for transaction in day_transactions
                    if transaction.id in matched_amounts
                ]
                for transaction in matched:
                    flag(
                        rule.error_code,
                        matched_amounts[transaction.id],
                        transaction,
                        detection_rule_id=rule.id,
                        detection_rule_name=rule.name,
                    )
                if matched and rule.stop_processing:
                    break
                continue
            if any(
                condition.get("operator") == "gt_transaction_amount"
                for condition in rule.conditions
            ):
                excess_by_transaction = await matching_transaction_discount_excesses(
                    db, rule, day_transactions
                )
                for transaction in day_transactions:
                    if transaction.id in excess_by_transaction:
                        flag(
                            rule.error_code,
                            excess_by_transaction[transaction.id],
                            transaction,
                            detection_rule_id=rule.id,
                            detection_rule_name=rule.name,
                        )
                if excess_by_transaction and rule.stop_processing:
                    break
                continue
            if rule.evaluation_scope == "StoreDayAbsence":
                predicates = [
                    CanonicalTransaction.store_id == store_id,
                    CanonicalTransaction.business_date == _business_date,
                    CanonicalTransaction.source_lineage.in_(("pos-map-v1", "shopify-map-v1")),
                ]
                if rule.record_type:
                    predicates.append(CanonicalTransaction.transaction_type == rule.record_type)
                predicates.extend(sql_condition(condition) for condition in rule.conditions or [])
                present = await db.scalar(
                    select(exists(select(CanonicalTransaction.id).where(*predicates)))
                )
                if present:
                    continue
                already_open = await db.scalar(
                    select(
                        exists(
                            select(DBException.id)
                            .join(Case, DBException.case_id == Case.id)
                            .where(
                                Case.store_id == store_id,
                                Case.business_date == _business_date,
                                Case.status != "Closed",
                                DBException.exception_type == rule.error_code,
                                DBException.detection_rule_id == rule.id,
                                DBException.status != "Closed",
                            )
                        )
                    )
                )
                if not already_open:
                    currency = next(
                        (
                            transaction.currency
                            for transaction in day_transactions
                            if transaction.currency
                        ),
                        None,
                    )
                    if currency is None:
                        currency = await db.scalar(
                            select(CanonicalTransaction.currency)
                            .where(
                                CanonicalTransaction.store_id == store_id,
                                CanonicalTransaction.business_date == _business_date,
                                CanonicalTransaction.source_lineage.in_(
                                    ("pos-map-v1", "shopify-map-v1")
                                ),
                                CanonicalTransaction.currency.is_not(None),
                            )
                            .limit(1)
                        )
                    flag(
                        rule.error_code,
                        Decimal("0"),
                        detection_rule_id=rule.id,
                        detection_rule_name=rule.name,
                        store_id=store_id,
                        business_date=_business_date,
                        currency=currency,
                    )
                if rule.stop_processing:
                    break
                continue
            if rule.error_code == "DISCOUNT_EXCEEDS_ITEM_PRICE":
                candidates = [
                    transaction
                    for transaction in day_transactions
                    if (not rule.record_type or transaction.transaction_type == rule.record_type)
                ]
                excess_by_transaction = await discounts_over_item_price(db, candidates)
                matched = [
                    transaction
                    for transaction in candidates
                    if transaction.id in excess_by_transaction
                ]
                for transaction in matched:
                    flag(
                        rule.error_code,
                        excess_by_transaction[transaction.id],
                        transaction,
                        detection_rule_id=rule.id,
                        detection_rule_name=rule.name,
                    )
                if matched and rule.stop_processing:
                    break
                continue
            matched = []
            for transaction in day_transactions:
                if rule.record_type and transaction.transaction_type != rule.record_type:
                    continue
                local_intake_date = store_local_intake_date(
                    transaction, store_timezones.get(store_id)
                )
                condition_result = all(
                    condition_matches(
                        condition,
                        transaction,
                        store_local_intake_date=local_intake_date,
                    )
                    for condition in (rule.conditions or [])
                )
                if (condition_result and rule.match_mode == "Match") or (
                    not condition_result and rule.match_mode == "No Match"
                ):
                    matched.append(transaction)
            for transaction in matched:
                flag(
                    rule.error_code,
                    abs(transaction.signed_amount),
                    transaction,
                    detection_rule_id=rule.id,
                    detection_rule_name=rule.name,
                )
            if matched and rule.stop_processing:
                break


async def discounts_over_item_price(db, transactions) -> dict[str, Decimal]:
    """Find sales whose line-assigned discounts exceed the matching merchandise value.

    Transaction-level discounts have no item identity and are deliberately excluded. This rule
    applies only when an approved rule explicitly requests the item-price comparison.
    """
    transactions = [row for row in transactions if row.transaction_type == "Sale"]
    if not transactions:
        return {}
    transaction_ids = [row.id for row in transactions]
    gross_by_line: dict[tuple[str, int], Decimal] = {}
    discount_by_line: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for batch in chunks(transaction_ids):
        lines = await db.execute(
            select(
                TransactionLine.transaction_id,
                TransactionLine.line_no,
                TransactionLine.gross_amount,
            ).where(TransactionLine.transaction_id.in_(batch))
        )
        for transaction_id, line_no, gross_amount in lines:
            key = (transaction_id, line_no)
            gross_by_line[key] = gross_by_line.get(key, Decimal("0")) + abs(gross_amount or 0)
        discounts = await db.execute(
            select(
                TransactionDiscount.transaction_id,
                TransactionDiscount.line_no,
                TransactionDiscount.amount,
            ).where(
                TransactionDiscount.transaction_id.in_(batch),
                TransactionDiscount.line_no.is_not(None),
            )
        )
        for transaction_id, line_no, amount in discounts:
            discount_by_line[(transaction_id, line_no)] += abs(amount or 0)

    excess_by_transaction: dict[str, Decimal] = defaultdict(Decimal)
    for key, discount_amount in discount_by_line.items():
        gross_amount = gross_by_line.get(key)
        if gross_amount is not None and discount_amount > gross_amount:
            excess_by_transaction[key[0]] += discount_amount - gross_amount
    return dict(excess_by_transaction)


async def first_failing_stop_rule_key(
    db: AsyncSession,
    transactions,
    *,
    store_id: str,
    business_date: str,
) -> tuple[int, str, str] | None:
    """Return the first applicable stopping transaction rule for this Store Day.

    Retotal calculates totals before the audit pass. This read-only check lets a
    failing transaction rule suppress later total-based audit rules in the same
    ordered rule run, without raising a case or changing Store Day lifecycle.
    """
    try:
        rules = integration.audit_controls().transaction_rules
    except AuditRulesUnavailable:
        # The regular totals path reports the established 503 fail-closed response.
        return None
    stop_rules = [rule for rule in rules if rule.stop_processing]
    if not stop_rules:
        return None

    day_transactions = [
        transaction
        for transaction in transactions
        if transaction.store_id == store_id
        and transaction.business_date == business_date
        and transaction.reconciliation_status != "Exception"
    ]
    traits = set()
    if any(rule.location_traits for rule in stop_rules):
        try:
            traits = await store_location_traits(db, store_id)
        except ValueError:
            traits = set()
    store_timezones = {}
    relative_date_rules = [
        rule
        for rule in stop_rules
        if (not rule.start_date or business_date >= rule.start_date)
        and (not rule.end_date or business_date <= rule.end_date)
        and (not rule.location_traits or set(rule.location_traits).intersection(traits))
        and (
            not rule.record_type
            or any(row.transaction_type == rule.record_type for row in day_transactions)
        )
        and any(
            condition.get("operator") == STORE_LOCAL_INTAKE_DATE_OPERATOR
            for condition in rule.conditions or ()
        )
    ]
    if relative_date_rules:
        store_timezones = await store_timezone_by_store(db, {store_id})

    for rule in stop_rules:
        if rule.start_date and business_date < rule.start_date:
            continue
        if rule.end_date and business_date > rule.end_date:
            continue
        if rule.location_traits and not set(rule.location_traits).intersection(traits):
            continue
        if _expects_online_orders(rule) and store_id not in await _online_store_set(db, store_id):
            continue
        if rule.evaluation_scope == "TransactionLine":
            failed = bool(await matching_transaction_line_amounts(db, rule, day_transactions))
        elif any(
            condition.get("operator") == "gt_transaction_amount" for condition in rule.conditions
        ):
            failed = bool(await matching_transaction_discount_excesses(db, rule, day_transactions))
        elif rule.evaluation_scope == "StoreDayAbsence":
            predicates = [
                CanonicalTransaction.store_id == store_id,
                CanonicalTransaction.business_date == business_date,
                CanonicalTransaction.source_lineage.in_(("pos-map-v1", "shopify-map-v1")),
            ]
            if rule.record_type:
                predicates.append(CanonicalTransaction.transaction_type == rule.record_type)
            predicates.extend(sql_condition(condition) for condition in rule.conditions or [])
            present = await db.scalar(
                select(exists(select(CanonicalTransaction.id).where(*predicates)))
            )
            failed = not present
        else:
            failed = any(
                _stop_rule_matches(rule, row, store_timezones.get(store_id))
                for row in day_transactions
            )
        if failed:
            return (rule.execution_order, rule.name, rule.id)
    return None


async def _online_store_set(db, store_id: str) -> set[str]:
    from apps.store_days.readiness import online_store_ids

    return await online_store_ids(db, {store_id})


def _expects_online_orders(rule) -> bool:
    """A Store Day absence rule for Orders, which only an online store has."""
    return rule.evaluation_scope == "StoreDayAbsence" and rule.record_type == "Order"


def _stop_rule_matches(rule, transaction, zone: ZoneInfo | None) -> bool:
    if rule.record_type and transaction.transaction_type != rule.record_type:
        return False
    local_intake_date = store_local_intake_date(transaction, zone)
    matched = all(
        condition_matches(
            condition,
            transaction,
            store_local_intake_date=local_intake_date,
        )
        for condition in rule.conditions
    )
    return matched if rule.match_mode == "Match" else not matched


async def flag_tender_rules(db, transactions, flag):
    """Flag absent tender rows separately from unknown tender types and configured tender breaches."""
    transactions = list(transactions)
    by_id = {t.id: t for t in transactions}
    if not by_id:
        return
    tender_transactions = set(
        (
            await db.execute(
                select(TransactionTender.transaction_id).where(
                    TransactionTender.transaction_id.in_(by_id)
                )
            )
        )
        .scalars()
        .all()
    )
    for transaction in transactions:
        if (
            transaction.transaction_type == "Sale"
            and transaction.signed_amount != 0
            and transaction.id not in tender_transactions
        ):
            flag("TENDER_MISSING", abs(transaction.signed_amount), transaction)

    rules = {
        row.code: row.attributes if isinstance(row.attributes, dict) else {}
        for row in (
            await db.execute(
                select(FoundationReference).where(
                    FoundationReference.category == "Tender", FoundationReference.active.is_(True)
                )
            )
        ).scalars()
    }
    if not rules:
        return
    for batch in chunks(by_id):
        rows = await db.execute(
            select(
                TransactionTender.transaction_id,
                TransactionTender.tender_type,
                TransactionTender.reference,
                TransactionTender.amount,
            ).where(TransactionTender.transaction_id.in_(batch))
        )
        found: dict[str, set[str]] = defaultdict(set)
        for transaction_id, tender, reference, amount in rows:
            rule = rules.get(tender)
            if rule is None:
                found["TENDER_NOT_FOUND"].add(transaction_id)
                continue
            if rule.get("requires_reference") and not (reference or "").strip():
                found["TENDER_REF_REQ"].add(transaction_id)
            limit = rule.get("max_amount")
            if limit and abs(amount) > Decimal(str(limit)):
                found["TENDER_OVER_LIMIT"].add(transaction_id)
        for code, ids in found.items():
            for transaction_id in sorted(ids):
                flag(code, abs(by_id[transaction_id].signed_amount), by_id[transaction_id])


async def flag_unknown_items(db, transactions, lines, flag):
    """Flag blank, absent, inactive, or out-of-range Products for each transaction date."""
    rows = (
        (
            await db.execute(
                select(FoundationReference).where(
                    FoundationReference.category.in_(PRODUCT_REFERENCE_CATEGORIES)
                )
            )
        )
        .scalars()
        .all()
    )
    catalog = preferred_product_references(rows)
    has_catalog = any(row.active for row in rows)
    for t in transactions:
        flagged = False
        for line in lines[t.id]:
            code = line.item_code
            if code in NON_MERCHANDISE:
                continue
            sku, role = resolve_transaction_item(catalog, code, t.business_date)
            if role == BARCODE and sku is not None:
                # Sales are recorded against the SKU; keep the scanned barcode on the line.
                attributes = dict(line.source_attributes or {})
                attributes["mapped_from_barcode"] = code
                line.source_attributes = attributes
                line.item_code = sku
                continue
            if flagged:
                continue
            if not code.strip() or code == "NO-SKU" or (has_catalog and sku is None):
                flag("SKU_NOT_FOUND", abs(t.signed_amount), t)
                flagged = True


async def flag_tax_mismatches(db, transactions, lines, flag):
    """Tax outside what the line rates allow, after discounts and a cent of rounding per line."""
    discounts = defaultdict(lambda: Decimal("0"))
    transaction_taxes: set[str] = set()
    for batch in chunks([t.id for t in transactions]):
        tax_rows = await db.execute(
            select(TransactionTax.transaction_id).where(TransactionTax.transaction_id.in_(batch))
        )
        transaction_taxes.update(tax_rows.scalars())
        rows = await db.execute(
            select(TransactionDiscount.transaction_id, TransactionDiscount.amount).where(
                TransactionDiscount.transaction_id.in_(batch)
            )
        )
        for transaction_id, amount in rows:
            discounts[transaction_id] += abs(amount)
    for t in transactions:
        rows = lines[t.id]
        uncoded_tax = sum(
            (abs(line.tax_amount) for line in rows if not line.tax_code), Decimal("0")
        )
        if t.transaction_type == "Sale" and t.id not in transaction_taxes and uncoded_tax:
            flag("TAX_MISMATCH", uncoded_tax, t)
            continue
        if any(line.tax_amount and not line.tax_rate for line in rows):
            continue  # a tax with no rate cannot be checked
        rated = [line for line in rows if line.tax_rate]
        if not rated:
            continue
        top = sum((abs(line.gross_amount) * line.tax_rate for line in rated), Decimal("0"))
        tolerance = CENT * (len(rows) + 1)
        highest_rate = max(line.tax_rate for line in rated)
        floor = max(top - highest_rate * discounts[t.id], Decimal("0")) - tolerance
        tax = sum((abs(line.tax_amount) for line in rows), Decimal("0"))
        if tax > top + tolerance:
            flag("TAX_MISMATCH", tax - top, t)
        elif tax < floor:
            # The tolerance decides whether to flag; the amount is the full shortfall.
            flag("TAX_MISMATCH", floor + tolerance - tax, t)


async def flag_returns_over_sold(db, transactions, lines, flag):
    """Quantity returned or refunded for an item, across all returns, above what the sale carried."""
    returns = [t for t in transactions if t.transaction_type in ("Return", "Refund")]
    by_id = {transaction.id: transaction for transaction in returns}
    for transaction_id in await return_over_sold_ids(db, returns, lines):
        transaction = by_id[transaction_id]
        flag("RETURN_OVER_SOLD", abs(transaction.signed_amount), transaction)


async def return_over_sold_ids(db, returns, lines=None) -> set[str]:
    """Return only transactions that push chronological cumulative returns over sold quantity."""
    returns = [t for t in returns if t.transaction_type in ("Return", "Refund")]
    if not returns:
        return set()
    lines = lines or await load_lines(db, [transaction.id for transaction in returns])
    originals = await original_sales(db, returns)
    if not originals:
        return set()
    sale_ids = {sale.id for sale in originals.values()}
    sold = defaultdict(lambda: defaultdict(lambda: Decimal("0")))
    for sale_id, sale_lines in (await load_lines(db, sale_ids)).items():
        for line in sale_lines:
            sold[sale_id][line.item_code] += abs(line.quantity)

    sales = {sale.id: sale for sale in originals.values()}
    related = await returns_against(db, sales.values())
    related_lines = await load_lines(db, list(related))
    related_transactions = {}
    for batch in chunks(related):
        rows = await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id.in_(batch))
        )
        related_transactions.update({transaction.id: transaction for transaction in rows.scalars()})

    current_ids = {transaction.id for transaction in returns}
    over_sold = set()
    returns_by_sale = defaultdict(list)
    for return_id, sale_id in related.items():
        transaction = related_transactions.get(return_id)
        if transaction is not None:
            returns_by_sale[sale_id].append(transaction)

    for sale_id, sale_returns in returns_by_sale.items():
        cumulative = defaultdict(lambda: Decimal("0"))
        sale_returns.sort(
            key=lambda transaction: (
                transaction.event_timestamp,
                transaction.processing_timestamp,
                transaction.id,
            )
        )
        for transaction in sale_returns:
            quantities = defaultdict(lambda: Decimal("0"))
            for line in related_lines.get(transaction.id, []):
                if line.item_code not in NON_MERCHANDISE:
                    quantities[line.item_code] += abs(line.quantity)
            exceeds_sold = any(
                cumulative[code] + quantity > sold[sale_id][code]
                for code, quantity in quantities.items()
            )
            for code, quantity in quantities.items():
                cumulative[code] += quantity
            if exceeds_sold and transaction.id in current_ids:
                over_sold.add(transaction.id)
    return over_sold


async def reaudit_returns_linked_to_sales(
    db, changed_transactions, flag=None, *, own_store_days=None, defer=None
):
    """Return eligible linked receipts whose return quantity audit may have changed.

    With ``flag``, flag the over-sold ones instead. With ``own_store_days`` and ``defer`` too,
    only returns in those store-days are flagged here: over-sold returns in any other store-day
    go to ``defer(store_id, business_date, transaction_ids)``, so that store-day's own audit job
    writes them.
    """
    changed = list(changed_transactions)
    sale_ids = [row.id for row in changed if row.transaction_type == "Sale"]
    returns = [row for row in changed if row.transaction_type in ("Return", "Refund")]
    original_ids = [row.original_transaction_id for row in returns if row.original_transaction_id]
    for batch in chunks(original_ids):
        sales = (
            (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.id.in_(batch),
                        CanonicalTransaction.transaction_type == "Sale",
                    )
                )
            )
            .scalars()
            .all()
        )
        sale_ids.extend(row.id for row in sales)
    changed_ids = {row.id for row in changed}
    for batch in chunks(sale_ids):
        returns.extend(
            (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.original_transaction_id.in_(batch),
                        CanonicalTransaction.transaction_type.in_(("Return", "Refund")),
                        counts_in_audit(),
                    )
                )
            )
            .scalars()
            .all()
        )
    returns = list({transaction.id: transaction for transaction in returns}.values())
    returns = list({transaction.id: transaction for transaction in returns}.values())
    return_lines = await load_lines(db, [transaction.id for transaction in returns])
    eligible = [
        transaction
        for transaction in returns
        if transaction.id not in changed_ids and return_lines.get(transaction.id)
    ]
    if flag is not None:
        if defer is not None:
            elsewhere = [t for t in eligible if _store_day(t) not in own_store_days]
            eligible = [t for t in eligible if _store_day(t) in own_store_days]
            over_sold = await return_over_sold_ids(db, elsewhere, return_lines)
            by_store_day = defaultdict(list)
            for transaction in elsewhere:
                if transaction.id in over_sold:
                    by_store_day[_store_day(transaction)].append(transaction.id)
            for (store_id, business_date), ids in sorted(by_store_day.items()):
                await defer(store_id, business_date, ids)
        await flag_returns_over_sold(db, eligible, return_lines, flag)
        return None
    return eligible


def _store_day(transaction) -> tuple[str, str]:
    return transaction.store_id, str(transaction.business_date)[:10]


async def original_sales(db, returns) -> dict[str, CanonicalTransaction]:
    """The sale each return or refund points at: a linked POS sale, or a Shopify order by store and id."""
    found: dict[str, CanonicalTransaction] = {}
    linked = {t.id: t.original_transaction_id for t in returns if t.original_transaction_id}
    for batch in chunks(set(linked.values())):
        rows = await db.execute(
            select(CanonicalTransaction).where(CanonicalTransaction.id.in_(batch))
        )
        by_id = {sale.id: sale for sale in rows.scalars()}
        found.update({rid: by_id[sid] for rid, sid in linked.items() if sid in by_id})
    refs = {
        (t.store_id, t.original_reference): t
        for t in returns
        if t.id not in linked and t.original_reference
    }
    if not refs:
        return found
    window = return_link_window(t.business_date for t in refs.values())
    for batch in chunks(refs):
        rows = await db.execute(
            select(CanonicalTransaction).where(
                CanonicalTransaction.transaction_type == "Order",
                CanonicalTransaction.business_date.between(*window),
                tuple_(CanonicalTransaction.store_id, CanonicalTransaction.payment_reference).in_(
                    batch
                ),
            )
        )
        orders = {(o.store_id, o.payment_reference): o for o in rows.scalars()}
        for key in batch:
            if key in orders:
                found[refs[key].id] = orders[key]
    return found


async def returns_against(db, sales) -> dict[str, str]:
    """Every stored return or refund of these sales (not only this run's), as return id -> sale id."""
    sales = list(sales)
    by_key = {
        (s.store_id, s.payment_reference): s.id for s in sales if s.transaction_type == "Order"
    }
    related: dict[str, str] = {}
    for batch in chunks([s.id for s in sales]):
        rows = await db.execute(
            select(CanonicalTransaction.id, CanonicalTransaction.original_transaction_id).where(
                CanonicalTransaction.original_transaction_id.in_(batch)
            )
        )
        related.update({rid: sid for rid, sid in rows})
    for batch in chunks(by_key):
        rows = await db.execute(
            select(
                CanonicalTransaction.id,
                CanonicalTransaction.store_id,
                CanonicalTransaction.original_reference,
            ).where(
                CanonicalTransaction.transaction_type == "Refund",
                tuple_(CanonicalTransaction.store_id, CanonicalTransaction.original_reference).in_(
                    batch
                ),
            )
        )
        related.update({rid: by_key[(store, ref)] for rid, store, ref in rows})
    return related
