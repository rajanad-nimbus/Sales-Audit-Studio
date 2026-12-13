"""Archive source deliveries, validate records, and create canonical transactions."""

import hashlib
import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from decimal import InvalidOperation

from model_base import utcnow
from sqlalchemy import and_, or_, select, text, tuple_

from apps.ingest.common import COMPOSITE_SCOPE_BATCH_SIZE, LINEAGE, REQUIRED, SIGN, VALID_TYPES
from apps.ingest.limits import event_time_window, return_link_window
from apps.ingest.manifests import validate_business_date
from apps.ingest.models import ReconciliationPolicy, SourceRecord
from apps.ingest.shopify import ingest as shopify_ingest
from apps.security.sensitive_data import (
    contains_sensitive_payment_data,
    mask_pan_value,
    redact_sensitive_fields,
)
from apps.store_days.freshness import invalidate_totals_many, lock_store_days
from apps.system.options import (
    credit_card_number_mask,
    credit_card_security_level,
    default_chain,
    max_backdated_transaction_days,
)
from apps.totals.currency import validate_currency
from apps.transactions import detail as transaction_detail
from apps.transactions.customer_attributes import (
    normalize_customer_attributes,
    redact_customer_attribute_payload,
    redact_customer_attributes,
)
from apps.transactions.customer_details import normalize_customer_details, redact_customer_details
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from apps.transactions.references import normalize_user_references

STRING_FIELD_LIMITS = {
    "source_record_id": 255,
    "store_id": 50,
    "chain_id": 100,
    "banner_id": 100,
    "customer_id": 100,
    "customer_identification_type": 50,
    "register_id": 50,
    "transaction_number": 30,
    "cashier_id": 100,
    "salesperson_id": 100,
    "channel_id": 50,
    "tender_type": 50,
    "payment_reference": 255,
    "settlement_reference": 255,
    "source_transaction_group_id": 255,
}


@dataclass(slots=True)
class IngestResult:
    """Accumulated persistence effects for one source delivery."""

    stats: dict[str, int] = dataclass_field(
        default_factory=lambda: {
            "received": 0,
            "archived": 0,
            "duplicates_skipped": 0,
            "quarantined": 0,
            "canonical_created": 0,
        }
    )
    changed_days: set[tuple[str, str]] = dataclass_field(default_factory=set)
    return_reference_keys: set[tuple[str, str, str]] = dataclass_field(default_factory=set)


@dataclass(slots=True)
class PreparedRecord:
    """Validated and serialized delivery record ready for transactional persistence."""

    record: dict
    payload: bytes
    digest: str
    record_id: str
    legacy_digest: str
    parsed: dict | None
    parse_error: str | None
    source_event_time: datetime | None = None


def prepare_record(source: str, record: dict, mask_character: str = "•") -> PreparedRecord:
    """Serialize, identify, and validate one incoming record without database access."""
    safe_record = redact_sensitive_fields(record, mask_character)
    details = safe_record.get("details") if isinstance(safe_record.get("details"), dict) else None
    for container in (safe_record, details):
        if container is not None and "customer_attributes" in container:
            try:
                container["customer_attributes"] = redact_customer_attributes(
                    container["customer_attributes"], mask_character
                )
            except ValueError:
                # The parser will quarantine malformed attributes; keep their payload safe meanwhile.
                container["customer_attributes"] = redact_customer_attribute_payload(
                    container["customer_attributes"], mask_character
                )
    payload = json.dumps(safe_record, sort_keys=True, default=str).encode()
    identity = shopify_ingest.identity_payload(record) if source == "Shopify" else record
    identity_text = json.dumps(identity, sort_keys=True, default=str).encode()
    legacy_digest = hashlib.sha256(identity_text).hexdigest()
    safe_identity = redact_sensitive_fields(identity, mask_character)
    digest = hashlib.sha256(
        json.dumps(safe_identity, sort_keys=True, default=str).encode()
    ).hexdigest()
    supplied_id = record.get("source_record_id")
    record_id = (
        mask_pan_value(supplied_id, mask_character)
        if isinstance(supplied_id, str)
        and supplied_id.strip()
        and len(supplied_id) <= STRING_FIELD_LIMITS["source_record_id"]
        else f"unknown-{digest[:12]}"
    )
    parsed, parse_error = None, None
    try:
        parsed = parse(source, record)
        if not parsed.get("manifest"):
            parsed["settlement_date"] = parse_settlement_date(record, parsed["ts"])
    except ValueError as exc:
        parse_error = str(exc)
    return PreparedRecord(
        record,
        payload,
        digest,
        record_id,
        legacy_digest,
        parsed,
        parse_error,
        parsed.get("ts") if parsed else None,
    )


def parse_settlement_date(record: dict, event_timestamp: datetime) -> str:
    """Normalize an optional settlement date, defaulting to the event's UTC date."""
    settled_on = record.get("settled_on")
    try:
        if settled_on in (None, ""):
            return event_timestamp.date().isoformat()
        return datetime.fromisoformat(str(settled_on).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raise ValueError("settled_on is not ISO-8601") from None


async def lock_delivery_store_days(db, prepared: list[PreparedRecord]):
    """Lock valid store days in deterministic order before delivery persistence."""
    keys = {
        (
            prepared_record.record.get("store_id"),
            prepared_record.parsed.get("business_date")
            or prepared_record.parsed["ts"].date().isoformat(),
        )
        for prepared_record in prepared
        if prepared_record.parsed
        and isinstance(prepared_record.record.get("store_id"), str)
        and prepared_record.record.get("store_id")
    }
    return await lock_store_days(db, keys)


async def load_prior_record_hashes(
    db,
    source: str,
    prepared: list[PreparedRecord],
) -> dict[str, set[str]]:
    """Lock record identities and load existing payload hashes in bounded queries."""
    record_ids = {prepared_record.record_id for prepared_record in prepared}
    await lock_source_record_identities(db, source, record_ids)
    prior_hashes: dict[str, set[str]] = defaultdict(set)
    ordered_ids = sorted(record_ids)
    for offset in range(0, len(ordered_ids), 500):
        result = await db.execute(
            select(SourceRecord.source_record_id, SourceRecord.payload_hash).where(
                SourceRecord.source_system == source,
                SourceRecord.source_record_id.in_(ordered_ids[offset : offset + 500]),
            )
        )
        for record_id, digest in result.all():
            prior_hashes[record_id].add(digest)
    return prior_hashes


def persist_prepared_records(
    db,
    source,
    delivery_id,
    prepared: list[PreparedRecord],
    prior_hashes,
    days,
    mask_character: str = "•",
    primary_chain: str | None = None,
    banner_ids: dict[str, str] | None = None,
) -> IngestResult:
    """Apply idempotency, archive accepted records, and create canonical transactions."""
    result = IngestResult()
    for prepared_record in prepared:
        record = prepared_record.record
        record_id = prepared_record.record_id
        digest = prepared_record.digest
        result.stats["received"] += 1
        prior = prior_hashes[record_id]
        if digest in prior or prepared_record.legacy_digest in prior:
            result.stats["duplicates_skipped"] += 1
            continue
        archived = archive_source_record(db, source, delivery_id, prepared_record, prior)
        if archived is None:
            result.stats["quarantined"] += 1
            continue
        source_record, parsed = archived
        result.stats["archived"] += 1
        store_id = record.get("store_id")
        business_date = parsed.get("business_date") or parsed["ts"].date().isoformat()
        day_key = (store_id, business_date) if isinstance(store_id, str) else None
        if day_key in days:
            result.changed_days.add(day_key)
        if parsed.get("manifest"):
            continue
        transaction = create_canonical_transaction(
            db,
            source,
            record,
            parsed,
            source_record,
            mask_character,
            primary_chain,
            (banner_ids or {}).get(store_id),
        )
        collect_return_reference(result.return_reference_keys, record, transaction)
        source_record.status, source_record.extracted_at = "Processed", utcnow()
        result.stats["canonical_created"] += 1
    return result


def archive_source_record(db, source, delivery_id, prepared_record: PreparedRecord, prior):
    """Archive one new payload or record a quarantine reason, returning parsed valid data."""
    reason = None
    parsed = prepared_record.parsed
    if prior:
        reason, parsed = "Conflicting resubmission: same record id, different payload", None
    elif prepared_record.parse_error is not None:
        reason, parsed = prepared_record.parse_error, None
    source_record = SourceRecord(
        id=str(uuid.uuid4()),
        source_system=source,
        source_version="1.0",
        source_record_id=prepared_record.record_id,
        delivery_id=delivery_id,
        payload=prepared_record.payload,
        payload_hash=prepared_record.digest,
        received_at=utcnow(),
        source_event_time=(
            prepared_record.source_event_time or (parsed["ts"] if parsed else utcnow())
        ),
        status="Quarantined" if reason else "Archived",
        quarantine_reason=reason,
    )
    db.add(source_record)
    prior.add(prepared_record.digest)
    return None if reason else (source_record, parsed)


def create_canonical_transaction(
    db,
    source,
    record,
    parsed,
    source_record,
    mask_character="•",
    primary_chain=None,
    mapped_banner=None,
):
    """Create a canonical transaction and persist its validated transaction details."""
    timestamp = parsed["ts"]
    transaction = CanonicalTransaction(
        id=str(uuid.uuid4()),
        business_date=parsed.get("business_date") or timestamp.date().isoformat(),
        transaction_date=timestamp,
        event_timestamp=timestamp,
        processing_timestamp=utcnow(),
        settlement_date=parsed["settlement_date"],
        transaction_type=record["record_type"],
        source_lineage=LINEAGE[source],
        currency=record.get("currency", "USD"),
        signed_amount=SIGN[record["record_type"]] * parsed["amount"],
        store_id=record["store_id"],
        chain_id=record.get("chain_id") or parsed.get("chain_id") or primary_chain,
        banner_id=record.get("banner_id") or parsed.get("banner_id") or mapped_banner,
        customer_id=parsed.get("customer_id") or record.get("customer_id") or None,
        customer_identification_type=record.get("customer_identification_type") or None,
        customer_details=redact_customer_details(parsed.get("customer_details"), mask_character),
        customer_attributes=redact_customer_attributes(
            parsed.get("customer_attributes"), mask_character
        ),
        paid_out_details=redact_sensitive_fields(
            {
                key: value
                for key, value in (record.get("details") or {}).items()
                if key
                in {
                    "vendor_number",
                    "vendor_invoice_number",
                    "proof_of_delivery_number",
                    "payment_reference_number",
                }
            },
            mask_character,
        ),
        user_references=redact_sensitive_fields(parsed.get("user_references"), mask_character),
        register_id=record.get("register_id"),
        transaction_number=record.get("transaction_number"),
        source_transaction_group_id=mask_pan_value(
            record.get("source_transaction_group_id"), mask_character
        ),
        cashier_id=record.get("cashier_id"),
        salesperson_id=record.get("salesperson_id"),
        channel_id=record.get("channel_id") or "store",
        tender_type=record.get("tender_type"),
        payment_reference=mask_pan_value(record.get("payment_reference"), mask_character),
        settlement_reference=mask_pan_value(record.get("settlement_reference"), mask_character),
        source_record_id=source_record.id,
        reconciliation_status="Unmatched",
        disposition="Open",
    )
    db.add(transaction)
    store_detail(db, transaction, parsed.get("detail"), mask_character)
    return transaction


def collect_return_reference(reference_keys, record, transaction) -> None:
    """Collect references needed to link newly ingested sales and returns."""
    if record["record_type"] == "Sale":
        for reference in (record.get("source_record_id"), record.get("payment_reference")):
            if isinstance(reference, str) and reference:
                reference_keys.add((transaction.store_id, reference, transaction.business_date))
    elif record["record_type"] == "Return" and transaction.original_reference:
        reference_keys.add(
            (transaction.store_id, transaction.original_reference, transaction.business_date)
        )


async def lock_source_record_identities(db, source: str, record_ids: set[str]) -> None:
    """Serialize duplicate checks for each source identity, even across business dates."""
    if db.get_bind().dialect.name != "postgresql":
        return
    ordered_ids = sorted(record_ids)
    for offset in range(0, len(ordered_ids), 500):
        identity_keys = [
            f"source-record:{source}:{record_id}"
            for record_id in ordered_ids[offset : offset + 500]
        ]
        await db.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtextextended(identity_key, 0)) "
                "FROM unnest(CAST(:identity_keys AS text[])) AS lock_keys(identity_key) "
                "ORDER BY identity_key"
            ),
            {"identity_keys": identity_keys},
        )


def parse(source: str, rec: dict) -> dict:
    if source not in VALID_TYPES:
        raise ValueError(f"unknown source_system {source}")
    validate_source_identifiers(rec)
    validate_currency(rec.get("currency", "USD"))
    if source in {"POSControl", "OMSControl"}:
        return parse_manifest(rec)
    cashier = rec.get("cashier_id")
    if cashier is not None and not cashier.strip():
        raise ValueError("cashier_id must not be blank")
    salesperson = rec.get("salesperson_id")
    if salesperson is not None and (not salesperson.strip() or salesperson != salesperson.strip()):
        raise ValueError("salesperson_id must not be blank or have surrounding whitespace")
    customer_id_type = rec.get("customer_identification_type")
    if customer_id_type is not None and (
        not customer_id_type.strip() or customer_id_type != customer_id_type.strip()
    ):
        raise ValueError(
            "customer_identification_type must not be blank or have surrounding whitespace"
        )
    if source == "Shopify":
        parsed = shopify_ingest.parse(rec)
    else:
        parsed = parse_transaction(source, rec)
    parsed["business_date"] = resolve_business_date(rec, parsed["ts"])
    return parsed


def resolve_business_date(record: dict, event_timestamp: datetime) -> str:
    """Honor the source-assigned retail business date; fall back to the event's local date."""
    supplied = record.get("business_date")
    if supplied in (None, ""):
        return event_timestamp.date().isoformat()
    try:
        return validate_business_date(supplied)
    except (ValueError, TypeError):
        raise ValueError("business_date must use YYYY-MM-DD") from None


def validate_source_identifiers(rec: dict) -> None:
    """Validate required and optional identifier fields against database constraints."""
    for field in ("source_record_id", "store_id"):
        value = rec.get(field)
        if (
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or len(value) > STRING_FIELD_LIMITS[field]
        ):
            raise ValueError(
                f"{field} must be a non-empty string without surrounding whitespace and at most "
                f"{STRING_FIELD_LIMITS[field]} characters"
            )
    for field, max_length in STRING_FIELD_LIMITS.items():
        value = rec.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > max_length):
            raise ValueError(f"{field} must be a string of at most {max_length} characters")


def parse_manifest(rec: dict) -> dict:
    """Validate a POS or OMS control manifest and return its canonical values."""
    need = ["source_record_id", "business_date", "store_id", "declared_count", "declared_total"]
    missing = [key for key in need if rec.get(key) in (None, "")]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")
    try:
        raw_count = rec["declared_count"]
        if isinstance(raw_count, bool):
            raise ValueError("declared_count must be a non-negative integer")
        if isinstance(raw_count, str):
            if not raw_count.isdecimal():
                raise ValueError("declared_count must be a non-negative integer")
            count = int(raw_count)
        elif isinstance(raw_count, int):
            count = raw_count
        else:
            raise ValueError("declared_count must be a non-negative integer")
        if not 0 <= count <= 2**63 - 1:
            raise ValueError("declared_count must be a non-negative 64-bit integer")
        business_date = validate_business_date(rec["business_date"])
        total = transaction_detail.cent_value(rec["declared_total"], "declared_total")
        if abs(total) > transaction_detail.MAX_MONEY:
            raise ValueError("invalid manifest values")
        return {
            "manifest": True,
            "business_date": business_date,
            "count": count,
            "total": total,
            "ts": datetime.fromisoformat(f"{business_date}T00:00:00+00:00"),
        }
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        raise ValueError("invalid manifest values") from None


def parse_transaction(source: str, rec: dict) -> dict:
    """Validate a POS-family transaction and parse its amount, timestamp, and details."""
    missing = [k for k in REQUIRED if rec.get(k) in (None, "")]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")
    if not isinstance(rec["record_type"], str) or rec["record_type"] not in VALID_TYPES[source]:
        raise ValueError(f"invalid record_type {rec['record_type']} for {source}")
    amount = transaction_detail.cent_value(rec["amount"], "amount")
    if amount < 0:
        raise ValueError("amount must not be negative")
    if amount == 0 and source not in {"POS", "OMS"}:
        raise ValueError("amount must be positive")
    if amount > transaction_detail.MAX_MONEY:
        raise ValueError("amount exceeds supported precision")
    try:
        ts = datetime.fromisoformat(str(rec["event_time"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("event_time is not ISO-8601") from exc
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    try:
        detail = transaction_detail.extract(rec, SIGN[rec["record_type"]])
    except (ValueError, InvalidOperation, OverflowError) as exc:
        raise ValueError(f"invalid transaction detail: {exc}") from exc
    source_details = rec.get("details") if isinstance(rec.get("details"), dict) else {}
    return {
        "amount": amount,
        "ts": ts,
        "detail": detail,
        "customer_attributes": normalize_customer_attributes(
            rec.get("customer_attributes") or source_details.get("customer_attributes")
        ),
        "customer_details": normalize_customer_details(
            rec.get("customer_details") or source_details.get("customer_details")
        ),
        "user_references": normalize_user_references(rec.get("user_references")),
    }


def store_detail(db, tx: CanonicalTransaction, detail: dict | None, mask_character="•") -> None:
    """Persist the lines, tax, discounts and tenders of a transaction and record whether they add up to its amount."""
    if not detail:
        return
    for ln in detail["lines"]:
        ln["source_attributes"] = redact_sensitive_fields(ln["source_attributes"], mask_character)
        db.add(TransactionLine(id=str(uuid.uuid4()), transaction_id=tx.id, **ln))
    for t in detail["taxes"]:
        db.add(TransactionTax(id=str(uuid.uuid4()), transaction_id=tx.id, **t))
    for d in detail["discounts"]:
        db.add(TransactionDiscount(id=str(uuid.uuid4()), transaction_id=tx.id, **d))
    tx.original_reference = mask_pan_value(detail["original_reference"], mask_character)
    tx.return_reason = detail["return_reason"]
    for tender in detail["tenders"]:
        tender["reference"] = mask_pan_value(tender["reference"], mask_character)
        tender["authorization"] = mask_pan_value(tender["authorization"], mask_character)
        tender["source_attributes"] = redact_sensitive_fields(
            tender["source_attributes"], mask_character
        )
        db.add(TransactionTender(id=str(uuid.uuid4()), transaction_id=tx.id, **tender))
    tx.detail_status = transaction_detail.check(detail, tx.signed_amount)["status"]


async def link_returns(db, reference_keys: set[tuple[str, str, str]]) -> int:
    """Link returns affected by this delivery's sale or return references.

    Each key is (store, reference, business date of the sale or return that carried it).
    """
    if not reference_keys:
        return 0

    allow_cross_store = bool(
        await db.scalar(
            select(ReconciliationPolicy.allow_cross_store_returns)
            .where(ReconciliationPolicy.active.is_(True))
            .order_by(ReconciliationPolicy.updated_at.desc(), ReconciliationPolicy.id.desc())
            .limit(1)
        )
    )

    linked = 0
    return_page_size = 500
    reference_batch_size = COMPOSITE_SCOPE_BATCH_SIZE
    ordered_keys = sorted(reference_keys)

    for offset in range(0, len(ordered_keys), reference_batch_size):
        batch_keys = ordered_keys[offset : offset + reference_batch_size]
        last_id = ""
        while True:
            pending = await load_pending_return_page(
                db, batch_keys, last_id, return_page_size, allow_cross_store=allow_cross_store
            )
            if not pending:
                break
            last_id = pending[-1].id
            linked += await link_return_page(db, pending, allow_cross_store=allow_cross_store)
    return linked


async def load_pending_return_page(
    db, batch_keys, last_id: str, page_size: int, *, allow_cross_store: bool = False
):
    """Load the next locked page of unlinked returns for a reference batch."""
    pairs = {(store_id, reference) for store_id, reference, _ in batch_keys}
    reference_condition = (
        CanonicalTransaction.original_reference.in_({reference for _, reference in pairs})
        if allow_cross_store
        else tuple_(CanonicalTransaction.store_id, CanonicalTransaction.original_reference).in_(
            sorted(pairs)
        )
    )
    first_date, last_date = return_link_window(business_date for *_, business_date in batch_keys)
    query = (
        select(CanonicalTransaction)
        .where(
            CanonicalTransaction.transaction_type == "Return",
            CanonicalTransaction.original_reference.is_not(None),
            CanonicalTransaction.original_transaction_id.is_(None),
            CanonicalTransaction.id > last_id,
            CanonicalTransaction.business_date.between(first_date, last_date),
            reference_condition,
        )
        .order_by(CanonicalTransaction.id)
        .limit(page_size)
        .with_for_update()
    )
    return (await db.execute(query)).scalars().all()


def return_candidate_query(reference_keys: set[tuple[str, str]], window: tuple[str, str]):
    """Build the ordered candidate scan used to find earliest matching sales in a date window."""
    conditions = [
        and_(
            CanonicalTransaction.store_id == store_id,
            source_reference_condition(reference),
        )
        for store_id, reference in reference_keys
    ]
    return (
        select(CanonicalTransaction, SourceRecord.source_record_id)
        .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
        .where(
            CanonicalTransaction.transaction_type == "Sale",
            CanonicalTransaction.business_date.between(*window),
            # The same window in event time keeps the scan on the store/type/event-time index,
            # read in order and stopped early, instead of sorting every sale in the window.
            CanonicalTransaction.event_timestamp.between(*event_time_window(window)),
            or_(*conditions),
        )
        .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
        .execution_options(yield_per=500)
    )


def source_reference_condition(reference: str):
    """Match exact source references and RTLOG's stable split/qualification suffixes."""
    conditions = [
        SourceRecord.source_record_id == reference,
        CanonicalTransaction.payment_reference == reference,
    ]
    if reference.startswith("RTLOG-"):
        conditions.append(
            SourceRecord.source_record_id.startswith(reference + "-", autoescape=True)
        )
    return or_(*conditions)


def cross_store_return_candidate_query(
    keys: set[tuple[str, str, str]], window: tuple[str, str]
):
    """Find exact-reference sales from the same source system in other Stores."""
    conditions = [
        and_(
            CanonicalTransaction.store_id != store_id,
            SourceRecord.source_system == source_system,
            source_reference_condition(reference),
        )
        for store_id, reference, source_system in keys
    ]
    return (
        select(CanonicalTransaction, SourceRecord.source_record_id, SourceRecord.source_system)
        .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
        .where(
            CanonicalTransaction.transaction_type == "Sale",
            CanonicalTransaction.business_date.between(*window),
            or_(*conditions),
        )
        .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
        .execution_options(yield_per=500)
    )


def rtlog_reference_alias(source_record_id: str | None) -> str | None:
    """Return the base POS transaction reference from a qualified or split RTLOG identity."""
    if not source_record_id or not source_record_id.startswith("RTLOG-"):
        return None
    identity = source_record_id
    split_side = identity.endswith(("-R", "-S"))
    if identity.endswith(("-R", "-S")):
        identity = identity[:-2]
    base, marker, digest = identity.rpartition("-P")
    if (
        marker
        and len(digest) == 16
        and all(character in "0123456789abcdef" for character in digest)
    ):
        return base
    if split_side and source_record_id.endswith("-S"):
        return identity
    return None


async def link_return_page(
    db, pending: list[CanonicalTransaction], *, allow_cross_store: bool = False
) -> int:
    """Stream candidate sales and link each pending return to the earliest match."""
    returns_by_reference: dict[tuple[str, str], list[CanonicalTransaction]] = defaultdict(list)
    remaining = 0
    for return_transaction in pending:
        if (
            return_transaction.original_transaction_id is None
            and return_transaction.original_reference
        ):
            key = (return_transaction.store_id, return_transaction.original_reference)
            returns_by_reference[key].append(return_transaction)
            remaining += 1
    if not returns_by_reference:
        return 0
    window = return_link_window(transaction.business_date for returns in returns_by_reference.values() for transaction in returns)
    candidates = await db.stream(return_candidate_query(set(returns_by_reference), window))
    linked = 0
    qualified_keys = {key for key in returns_by_reference if key[1].startswith("RTLOG-")}
    exact_sales: dict[tuple[str, str], dict[str, CanonicalTransaction]] = defaultdict(dict)
    qualified_sales: dict[tuple[str, str], dict[str, CanonicalTransaction]] = defaultdict(dict)
    try:
        async for sale, source_record_id in candidates:
            references = {source_record_id, sale.payment_reference} - {None, ""}
            for reference in references:
                key = (sale.store_id, reference)
                if key in returns_by_reference:
                    if key in qualified_keys:
                        exact_sales[key].setdefault(sale.id, sale)
                    else:
                        for return_transaction in returns_by_reference[key]:
                            if return_transaction.original_transaction_id is None:
                                return_transaction.original_transaction_id = sale.id
                                linked += 1
                                remaining -= 1
            alias = rtlog_reference_alias(source_record_id)
            if alias:
                key = (sale.store_id, alias)
                if key in qualified_keys:
                    qualified_sales[key].setdefault(sale.id, sale)
            if remaining == 0 and not qualified_keys:
                break
    finally:
        await candidates.close()
    for key in qualified_keys:
        matching_returns = returns_by_reference[key]
        qualified = qualified_sales.get(key, {})
        exact = exact_sales.get(key, {})
        if qualified:
            matches = {**exact, **qualified}
            if len(matches) != 1:
                continue
            sale = next(iter(matches.values()))
        elif exact:
            # Preserve the established earliest-match behavior for exact source/payment references.
            sale = next(iter(exact.values()))
        else:
            continue
        for return_transaction in matching_returns:
            if return_transaction.original_transaction_id is None:
                return_transaction.original_transaction_id = sale.id
                linked += 1
                remaining -= 1
        if remaining == 0:
            break
    if allow_cross_store and remaining:
        linked += await link_unambiguous_cross_store_returns(db, returns_by_reference)
    return linked


async def link_unambiguous_cross_store_returns(db, returns_by_reference) -> int:
    """Link only unique exact references, without crossing source systems."""
    pending = [
        transaction
        for returns in returns_by_reference.values()
        for transaction in returns
        if transaction.original_transaction_id is None
    ]
    if not pending:
        return 0
    return_sources = (
        await db.execute(
            select(SourceRecord.id, SourceRecord.source_system).where(
                SourceRecord.id.in_(
                    {row.source_record_id for row in pending if row.source_record_id}
                )
            )
        )
    ).all()
    source_system_by_id = {source_id: source_system for source_id, source_system in return_sources}
    returns_by_exact_key = defaultdict(list)
    for row in pending:
        source_system = source_system_by_id.get(row.source_record_id)
        reference = (row.original_reference or "").strip()
        if source_system and reference:
            returns_by_exact_key[(row.store_id, reference, source_system)].append(row)
    if not returns_by_exact_key:
        return 0

    window = return_link_window(row.business_date for rows in returns_by_exact_key.values() for row in rows)
    candidates = await db.stream(
        cross_store_return_candidate_query(set(returns_by_exact_key), window)
    )
    sales_by_key: dict[tuple[str, str, str], dict[str, CanonicalTransaction]] = defaultdict(dict)
    try:
        async for sale, sale_source_id, sale_source_system in candidates:
            for key in returns_by_exact_key:
                store_id, reference, source_system = key
                if (
                    sale.store_id != store_id
                    and sale_source_system == source_system
                    and (
                        sale_source_id == reference
                        or sale.payment_reference == reference
                        or rtlog_reference_alias(sale_source_id) == reference
                    )
                ):
                    sales_by_key[key][sale.id] = sale
    finally:
        await candidates.close()

    linked = 0
    for key, returns in returns_by_exact_key.items():
        matches = sales_by_key.get(key, {})
        if len(matches) != 1:
            continue
        sale_id = next(iter(matches))
        for row in returns:
            if row.original_transaction_id is None:
                row.original_transaction_id = sale_id
                linked += 1
    return linked


async def ingest(db, source: str, delivery_id: str, records: list[dict]) -> dict:
    mask_character = await credit_card_number_mask(db)
    primary_chain = await default_chain(db)
    from apps.transactions.store_context import store_banner_ids

    banner_ids = await store_banner_ids(
        db,
        {
            record.get("store_id")
            for record in records
            if isinstance(record.get("store_id"), str)
        },
    )
    prepared = [prepare_record(source, record, mask_character) for record in records]
    if await credit_card_security_level(db) == "Block":
        for item in prepared:
            if contains_sensitive_payment_data(item.record):
                item.parse_error = (
                    "Cardholder data is blocked by the configured card security policy"
                )
                item.parsed = None
    if source in {"POS", "Shopify"}:
        max_age_days = await max_backdated_transaction_days(db)
        if max_age_days is not None:
            today = utcnow().date()
            for item in prepared:
                if item.parsed and not item.parsed.get("manifest"):
                    event_date = item.parsed["ts"].astimezone(UTC).date()
                    age_days = (today - event_date).days
                    if age_days > max_age_days:
                        item.parse_error = (
                            f"Transaction is {age_days} days old; configured maximum backdated "
                            f"age is {max_age_days} days"
                        )
                        item.parsed = None
    days = await lock_delivery_store_days(db, prepared)
    prior_hashes = await load_prior_record_hashes(db, source, prepared)
    result = persist_prepared_records(
        db,
        source,
        delivery_id,
        prepared,
        prior_hashes,
        days,
        mask_character,
        primary_chain,
        banner_ids,
    )
    if source == "Shopify":
        from apps.cases.shopify_revision_review import create_revision_cases

        result.stats["revision_cases_created"] = await create_revision_cases(db, delivery_id)
    await invalidate_totals_many(db, [days[key] for key in sorted(result.changed_days)], "ingest")
    await db.flush()
    result.stats["returns_linked"] = await link_returns(db, result.return_reference_keys)
    return result.stats
