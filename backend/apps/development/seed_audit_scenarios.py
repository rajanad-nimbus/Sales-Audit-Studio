"""Load supported evaluation scenarios into isolated demo store days.

Run from backend with the application DATABASE_URL. Existing demo cases are skipped.
"""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from database import async_session
from integrations.ontology import ontology
from sqlalchemy import select, text

from apps.audit.models import AuditEvent
from apps.cases.models import Case, ExceptionTransaction, Recommendation
from apps.cases.models import Exception as AuditException
from apps.controls.foundation.models import FoundationReference, StoreLocationTrait
from apps.controls.rules.models import ConfiguredAuditRule
from apps.ingest.common import LINEAGE
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.store_days.duplicates import FINGERPRINT_MATCH_BASIS
from apps.store_days.models import AuditTotal, StoreDay
from apps.totals.models import AuditTotalDefinition  # noqa: F401 - register foreign key metadata
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)

EXTRA = ()
DAY = "2026-10-01"
SHOPIFY_REVISION_CONFLICT_REASON = "Conflicting resubmission: same record id, different payload"


async def ensure_demo_store_day(
    db, *, store_id: str, business_date: str, day_config: dict | None = None
) -> tuple[StoreDay, bool]:
    """Ensure each seeded case has a navigable, open Store Day without inventing totals."""
    store_day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == store_id, StoreDay.business_date == business_date
            )
        )
    ).scalar_one_or_none()
    if store_day is not None:
        return store_day, False

    config = day_config or {}
    store_day = StoreDay(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"zet-sa-demo-store-day:{store_id}:{business_date}")),
        store_id=store_id,
        business_date=business_date,
        status=config.get("status", "Auditing" if day_config else "Open"),
        audit_version=config.get("audit_version", 0),
        totals_stale=config.get("totals_stale", day_config is None),
    )
    db.add(store_day)
    await db.flush()
    return store_day, True


async def ensure_successful_split_tender_demo(db) -> bool:
    """Seed a source-complete transaction that demonstrates balanced split tender."""
    from integrations.ontology.ontology_integration import integration

    transaction_id = "DEMO-TX-SPLIT-001"
    existing = await db.get(CanonicalTransaction, transaction_id)
    if existing is None:
        if not integration.status()["ready"]:
            await integration.refresh()
        if not integration.status()["ready"]:
            raise RuntimeError(
                "An approved Sales Audit rule release is required before seeding the successful transaction scenario"
            )
    store_id, business_date = "DEMO-SPLIT-TENDER", "2026-10-01"
    occurred_at = datetime(2026, 10, 1, 11, 30, tzinfo=UTC)
    changed = existing is None
    store_day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == store_id, StoreDay.business_date == business_date
            )
        )
    ).scalar_one_or_none()
    if store_day is None:
        db.add(
            StoreDay(
                id="DEMO-DAY-SPLIT-001",
                store_id=store_id,
                business_date=business_date,
                status="Open",
                audit_version=0,
            )
        )
        changed = True

    changed = (
        await ensure_demo_foundation_reference(
            db,
            category="Store",
            code=store_id,
            name="Synthetic Split Tender Store",
            active=True,
            attributes={"demo": True, "expected_pos_registers": ["REG-01"]},
            updated_at=occurred_at,
        )
        or changed
    )
    changed = (
        await ensure_demo_foundation_reference(
            db,
            category="Product",
            code="DEMO-ITEM-001",
            name="Synthetic split-tender demo item",
            active=True,
            attributes={"demo": True},
            updated_at=occurred_at,
        )
        or changed
    )

    marker = (
        await db.execute(
            select(RegisterEvent).where(
                RegisterEvent.source_record_id == "POS-DAY-CLOSE-DEMO-SPLIT-001"
            )
        )
    ).scalar_one_or_none()
    if marker is None:
        db.add(
            RegisterEvent(
                id="DEMO-EVENT-SPLIT-CLOSE-001",
                source_record_id="POS-DAY-CLOSE-DEMO-SPLIT-001",
                source_format="demo",
                store_id=store_id,
                business_date=business_date,
                register_id="REG-01",
                event_time=datetime(2026, 10, 1, 22, tzinfo=UTC),
                event_type="day_close",
                transaction_number="1043",
                details={"synthetic": True},
                amount=Decimal("0.00"),
            )
        )
        changed = True
    elif marker.transaction_number != "1043":
        marker.transaction_number = "1043"
        changed = True

    source_id = "DEMO-SRC-SPLIT-001"
    payload = {
        "receipt_id": "R-DEMO-SPLIT-001",
        "transaction_id": transaction_id,
        "transaction_number": "1042",
        "payment_reference": "PAY-DEMO-SPLIT-001",
        "synthetic": True,
        "scenario": "balanced-multi-tender-sale",
        "lines": [
            {
                "line_no": 1,
                "item_code": "DEMO-ITEM-001",
                "quantity": "1",
                "unit_price": "20.00",
                "gross_amount": "20.00",
            }
        ],
        "tenders": [
            {
                "tender_type": "Card",
                "client_tender_code": "VISA",
                "tender_group": "CCARD",
                "tender_type_id": "3000",
                "amount": "12.00",
                "reference": "AUTH-DEMO-12",
            },
            {
                "tender_type": "Cash",
                "client_tender_code": "CASH",
                "tender_group": "CASH",
                "tender_type_id": "1000",
                "amount": "8.00",
                "reference": None,
            },
        ],
    }
    source_payload = json.dumps(payload).encode()
    source = await db.get(SourceRecord, source_id)
    if existing is None:
        db.add(
            SourceRecord(
                id=source_id,
                source_system="POS",
                source_version="demo",
                source_record_id="POS-RECEIPT-DEMO-SPLIT-001",
                delivery_id="DEMO-SPLIT-TENDER-20261001",
                payload=source_payload,
                payload_hash=hashlib.sha256(source_payload).hexdigest(),
                received_at=occurred_at,
                source_event_time=occurred_at,
                status="Processed",
            )
        )
    elif source is not None and source.payload != source_payload:
        source.payload = source_payload
        source.payload_hash = hashlib.sha256(source_payload).hexdigest()
        changed = True

    if existing is None:
        db.add(
            CanonicalTransaction(
                id=transaction_id,
                source_record_id=source_id,
                business_date=business_date,
                transaction_date=occurred_at,
                event_timestamp=occurred_at,
                processing_timestamp=occurred_at,
                settlement_date=business_date,
                transaction_type="Sale",
                source_lineage=LINEAGE["POS"],
                signed_amount=Decimal("20.00"),
                store_id=store_id,
                register_id="REG-01",
                cashier_id="CASHIER-104",
                channel_id="demo",
                tender_type="Card",
                payment_reference="PAY-DEMO-SPLIT-001",
                reconciliation_status="Unmatched",
                transaction_number="1042",
                detail_status="Balanced",
            )
        )
        db.add(
            TransactionLine(
                id="DEMO-LINE-SPLIT-001",
                transaction_id=transaction_id,
                line_no=1,
                item_code="DEMO-ITEM-001",
                description="Synthetic split-tender demo item",
                quantity=Decimal("1"),
                unit_price=Decimal("20.00"),
                gross_amount=Decimal("20.00"),
                tax_amount=Decimal("0.00"),
            )
        )
        db.add(
            AuditEvent(
                id="DEMO-EVENT-SPLIT-001",
                event_type="DEMO_TRANSACTION_CREATED",
                actor="demo.seed",
                object_type="Transaction",
                object_id=transaction_id,
                action_description="Synthetic balanced split-tender transaction loaded for review",
                after_state={"scenario": "balanced-multi-tender-sale", "synthetic": True},
                created_at=occurred_at,
            )
        )
    for tender in payload["tenders"]:
        tender_row_id = (
            "DEMO-TENDER-SPLIT-001" if tender["tender_type"] == "Card" else "DEMO-TENDER-SPLIT-002"
        )
        tender_row = await db.get(TransactionTender, tender_row_id)
        expected_fields = {
            "transaction_id": transaction_id,
            "tender_type": tender["tender_type"],
            "client_tender_code": tender["client_tender_code"],
            "amount": Decimal(tender["amount"]),
            "reference": tender["reference"],
            "source_attributes": {
                "tender_group": tender["tender_group"],
                "tender_type_id": tender["tender_type_id"],
            },
        }
        if tender_row is None:
            db.add(TransactionTender(id=tender_row_id, **expected_fields))
            changed = True
        else:
            for field, expected_value in expected_fields.items():
                if getattr(tender_row, field) != expected_value:
                    setattr(tender_row, field, expected_value)
                    changed = True
    if changed:
        await db.commit()

    processor_source_record_id = "DEMO-PRC-SPLIT-001"
    processor_exists = (
        await db.execute(
            select(CanonicalTransaction.id)
            .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
            .where(
                SourceRecord.source_system == "Processor",
                SourceRecord.source_record_id == processor_source_record_id,
            )
        )
    ).scalar_one_or_none()
    if processor_exists is None:
        from apps.ingest.service import ingest

        processor_result = await ingest(
            db,
            "Processor",
            "DEMO-SPLIT-TENDER-PROCESSOR-20261001",
            [
                {
                    "event_time": occurred_at.isoformat(),
                    "store_id": store_id,
                    "currency": "USD",
                    "payment_reference": "PAY-DEMO-SPLIT-001",
                    "source_record_id": processor_source_record_id,
                    "record_type": "Capture",
                    "amount": "12.00",
                    "settled_on": business_date,
                    "settlement_reference": "DEMO-SPLIT-TENDER-SETTLEMENT",
                }
            ],
        )
        if processor_result.get("canonical_created") != 1:
            raise RuntimeError("Could not seed the split-tender card capture")
        changed = True
        await db.commit()

    if existing is not None and not changed:
        return False

    from apps.ingest.reconciliation import reconcile

    await reconcile(db, business_date, store_ids={store_id})
    from apps.store_days.automation import run_store_day_agent

    await run_store_day_agent(db, business_date, store_ids={store_id})
    return changed


async def seed_successful_split_tender_demo() -> None:
    """Load only the standalone clean split-tender demo without reseeding other scenarios."""
    async with async_session() as db:
        created = await ensure_successful_split_tender_demo(db)
    print("LOADED" if created else "EXISTS", "DEMO-TX-SPLIT-001", flush=True)


async def ensure_exchange_demo(db) -> bool:
    """Seed one source-complete exchange pair users can inspect in Transaction detail."""
    store_id, business_date = "DEMO-EXCHANGE", "2026-10-01"
    occurred_at = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    group_id = "DEMO-POS-EXCHANGE-001"
    records = [
        {
            "id": "DEMO-TX-EXCHANGE-ORIGINAL",
            "source_id": "DEMO-SRC-EXCHANGE-ORIGINAL",
            "source_record_id": "POS-EXCHANGE-ORIGINAL",
            "type": "Sale",
            "amount": Decimal("10.00"),
            "event_time": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
            "reference": "PAY-DEMO-EXCHANGE-ORIGINAL",
            "group_id": None,
            "original_reference": None,
            "lines": [("DEMO-OLD-ITEM", "Original item", Decimal("1"), Decimal("10.00"))],
            "tenders": [("Cash", Decimal("10.00"))],
        },
        {
            "id": "DEMO-TX-EXCHANGE-RETURN",
            "source_id": "DEMO-SRC-EXCHANGE-RETURN",
            "source_record_id": "POS-EXCHANGE-001-RETURN",
            "type": "Return",
            "amount": Decimal("-10.00"),
            "event_time": occurred_at,
            "reference": "PAY-DEMO-EXCHANGE-RETURN",
            "group_id": group_id,
            "original_reference": "POS-EXCHANGE-ORIGINAL",
            "lines": [("DEMO-OLD-ITEM", "Returned item", Decimal("-1"), Decimal("10.00"))],
            "tenders": [("StoreCredit", Decimal("-10.00"))],
        },
        {
            "id": "DEMO-TX-EXCHANGE-SALE",
            "source_id": "DEMO-SRC-EXCHANGE-SALE",
            "source_record_id": "POS-EXCHANGE-001-SALE",
            "type": "Sale",
            "amount": Decimal("15.00"),
            "event_time": occurred_at,
            "reference": "PAY-DEMO-EXCHANGE-SALE",
            "group_id": group_id,
            "original_reference": None,
            "lines": [("DEMO-NEW-ITEM", "Replacement item", Decimal("1"), Decimal("15.00"))],
            "tenders": [("StoreCredit", Decimal("10.00")), ("Cash", Decimal("5.00"))],
        },
    ]
    changed = False
    _, store_day_created = await ensure_demo_store_day(
        db,
        store_id=store_id,
        business_date=business_date,
        day_config={"status": "Open", "audit_version": 0, "totals_stale": True},
    )
    changed = store_day_created or changed
    for category, code, name, attributes in (
        (
            "Store",
            store_id,
            "Synthetic Exchange Store",
            {"demo": True, "expected_pos_registers": ["REG-01"]},
        ),
        ("Product", "DEMO-OLD-ITEM", "Synthetic returned item", {"demo": True}),
        ("Product", "DEMO-NEW-ITEM", "Synthetic replacement item", {"demo": True}),
    ):
        changed = (
            await ensure_demo_foundation_reference(
                db,
                category=category,
                code=code,
                name=name,
                active=True,
                attributes=attributes,
                updated_at=occurred_at,
            )
            or changed
        )

    for record in records:
        transaction = await db.get(CanonicalTransaction, record["id"])
        if transaction is not None:
            if transaction.source_transaction_group_id != record["group_id"]:
                transaction.source_transaction_group_id = record["group_id"]
                changed = True
            continue
        payload = {
            "source_record_id": record["source_record_id"],
            "source_transaction_group_id": record["group_id"],
            "record_type": record["type"],
            "amount": str(abs(record["amount"])),
            "store_id": store_id,
            "business_date": business_date,
            "synthetic": True,
        }
        source_payload = json.dumps(payload, sort_keys=True).encode()
        db.add(
            SourceRecord(
                id=record["source_id"],
                source_system="POS",
                source_version="demo",
                source_record_id=record["source_record_id"],
                delivery_id="DEMO-EXCHANGE-20261001",
                payload=source_payload,
                payload_hash=hashlib.sha256(source_payload).hexdigest(),
                received_at=occurred_at,
                source_event_time=record["event_time"],
                status="Processed",
            )
        )
        await db.flush()
        transaction = CanonicalTransaction(
            id=record["id"],
            source_record_id=record["source_id"],
            source_transaction_group_id=record["group_id"],
            business_date=business_date,
            transaction_date=record["event_time"],
            event_timestamp=record["event_time"],
            processing_timestamp=occurred_at,
            settlement_date=business_date,
            transaction_type=record["type"],
            source_lineage=LINEAGE["POS"],
            signed_amount=record["amount"],
            store_id=store_id,
            register_id="REG-01",
            cashier_id="CASHIER-104",
            transaction_number="2042",
            channel_id="demo",
            tender_type=record["tenders"][0][0],
            payment_reference=record["reference"],
            original_reference=record["original_reference"],
            reconciliation_status="Unmatched",
            disposition="Open",
            detail_status="Balanced",
        )
        if record["original_reference"]:
            transaction.original_transaction_id = records[0]["id"]
        db.add(transaction)
        await db.flush()
        for line_no, (item_code, description, quantity, unit_price) in enumerate(
            record["lines"], 1
        ):
            db.add(
                TransactionLine(
                    id=f"{record['id']}-LINE-{line_no}",
                    transaction_id=record["id"],
                    line_no=line_no,
                    item_code=item_code,
                    description=description,
                    quantity=quantity,
                    unit_price=unit_price,
                    gross_amount=quantity * unit_price,
                    tax_amount=Decimal("0.00"),
                )
            )
        for tender_no, (tender_type, amount) in enumerate(record["tenders"], 1):
            db.add(
                TransactionTender(
                    id=f"{record['id']}-TENDER-{tender_no}",
                    transaction_id=record["id"],
                    tender_type=tender_type,
                    amount=amount,
                )
            )
        db.add(
            AuditEvent(
                id=f"{record['id']}-CREATED",
                event_type="DEMO_TRANSACTION_CREATED",
                actor="demo.seed",
                object_type="Transaction",
                object_id=record["id"],
                action_description="Synthetic transaction loaded for exchange review",
                after_state={"scenario": "cross-tender-exchange", "synthetic": True},
                created_at=record["event_time"],
            )
        )
        changed = True
    if changed:
        await db.flush()
    return changed


async def seed_exchange_demo() -> None:
    """Load only the synthetic exchange used to demonstrate source grouping."""
    async with async_session() as db:
        created = await ensure_exchange_demo(db)
        if created:
            await db.commit()
    print("LOADED" if created else "EXISTS", "DEMO-POS-EXCHANGE-001", flush=True)


def replace_codes(value, codes):
    """Namespace synthetic codes while preserving the same relationships in each fixture."""
    if isinstance(value, dict):
        return {key: replace_codes(item, codes) for key, item in value.items()}
    if isinstance(value, list):
        return [replace_codes(item, codes) for item in value]
    return codes.get(value, value) if isinstance(value, str) else value


def demo_case_type(scenario: dict) -> str:
    """Keep Finance posting references out of the Sales Audit work queue in demo data."""
    exception_type = scenario["exception_type"]
    if exception_type == "CONFIGURED_RULE_VARIANCE":
        rules = scenario.get("configured_rules", [])
        name = next(
            (rule.get("name", "").strip() for rule in rules if rule.get("name")),
            None,
        )
        return f"Rule breach: {name}" if name else "Configured rule variance"
    if exception_type in {"GL_VARIANCE", "MISSING_GL_POSTING"}:
        return "Finance posting reference"
    definition = ontology.get(exception_type)
    return definition["label"] if definition else "Sales Audit exception"


def demo_scenario_currency(scenario: dict) -> str | None:
    """Give synthetic monetary cases an explicit currency without masking mixed-currency data."""
    currencies = {
        currency
        for currency in (
            [record.get("currency") or "USD" for record in scenario.get("records", [])]
            + [total.get("currency") or "USD" for total in scenario.get("totals", [])]
        )
        if currency
    }
    if len(currencies) == 1:
        return currencies.pop()
    if not currencies:
        return scenario.get("currency") or "USD"
    return None


async def ensure_existing_demo_operator_ids(db, case_id: str, scenario: dict) -> bool:
    """Backfill Register/Cashier IDs onto transactions in cases seeded before those fields."""
    exception_ids = select(AuditException.id).where(AuditException.case_id == case_id)
    changed = False
    for record in scenario.get("records", []):
        transaction = (
            await db.execute(
                select(CanonicalTransaction)
                .join(
                    ExceptionTransaction,
                    ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                )
                .where(
                    ExceptionTransaction.exception_id.in_(exception_ids),
                    CanonicalTransaction.payment_reference == record.get("ref"),
                    CanonicalTransaction.signed_amount == Decimal(record["amount"]),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if transaction is None:
            continue
        for field in ("register_id", "cashier_id"):
            expected = record.get(field)
            if expected is not None and getattr(transaction, field) != expected:
                setattr(transaction, field, expected)
                changed = True
    return changed


async def ensure_existing_demo_tenders(db, case_id: str, scenario: dict) -> bool:
    """Backfill tender details added to a scenario after its demo case was seeded."""
    if scenario["id"] not in {
        "sku_not_found-pos-code-absent-from-applied-catalog",
        "sku_not_found-reference-updated-after-case-detection",
    }:
        return False
    record = scenario["records"][0]
    if not record.get("tenders"):
        return False
    exception_ids = select(AuditException.id).where(AuditException.case_id == case_id)
    transaction = (
        await db.execute(
            select(CanonicalTransaction)
            .join(
                ExceptionTransaction,
                ExceptionTransaction.transaction_id == CanonicalTransaction.id,
            )
            .where(
                ExceptionTransaction.exception_id.in_(exception_ids),
                CanonicalTransaction.payment_reference == record["ref"],
                CanonicalTransaction.signed_amount == Decimal(record["amount"]),
            )
        )
    ).scalar_one_or_none()
    if transaction is None:
        return False

    source = await db.get(SourceRecord, transaction.source_record_id)
    changed = False
    existing = (
        (
            await db.execute(
                select(TransactionTender).where(TransactionTender.transaction_id == transaction.id)
            )
        )
        .scalars()
        .all()
    )
    for expected in record["tenders"]:
        if any(
            row.tender_type == expected["type"]
            and row.amount == Decimal(expected["amount"])
            and row.reference == expected.get("reference")
            for row in existing
        ):
            continue
        db.add(
            TransactionTender(
                id=str(uuid.uuid4()),
                transaction_id=transaction.id,
                tender_type=expected["type"],
                amount=Decimal(expected["amount"]),
                reference=expected.get("reference"),
            )
        )
        changed = True

    if source is not None:
        payload = json.loads(source.payload)
        expected_payload = record.get("payload", {})
        if any(payload.get(key) != value for key, value in expected_payload.items()):
            payload.update(expected_payload)
            source.payload = json.dumps(payload).encode()
            source.payload_hash = hashlib.sha256(source.payload).hexdigest()
            changed = True
    if changed:
        await db.commit()
    return changed


async def ensure_demo_foundation_reference(
    db, *, category: str, code: str, name: str, active: bool, attributes: dict, updated_at
) -> bool:
    """Add a demo reference only when the shared Product or code is not already present."""
    existing = (
        await db.execute(
            select(FoundationReference.id).where(
                FoundationReference.category == category,
                FoundationReference.code == code,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False
    db.add(
        FoundationReference(
            id=str(uuid.uuid4()),
            category=category,
            code=code,
            name=name,
            active=active,
            attributes=attributes,
            updated_by="demo.seed",
            updated_at=updated_at,
        )
    )
    await db.flush()
    return True


async def ensure_demo_operator_references(
    db, *, key: str, scenario: dict, updated_at, case_store_id: str | None = None
) -> bool:
    """Seed isolated Store, Register, and Cashier references used by demo cases."""
    changed = False
    for field, category in (
        ("register_references", "Register"),
        ("cashier_references", "Cashier"),
        ("store_references", "Store"),
    ):
        for reference in scenario.get(field, []):
            row_updated_at = datetime.fromisoformat(
                reference.get("updated_at", updated_at.isoformat())
            )
            code = (
                case_store_id or f"DEMO-{key}" if reference.get("case_store") else reference["code"]
            )
            changed = (
                await ensure_demo_foundation_reference(
                    db,
                    category=category,
                    code=code,
                    name=f"Demo {key}: {reference['name']}",
                    active=reference.get("active", True),
                    attributes=reference.get("attributes", {}),
                    updated_at=row_updated_at,
                )
                or changed
            )
    return changed


async def ensure_demo_store_trait(db, *, store_id: str, location_trait: str) -> bool:
    """Reuse a demo location trait if an earlier partial seed already created it."""
    existing = (
        await db.execute(
            select(StoreLocationTrait.id).where(
                StoreLocationTrait.store_id == store_id,
                StoreLocationTrait.location_trait == location_trait,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False
    db.add(
        StoreLocationTrait(id=str(uuid.uuid4()), store_id=store_id, location_trait=location_trait)
    )
    await db.flush()
    return True


async def backfill_demo_store_days(db, scenarios: list[dict]) -> int:
    """Add missing Store Day records to already-loaded demo cases only."""
    added = 0
    for scenario in scenarios:
        if any(scenario.get(key) for key in EXTRA):
            continue
        key = hashlib.sha256(scenario["id"].encode()).hexdigest()[:16].upper()
        case = (
            await db.execute(select(Case).where(Case.case_number == f"DEMO-SC-{key}"))
        ).scalar_one_or_none()
        if case is None:
            continue
        _, created = await ensure_demo_store_day(
            db,
            store_id=case.store_id,
            business_date=case.business_date,
            day_config=scenario.get("store_day"),
        )
        added += int(created)
    if added:
        await db.flush()
    return added


async def ensure_demo_recommendation(db, case: Case, scenario: dict) -> bool:
    """Persist the scenario's explicit, review-gated system guidance for the demo UI."""
    if scenario.get("demo_agent_resolution"):
        return False
    action = scenario.get("expected_recommendation_action")
    if not action or scenario.get("exception_type") in {"GL_VARIANCE", "MISSING_GL_POSTING"}:
        return False
    existing = (
        await db.execute(select(Recommendation).where(Recommendation.case_id == case.id).limit(1))
    ).scalar_one_or_none()
    if existing is not None:
        if (
            not (existing.investigation_id or "").startswith("demo-scenario-")
            or existing.status != "Proposed"
        ):
            return False
        definition = ontology.get(scenario["exception_type"]) or {}
        disposition = definition.get("disposition") or []
        expected_disposition = disposition[0] if disposition else "Manual Review"
        expected_workflow = scenario.get("expected_recommendation_workflow")
        changed = False
        if existing.disposition_type != expected_disposition:
            existing.disposition_type = expected_disposition
            changed = True
        if existing.action_class != action:
            existing.action_class = action
            changed = True
        expected_confidence = "Low" if action == "Manual Review" else "Medium"
        if existing.confidence != expected_confidence:
            existing.confidence = expected_confidence
            changed = True
        if expected_workflow and existing.expected_workflow != expected_workflow:
            existing.expected_workflow = expected_workflow
            changed = True
        if changed:
            await db.flush()
            return True
        return False
    definition = ontology.get(scenario["exception_type"]) or {}
    disposition = definition.get("disposition") or []
    db.add(
        Recommendation(
            id=str(uuid.uuid4()),
            case_id=case.id,
            investigation_id=f"demo-scenario-{hashlib.sha256(scenario['id'].encode()).hexdigest()[:16]}",
            disposition_type=disposition[0] if disposition else "Manual Review",
            action_class=action,
            expected_workflow=scenario.get("expected_recommendation_workflow")
            or (
                disposition[3]
                if len(disposition) > 3
                else "Review the cited evidence before action."
            ),
            financial_impact=Decimal(scenario["amount"]),
            confidence="Low" if action == "Manual Review" else "Medium",
            status="Proposed",
        )
    )
    await db.flush()
    return True


async def ensure_demo_case_transaction_lineage(db, case: Case) -> bool:
    """Backfill the case-creation lineage used by transaction exception views."""
    linked_transactions = list(
        (
            await db.execute(
                select(CanonicalTransaction.id, CanonicalTransaction.currency)
                .join(
                    ExceptionTransaction,
                    ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                )
                .join(AuditException, AuditException.id == ExceptionTransaction.exception_id)
                .where(AuditException.case_id == case.id)
                .order_by(CanonicalTransaction.id)
            )
        ).all()
    )
    transaction_ids = [transaction_id for transaction_id, _currency in linked_transactions]
    currencies = {currency for _transaction_id, currency in linked_transactions if currency}
    changed = False
    if case.currency is None and len(currencies) == 1:
        case.currency = currencies.pop()
        changed = True

    created = await db.execute(
        select(AuditEvent.id)
        .where(AuditEvent.case_id == case.id, AuditEvent.event_type == "CASE_CREATED")
        .limit(1)
    )
    if created.scalar_one_or_none() is not None:
        if changed:
            await db.flush()
        return changed

    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="CASE_CREATED",
            actor="demo.seed",
            object_type="Case",
            object_id=case.id,
            case_id=case.id,
            action_description=f"Synthetic case created: {case.case_type}",
            after_state={
                "case_type": case.case_type,
                "store_id": case.store_id,
                "business_date": case.business_date,
                "transaction_ids": transaction_ids,
            },
        )
    )
    await db.flush()
    return True


async def ensure_demo_duplicate_resolution(db, case: Case, scenario: dict) -> bool:
    """Seed an explicitly synthetic, inspectable example of an exact-copy agent action."""
    resolution = scenario.get("demo_agent_resolution")
    if not isinstance(resolution, dict):
        return False
    records = scenario.get("records", [])
    original_index = resolution.get("original_record_index")
    copy_index = resolution.get("copy_record_index")
    if not (
        isinstance(original_index, int)
        and isinstance(copy_index, int)
        and original_index != copy_index
        and 0 <= original_index < len(records)
        and 0 <= copy_index < len(records)
    ):
        return False
    original_record, copy_record = records[original_index], records[copy_index]
    transactions = (
        (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.store_id == case.store_id,
                    CanonicalTransaction.business_date == case.business_date,
                    CanonicalTransaction.payment_reference.in_(
                        [original_record["ref"], copy_record["ref"]]
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    by_reference = {transaction.payment_reference: transaction for transaction in transactions}
    retained = by_reference.get(original_record["ref"])
    excluded = by_reference.get(copy_record["ref"])
    if retained is None or excluded is None:
        return False

    existing_event = (
        await db.execute(
            select(AuditEvent.id).where(
                AuditEvent.case_id == case.id,
                AuditEvent.event_type == "DUPLICATE_SALE_EXCLUDED",
            )
        )
    ).scalar_one_or_none()
    if existing_event is not None:
        return False

    changed = False
    resolved_exposure = scenario.get("demo_total_exposure")
    if resolved_exposure is not None and case.total_exposure != Decimal(resolved_exposure):
        case.total_exposure = Decimal(resolved_exposure)
        changed = True
    if case.status != "Closed" or case.investigation_status != "Auto-Resolved":
        case.status, case.investigation_status = "Closed", "Auto-Resolved"
        changed = True
    exception_rows = (
        (await db.execute(select(AuditException).where(AuditException.case_id == case.id)))
        .scalars()
        .all()
    )
    for exception in exception_rows:
        if exception.status != "Closed":
            exception.status = "Closed"
            changed = True
    if excluded.disposition != "Duplicate":
        excluded.disposition = "Duplicate"
        changed = True

    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="DUPLICATE_SALE_EXCLUDED",
            actor="store-day-agent",
            object_type="CanonicalTransaction",
            object_id=excluded.id,
            case_id=case.id,
            action_description=(
                "Store Day Agent confirmed an exact match across "
                f"{len(FINGERPRINT_MATCH_BASIS)} fingerprint checks, excluded the copy from "
                "Store Day totals, and closed the case."
            ),
            before_state={"disposition": copy_record.get("disposition") or "Open"},
            after_state={
                "original_transaction_id": retained.id,
                "copy_payment_reference": excluded.payment_reference,
                "original_payment_reference": retained.payment_reference,
                "matched_fields": list(FINGERPRINT_MATCH_BASIS),
                "synthetic": True,
            },
            created_at=datetime.fromisoformat(
                scenario.get("demo_agent_resolution_at", "2026-10-01T10:02:00+00:00")
            ),
        )
    )
    changed = True
    if changed:
        await db.flush()
    return changed


async def ensure_existing_demo_shopify_revisions(db, case_id: str, scenario: dict) -> bool:
    """Backfill quarantined order snapshots into an existing revision scenario case."""
    revisions = scenario.get("shopify_order_revisions", [])
    if not revisions:
        return False
    case = await db.get(Case, case_id)
    if case is None:
        return False
    exception = (
        (
            await db.execute(
                select(AuditException)
                .where(
                    AuditException.case_id == case_id,
                    AuditException.exception_type == "SHOPIFY_ORDER_REVISION_REVIEW",
                )
                .order_by(AuditException.created_at, AuditException.id)
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if exception is None:
        return False

    changed = False
    for index, revision in enumerate(revisions):
        transaction_index = revision.get("transaction_index", 0)
        if transaction_index >= len(scenario.get("records", [])):
            continue
        record = scenario["records"][transaction_index]
        transaction = (
            (
                await db.execute(
                    select(CanonicalTransaction)
                    .join(
                        ExceptionTransaction,
                        ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                    )
                    .join(AuditException, AuditException.id == ExceptionTransaction.exception_id)
                    .where(
                        AuditException.case_id == case_id,
                        CanonicalTransaction.store_id == case.store_id,
                        CanonicalTransaction.payment_reference == record.get("ref"),
                        CanonicalTransaction.transaction_type == record.get("type"),
                    )
                    .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        if transaction is None:
            continue
        original = await db.get(SourceRecord, transaction.source_record_id)
        if original is None:
            continue
        payload_value = revision["payload"]
        external_record_id = str(payload_value.get("source_record_id") or original.source_record_id)
        if original.source_record_id != external_record_id:
            original.source_record_id = external_record_id
            changed = True

        payload = json.dumps(payload_value).encode()
        received_at = datetime.fromisoformat(
            revision.get("received_at", "2026-10-01T10:00:00+00:00")
        )
        event_time = datetime.fromisoformat(
            payload_value.get("event_time", received_at.isoformat())
        )
        revision_source = await db.get(SourceRecord, revision["id"])
        if revision_source is None:
            db.add(
                SourceRecord(
                    id=revision["id"],
                    source_system="Shopify",
                    source_version="demo",
                    source_record_id=external_record_id,
                    delivery_id=f"{scenario['id']}-revision-{index}",
                    payload=payload,
                    payload_hash=hashlib.sha256(payload).hexdigest(),
                    received_at=received_at,
                    source_event_time=event_time,
                    status="Quarantined",
                    quarantine_reason=SHOPIFY_REVISION_CONFLICT_REASON,
                )
            )
            changed = True

        link = (
            (
                await db.execute(
                    select(ExceptionTransaction).where(
                        ExceptionTransaction.exception_id == exception.id,
                        ExceptionTransaction.transaction_id == transaction.id,
                    )
                )
            )
            .scalars()
            .first()
        )
        if link is None:
            db.add(ExceptionTransaction(exception_id=exception.id, transaction_id=transaction.id))
            changed = True
    if changed:
        await db.flush()
    return changed


async def main():
    scenarios = json.loads((Path(__file__).parents[2] / "evals/scenarios.json").read_text())
    eligible = [s for s in scenarios if not any(s.get(k) for k in EXTRA)]
    now = datetime(2026, 10, 1, 10, tzinfo=UTC)
    async with async_session() as db:
        for scenario in eligible:
            key = hashlib.sha256(scenario["id"].encode()).hexdigest()[:16].upper()
            number = f"DEMO-SC-{key}"
            existing_case = (
                await db.execute(select(Case).where(Case.case_number == number))
            ).scalar_one_or_none()
            if existing_case:
                _, store_day_added = await ensure_demo_store_day(
                    db,
                    store_id=existing_case.store_id,
                    business_date=existing_case.business_date,
                    day_config=scenario.get("store_day"),
                )
                case_type_updated = existing_case.case_type != demo_case_type(scenario)
                if case_type_updated:
                    existing_case.case_type = demo_case_type(scenario)
                scenario_currency = demo_scenario_currency(scenario)
                currency_updated = existing_case.currency is None and scenario_currency is not None
                if currency_updated:
                    existing_case.currency = scenario_currency
                updated = await ensure_existing_demo_tenders(db, existing_case.id, scenario)
                updated = updated or case_type_updated or currency_updated or store_day_added
                updated = (
                    await ensure_existing_demo_operator_ids(db, existing_case.id, scenario)
                    or updated
                )
                updated = (
                    await ensure_demo_operator_references(
                        db,
                        key=key,
                        scenario=scenario,
                        updated_at=now,
                        case_store_id=existing_case.store_id,
                    )
                    or updated
                )
                updated = await ensure_demo_recommendation(db, existing_case, scenario) or updated
                updated = (
                    await ensure_existing_demo_shopify_revisions(db, existing_case.id, scenario)
                ) or updated
                updated = await ensure_demo_case_transaction_lineage(db, existing_case) or updated
                updated = (
                    await ensure_demo_duplicate_resolution(db, existing_case, scenario) or updated
                )
                if updated:
                    await db.commit()
                    print(f"UPDATED {number} {scenario['id']}", flush=True)
                print(f"SKIPPED {number} {scenario['id']}", flush=True)
                continue
            code_map = {
                item["code"]: f"D{key[:10]}-{item['code']}"
                for field in ("tender_references", "tax_references", "catalog_items")
                for item in scenario.get(field, [])
            }
            if scenario.get("catalog_items"):
                for record in scenario["records"]:
                    for line in record.get("lines", []):
                        code = line.get("item_code")
                        if code:
                            code_map.setdefault(code, f"D{key[:10]}-{code}")
            scenario = replace_codes(scenario, code_map)
            case_id = str(uuid.uuid4())
            rule_ids = {r["id"]: str(uuid.uuid4()) for r in scenario.get("configured_rules", [])}
            rule_names = {
                r["id"]: f"Demo {key}: {r['name']}" for r in scenario.get("configured_rules", [])
            }
            total_names = (
                {t["name"]: f"DEMO-{key}-{t['name']}" for t in scenario.get("totals", [])}
                if scenario.get("configured_rules")
                or any(t.get("definition_id") for t in scenario.get("totals", []))
                else {}
            )
            case = Case(
                id=case_id,
                case_number=number,
                case_type=demo_case_type(scenario),
                business_date=scenario.get("business_date", DAY),
                store_id=f"DEMO-{key}",
                currency=demo_scenario_currency(scenario),
                total_exception_amount=Decimal(scenario["amount"]),
                total_exposure=Decimal(scenario.get("demo_total_exposure", scenario["amount"])),
                investigation_status="Pending",
                status="Open",
                priority="Normal",
                created_at=datetime.fromisoformat(
                    scenario.get("case_created_at", "2026-10-01T10:00:00+00:00")
                ),
            )
            definition = ontology.get(scenario["exception_type"])
            exc = AuditException(
                id=str(uuid.uuid4()),
                case_id=case_id,
                exception_type=scenario["exception_type"],
                exception_family=definition["family"],
                source_system=scenario.get("case_source_system", "POS"),
                detection_origin="Demo scenario",
                detection_rule_id=rule_ids.get(
                    scenario.get("detection_rule_id"), "DEMO-" + scenario["exception_type"]
                ),
                exception_amount=Decimal(scenario["amount"]),
                estimated_exposure=Decimal(scenario["amount"]),
                severity="High",
                confidence="High",
                close_impact="No",
            )
            db.add_all([case, exc])
            await db.flush()
            store_day, _ = await ensure_demo_store_day(
                db,
                store_id=case.store_id,
                business_date=case.business_date,
                day_config=scenario.get("store_day"),
            )
            await ensure_demo_recommendation(db, case, scenario)
            for field, category in (
                ("tender_references", "Tender"),
                ("tax_references", "TaxCode"),
                ("catalog_items", "Item"),
            ):
                for reference in scenario.get(field, []):
                    await ensure_demo_foundation_reference(
                        db,
                        category=category,
                        code=reference["code"],
                        name=f"Demo {key}: {reference['name']}",
                        active=reference.get("active", True),
                        attributes=reference.get("attributes", {}),
                        updated_at=datetime.fromisoformat(
                            reference.get("updated_at", now.isoformat())
                        ),
                    )
            await ensure_demo_operator_references(
                db,
                key=key,
                scenario=scenario,
                updated_at=now,
                case_store_id=case.store_id,
            )
            if scenario.get("catalog_items"):
                db.add(
                    AuditEvent(
                        id=str(uuid.uuid4()),
                        event_type="DEMO_ITEM_CATALOG_SNAPSHOT",
                        actor="demo.seed",
                        object_type="Case",
                        object_id=case_id,
                        case_id=case_id,
                        action_description="Synthetic item catalog snapshot for this demo case",
                        after_state={"synthetic": True, **scenario.get("catalog_sync_state", {})},
                        created_at=now,
                    )
                )
            if scenario.get("configured_rules") or any(
                t.get("definition_id") for t in scenario.get("totals", [])
            ):
                trait = f"DEMO-{key}"
                await ensure_demo_store_trait(db, store_id=case.store_id, location_trait=trait)
                for rule in scenario.get("configured_rules", []):
                    rule_name = rule_names[rule["id"]]
                    existing_rule = (
                        await db.execute(
                            select(ConfiguredAuditRule).where(ConfiguredAuditRule.name == rule_name)
                        )
                    ).scalar_one_or_none()
                    if existing_rule is not None:
                        rule_ids[rule["id"]] = existing_rule.id
                        continue
                    db.add(
                        ConfiguredAuditRule(
                            id=rule_ids[rule["id"]],
                            name=rule_name,
                            total_name=total_names.get(
                                rule["total_name"], f"DEMO-{key}-{rule['total_name']}"
                            ),
                            start_date=rule.get("start_date"),
                            end_date=rule.get("end_date"),
                            location_traits=[trait],
                            execution_order=rule.get("execution_order", 100),
                            stop_processing=rule.get("stop_processing", False),
                            balance_level=rule.get("balance_level", "Store"),
                            comparison=rule.get("comparison", "ABS_GT"),
                            threshold=Decimal(rule["threshold"]),
                            threshold_currency=rule.get("threshold_currency", "USD"),
                            revision=rule.get("revision", 1),
                            severity=rule.get("severity", "Medium"),
                            enabled=rule.get("enabled", True),
                            status=rule.get("status", "Active"),
                        )
                    )
            if scenario.get("store_day"):
                for total in scenario.get("totals", []):
                    definition_id = None
                    if total.get("definition_id"):
                        definition_name = total_names[total["name"]]
                        definition_revision = total.get("definition_revision", 1)
                        definition_id = (
                            await db.execute(
                                text(
                                    "SELECT id FROM audit_total_definitions "
                                    "WHERE name = :name AND revision = :revision"
                                ),
                                {"name": definition_name, "revision": definition_revision},
                            )
                        ).scalar_one_or_none()
                        if definition_id is None:
                            definition_id = str(uuid.uuid4())
                            await db.execute(
                                text(
                                    "INSERT INTO audit_total_definitions (id, name, revision, description, aggregation, transaction_types, level, active, location_traits, updated_at) VALUES (:id, :name, :revision, :description, :aggregation, CAST(:transaction_types AS JSON), :level, :active, CAST(:traits AS JSON), :updated_at)"
                                ),
                                {
                                    "id": definition_id,
                                    "name": definition_name,
                                    "revision": definition_revision,
                                    "description": "Synthetic scenario definition",
                                    "aggregation": "Sum",
                                    "transaction_types": "[]",
                                    "level": "Store",
                                    "active": True,
                                    "traits": json.dumps([f"DEMO-{key}"]),
                                    "updated_at": now,
                                },
                            )
                    db.add(
                        AuditTotal(
                            id=str(uuid.uuid4()),
                            store_day_id=store_day.id,
                            audit_version=store_day.audit_version,
                            total_name=total_names.get(total["name"], total["name"]),
                            definition_id=definition_id,
                            level=total.get("level", "Store"),
                            dimension_key=case.store_id
                            if total.get("dimension") == "S1"
                            else total.get("dimension"),
                            rollup_key=total.get("rollup_key"),
                            definition_revision=total.get("definition_revision"),
                            calculated_amount=Decimal(total["calculated"]),
                            declared_amount=Decimal(total["declared"])
                            if total.get("declared") is not None
                            else None,
                            variance_amount=Decimal(total["variance"])
                            if total.get("variance") is not None
                            else None,
                            comparison_status=total.get("comparison_status"),
                            currency=total.get("currency", "USD"),
                        )
                    )
                if scenario.get("rule_evaluation"):
                    results = []
                    for result in scenario["rule_evaluation"]["rule_results"]:
                        result = dict(result)
                        old_id = result["rule_id"]
                        result["rule_id"] = rule_ids.get(old_id, f"demo-{key}-{old_id}"[:36])
                        result["name"] = rule_names.get(old_id, f"Demo {key}: {result['name']}")
                        if result.get("stopped_by_rule_id") in rule_ids:
                            result["stopped_by_rule_id"] = rule_ids[result["stopped_by_rule_id"]]
                        results.append(result)
                    db.add(
                        AuditEvent(
                            id=str(uuid.uuid4()),
                            event_type="STORE_DAY_RULE_EVALUATION",
                            actor="demo.store-day-rules",
                            object_type="StoreDay",
                            object_id=store_day.id,
                            action_description="Synthetic rule evaluation",
                            after_state={
                                "store_id": case.store_id,
                                "business_date": case.business_date,
                                "audit_version": store_day.audit_version,
                                "currency": "USD",
                                "rule_results": results,
                            },
                            created_at=now,
                        )
                    )
                for decision in scenario.get("sequence_gap_decisions", []):
                    db.add(
                        AuditEvent(
                            id=str(uuid.uuid4()),
                            event_type=decision["event_type"],
                            actor=decision["actor"],
                            object_type="RegisterSequenceGap",
                            object_id=store_day.id,
                            action_description=decision["reason"],
                            after_state={
                                "register_id": decision["register_id"],
                                "transaction_number": decision["transaction_number"],
                                "status": "Dismissed"
                                if decision["event_type"] == "REGISTER_SEQUENCE_GAP_DISMISSED"
                                else "Missing",
                                "reason": decision["reason"],
                            },
                            created_at=datetime.fromisoformat(decision["decided_at"]),
                        )
                    )
            transaction_ids_by_index = {}
            for record_index, record in enumerate(scenario["records"]):
                source_id, transaction_id = str(uuid.uuid4()), str(uuid.uuid4())
                transaction_ids_by_index[record_index] = transaction_id
                payload_values = dict(record["payload"])
                if any(
                    reference.get("case_store")
                    for reference in scenario.get("store_references", [])
                ):
                    if "store_id" in payload_values:
                        payload_values["store_id"] = case.store_id
                    if "store_code" in payload_values:
                        payload_values["store_code"] = case.store_id
                payload = json.dumps(payload_values).encode()
                event = datetime.fromisoformat(record.get("event_time", now.isoformat()))
                received_at = datetime.fromisoformat(record.get("received_at", now.isoformat()))
                revision = next(
                    (
                        item
                        for item in scenario.get("shopify_order_revisions", [])
                        if item.get("transaction_index", 0) == record_index
                    ),
                    None,
                )
                external_record_id = str(
                    (revision or {}).get("payload", {}).get("source_record_id")
                    or record["payload"].get("source_record_id")
                    or uuid.uuid4()
                )
                source = SourceRecord(
                    id=source_id,
                    source_system=record["source"],
                    source_version="demo",
                    source_record_id=external_record_id,
                    delivery_id="DEMO-" + key,
                    payload=payload,
                    payload_hash=hashlib.sha256(payload).hexdigest(),
                    received_at=received_at,
                    source_event_time=event,
                    status=record.get("status", "Processed"),
                    quarantine_reason=record.get("quarantine_reason"),
                )
                transaction = CanonicalTransaction(
                    id=transaction_id,
                    source_record_id=source_id,
                    business_date=case.business_date,
                    transaction_date=event,
                    event_timestamp=event,
                    processing_timestamp=received_at,
                    settlement_date=record.get("settlement_date", case.business_date),
                    transaction_type=record["type"],
                    source_lineage=LINEAGE.get(record["source"], record["source"]),
                    signed_amount=Decimal(record["amount"]),
                    store_id=case.store_id,
                    register_id=record.get("register_id"),
                    cashier_id=record.get("cashier_id"),
                    transaction_number=record.get("transaction_number"),
                    currency=record.get("currency") or demo_scenario_currency(scenario) or "USD",
                    channel_id="demo",
                    payment_reference=record["ref"],
                    original_reference=record.get("original_reference"),
                    reconciliation_status=record.get("reconciliation_status", "Unmatched"),
                    settlement_reference=record.get("settlement_reference"),
                    disposition=record.get("disposition"),
                )
                db.add(source)
                await db.flush()
                db.add(transaction)
                await db.flush()
                db.add(ExceptionTransaction(exception_id=exc.id, transaction_id=transaction_id))
                for line in record.get("lines", []):
                    db.add(
                        TransactionLine(
                            id=str(uuid.uuid4()),
                            transaction_id=transaction_id,
                            line_no=line["line_no"],
                            item_code=line["item_code"],
                            quantity=Decimal(line["quantity"]),
                            unit_price=Decimal(line["unit_price"]),
                            gross_amount=Decimal(line["gross_amount"]),
                            tax_code=line.get("tax_code"),
                            tax_rate=Decimal(line.get("tax_rate", "0")),
                            tax_amount=Decimal(line.get("tax_amount", "0")),
                        )
                    )
                for discount in record.get("discounts", []):
                    db.add(
                        TransactionDiscount(
                            id=str(uuid.uuid4()),
                            transaction_id=transaction_id,
                            line_no=discount.get("line_no"),
                            kind=discount["kind"],
                            code=discount.get("code"),
                            description=discount.get("description"),
                            amount=Decimal(discount["amount"]),
                        )
                    )
                for tender in record.get("tenders", []):
                    db.add(
                        TransactionTender(
                            id=str(uuid.uuid4()),
                            transaction_id=transaction_id,
                            tender_type=tender["type"],
                            client_tender_code=tender.get("client_code"),
                            amount=Decimal(tender["amount"]),
                            reference=tender.get("reference"),
                        )
                    )
                for tax in record.get("taxes", []):
                    db.add(
                        TransactionTax(
                            id=str(uuid.uuid4()),
                            transaction_id=transaction_id,
                            tax_code=tax["tax_code"],
                            tax_name=tax["tax_name"],
                            rate=Decimal(tax["rate"]),
                            taxable_amount=Decimal(tax["taxable_amount"]),
                            tax_amount=Decimal(tax["tax_amount"]),
                        )
                    )
            for index, revision in enumerate(scenario.get("shopify_order_revisions", [])):
                transaction_index = revision.get("transaction_index", 0)
                transaction_id = transaction_ids_by_index.get(transaction_index)
                if transaction_id is None:
                    continue
                revision_payload = revision["payload"]
                revision_bytes = json.dumps(revision_payload).encode()
                received_at = datetime.fromisoformat(revision.get("received_at", now.isoformat()))
                db.add(
                    SourceRecord(
                        id=revision["id"],
                        source_system="Shopify",
                        source_version="demo",
                        source_record_id=str(revision_payload["source_record_id"]),
                        delivery_id=f"{scenario['id']}-revision-{index}",
                        payload=revision_bytes,
                        payload_hash=hashlib.sha256(revision_bytes).hexdigest(),
                        received_at=received_at,
                        source_event_time=datetime.fromisoformat(
                            revision_payload.get("event_time", received_at.isoformat())
                        ),
                        status="Quarantined",
                        quarantine_reason=SHOPIFY_REVISION_CONFLICT_REASON,
                    )
                )
            for event in scenario.get("register_events", []):
                db.add(
                    RegisterEvent(
                        id=str(uuid.uuid4()),
                        source_record_id=str(uuid.uuid4()),
                        source_format="evaluation",
                        store_id=case.store_id,
                        business_date=case.business_date,
                        register_id=event.get("register_id"),
                        event_time=datetime.fromisoformat("2026-10-01T10:00:00+00:00"),
                        event_type=event["event_type"],
                        sub_type=event.get("sub_type"),
                        transaction_number=event["transaction_number"],
                        original_transaction_number=event.get("original_transaction_number"),
                        original_register_id=event.get("original_register_id"),
                        reason_code=event.get("reason_code"),
                        details=event.get("details", {}),
                        amount=Decimal(event["amount"]),
                    )
                )
            for manifest in scenario.get("control_manifests", []):
                payload = json.dumps(
                    {**manifest, "store_id": case.store_id, "business_date": case.business_date}
                ).encode()
                db.add(
                    SourceRecord(
                        id=str(uuid.uuid4()),
                        source_system="POSControl",
                        source_version="demo",
                        source_record_id=str(uuid.uuid4()),
                        delivery_id="DEMO-" + key,
                        payload=payload,
                        payload_hash=hashlib.sha256(payload).hexdigest(),
                        received_at=now,
                        source_event_time=datetime.fromisoformat("2026-10-01T00:00:00+00:00"),
                        status="Processed",
                    )
                )
            for total in scenario.get("shopify_day_totals", []):
                payload = json.dumps(
                    {
                        **total,
                        "record_type": "DayTotal",
                        "store_id": case.store_id,
                        "business_date": case.business_date,
                    }
                ).encode()
                db.add(
                    SourceRecord(
                        id=str(uuid.uuid4()),
                        source_system="Shopify",
                        source_version="demo",
                        source_record_id=str(uuid.uuid4()),
                        delivery_id="DEMO-" + key,
                        payload=payload,
                        payload_hash=hashlib.sha256(payload).hexdigest(),
                        received_at=now,
                        source_event_time=datetime.fromisoformat("2026-10-01T00:00:00+00:00"),
                        status=total.get("status", "Processed"),
                    )
                )
            for log in scenario.get("connector_logs", []):
                db.add(
                    AuditEvent(
                        id=str(uuid.uuid4()),
                        event_type=log["event_type"],
                        actor="demo.shopify-scheduler",
                        object_type="ShopifySync",
                        object_id="Shopify",
                        case_id=None,
                        action_description=log["summary"],
                        after_state={
                            "source_system": "Shopify",
                            "store_id": case.store_id,
                            "window_start": log["window_start"],
                            "window_end": log["window_end"],
                            "status": log["status"],
                        },
                        created_at=datetime.fromisoformat(log["occurred_at"]),
                    )
                )
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="DEMO_SCENARIO_CREATED",
                    actor="demo.seed",
                    object_type="Case",
                    object_id=case_id,
                    case_id=case_id,
                    action_description=f"Synthetic scenario loaded: {scenario['id']}",
                    after_state={"scenario_id": scenario["id"], "synthetic": True},
                )
            )
            await ensure_demo_case_transaction_lineage(db, case)
            await ensure_demo_duplicate_resolution(db, case, scenario)
            await db.commit()
            print(f"LOADED {number} {scenario['id']}", flush=True)
        if await ensure_successful_split_tender_demo(db):
            print("LOADED DEMO-TX-SPLIT-001 balanced-multi-tender-sale", flush=True)
        if await ensure_exchange_demo(db):
            await db.commit()
            print("LOADED DEMO-POS-EXCHANGE-001 cross-tender-exchange", flush=True)


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["--split-tender-only"]:
        asyncio.run(seed_successful_split_tender_demo())
    elif sys.argv[1:] == ["--exchange-only"]:
        asyncio.run(seed_exchange_demo())
    elif sys.argv[1:] == ["--store-days-only"]:

        async def backfill_store_days_only():
            scenarios = json.loads((Path(__file__).parents[2] / "evals/scenarios.json").read_text())
            async with async_session() as db:
                added = await backfill_demo_store_days(db, scenarios)
                await db.commit()
            print(f"BACKFILLED {added} demo Store Day records", flush=True)

        asyncio.run(backfill_store_days_only())
    elif sys.argv[1:]:
        raise SystemExit(
            "Usage: python -m apps.development.seed_audit_scenarios "
            "[--split-tender-only|--exchange-only|--store-days-only]"
        )
    else:
        asyncio.run(main())
