"""Offline contract checks for labeled investigator-evaluation scenarios.

Fixtures cover every ontology exception type. Empty-evidence controls verify unsupported causes
remain inconclusive; evidence-bearing fixtures verify scoped retrieval and citable provenance.
These tests do not measure model cause-attribution accuracy or full exception lifecycle behavior.
"""

import asyncio
import json
import re
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from apps.agents.agent_tools import EvidenceTools
from apps.agents.investigation_service import case_source_rows, evidence_for_requirement
from apps.agents.investigator import validate
from apps.controls.foundation.models import FoundationReference
from apps.controls.rules.models import ConfiguredAuditRule
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.common import LINEAGE
from apps.ingest.models import ShopifyReferenceSyncState
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.rule_evaluation import rule_breaches
from apps.transactions.models import (
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from integrations.ontology import ontology
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    EvidenceSnapshot,
    ExceptionTransaction,
    RegisterEvent,
    SourceRecord,
)
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

SCENARIOS = json.loads((Path(__file__).parents[3] / "evals" / "scenarios.json").read_text())


def test_evaluation_fixtures_cover_every_ontology_exception_type():
    assert {scenario["exception_type"] for scenario in SCENARIOS} == set(ontology.EXCEPTION_TYPES)
    assert len({scenario["id"] for scenario in SCENARIOS}) == len(SCENARIOS)
    definitions = {
        json.dumps(
            {key: value for key, value in scenario.items() if key != "id"},
            sort_keys=True,
            separators=(",", ":"),
        )
        for scenario in SCENARIOS
    }
    assert len(definitions) == len(SCENARIOS), (
        "Evaluation scenarios must not duplicate a definition under different IDs"
    )


def test_evaluation_fixture_inventory_tracks_evidence_and_empty_controls():
    evidence_fields = (
        "records",
        "register_events",
        "control_manifests",
        "totals",
        "shopify_day_totals",
        "shopify_order_revisions",
        "catalog_items",
        "register_references",
        "cashier_references",
        "store_references",
        "tender_references",
        "tax_references",
        "connector_logs",
        "audited_totals_exports",
    )
    evidence_bearing = [
        scenario for scenario in SCENARIOS if any(scenario.get(field) for field in evidence_fields)
    ]
    empty_controls = [
        scenario
        for scenario in SCENARIOS
        if not any(scenario.get(field) for field in evidence_fields)
    ]

    # Keep the checked-in inventory explicit: adding a scenario requires reviewing
    # whether it contributes citable evidence or is an empty-cause control.
    assert len(SCENARIOS) == 155
    assert len(evidence_bearing) == 104
    assert {scenario["exception_type"] for scenario in evidence_bearing} == set(
        ontology.EXCEPTION_TYPES
    )
    assert {scenario["exception_type"] for scenario in empty_controls} == set(
        ontology.EXCEPTION_TYPES
    )
    assert len(empty_controls) == 51


def test_unknown_product_pos_receipt_has_balanced_tender_detail():
    scenario = next(
        item
        for item in SCENARIOS
        if item["id"] == "sku_not_found-pos-code-absent-from-applied-catalog"
    )
    record = scenario["records"][0]
    tenders = record["tenders"]

    assert sum((Decimal(tender["amount"]) for tender in tenders), Decimal("0")) == Decimal(
        record["amount"]
    )
    assert record["payload"]["tenders"] == tenders


def test_unresolved_return_demo_fixture_keeps_its_supplied_unmatched_reference():
    scenario = next(
        item for item in SCENARIOS if item["id"] == "return-reference-supplied-sale-link-unresolved"
    )
    returns = [record for record in scenario["records"] if record["type"] == "Return"]
    sales = [record for record in scenario["records"] if record["type"] == "Sale"]

    assert len(returns) == 1
    assert returns[0]["original_reference"] == "SALE-404"
    assert not any(record.get("ref") == returns[0]["original_reference"] for record in sales)


def test_pos_suppressed_product_code_scenario_requires_source_status_review():
    scenario = next(
        item for item in SCENARIOS if item["id"] == "sku_not_found-pos-status-suppressed-code"
    )
    record = scenario["records"][0]

    assert "item_code" not in record["payload"]
    assert record["payload"]["item_status"] == "NOT_FOR_SALE"
    assert len(record["lines"]) == 1
    assert record["lines"][0]["item_code"] == ""
    assert scenario["expected_supported"] == [
        "POS status or source mapping suppressed the Product code"
    ]
    assert scenario["expected_supported_citations"] == {
        "POS status or source mapping suppressed the Product code": ["source-0"]
    }
    assert scenario["expected_contradicted"] == ["Item keyed with no SKU"]
    assert scenario["expected_contradicted_citations"] == {"Item keyed with no SKU": ["source-0"]}
    assert scenario["expected_inconclusive"] == ["Product missing from the Product table"]
    assert scenario["expected_recommendation_action"] == "Source Sync Recheck"
    assert all(
        citations == ["source-0"]
        for citations in scenario["expected_inconclusive_citations"].values()
    )
    workflow = scenario["expected_recommendation_workflow"].lower()
    assert "pos status" in workflow and "source mapping" in workflow
    assert "do not infer a product" in workflow
    assert "re-total" in workflow
    assert "re-audit" in workflow or "rerun audit" in workflow
    assert "request" not in workflow


def test_supported_causes_require_explicit_fixture_citations():
    for scenario in SCENARIOS:
        supported = set(scenario.get("expected_supported", []))
        cited = scenario.get("expected_supported_citations", {})
        assert set(cited) == supported, scenario["id"]
        assert all(ids for ids in cited.values()), scenario["id"]


def test_expected_workflows_wait_for_source_sync_instead_of_requesting_records():
    for scenario in SCENARIOS:
        workflow = scenario.get("expected_recommendation_workflow", "").lower()
        assert "request" not in workflow, scenario["id"]
        assert "ask for" not in workflow, scenario["id"]


def test_case_ui_scenarios_cover_every_ontology_exception_type():
    """Keep case-review guidance scenarios aligned with the backend exception catalog."""
    ui_test = (
        Path(__file__).resolve().parents[4]
        / "frontend"
        / "app"
        / "cases"
        / "[id]"
        / "page.test.tsx"
    )
    if not ui_test.is_file():
        pytest.skip("frontend workspace is not mounted in this test container")
    ui_exception_types = set(re.findall(r"exceptionType:\s*'([^']+)'", ui_test.read_text()))
    missing = set(ontology.EXCEPTION_TYPES) - ui_exception_types
    assert not missing, f"Case UI needs scenario rows for: {sorted(missing)}"


def test_every_ontology_evidence_requirement_has_an_explicit_retrieval_mapping():
    missing = {
        requirement
        for definition in ontology.EXCEPTION_TYPES.values()
        for requirement in definition["evidence"]
        if requirement not in ontology.EVIDENCE_SOURCES
    }
    assert not missing, f"Evidence requirements need explicit retrieval mappings: {sorted(missing)}"

    supported_sources = {"POS", "Processor", "Bank", "ERP", "Shopify"}
    for requirement, mapping in ontology.EVIDENCE_SOURCES.items():
        if mapping is None:
            continue  # reviewer-supplied evidence only
        assert set(mapping) & {
            "source",
            "type",
            "any",
            "totals",
            "ontology",
            "register_events",
            "control_manifest",
            "shopify_day_total",
            "shopify_revision",
            "settlement_records",
            "configured_rule",
            "configured_transaction_rule",
            "item_catalog",
            "tax_code_references",
            "store_reference",
            "connector_log",
            "related_shopify_decision",
            "audited_totals_exports",
        }, (
            requirement,
            mapping,
        )
        if mapping is not None and "source" in mapping:
            assert mapping["source"] in supported_sources, requirement


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda scenario: scenario["id"])
def test_evaluation_scenario_evidence_is_scoped_and_citable(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            now = datetime(2026, 10, 1, 10, tzinfo=UTC)
            async with sessions() as db:
                case = Case(
                    id="case",
                    case_number="EVAL-1",
                    case_type="Reconciliation",
                    business_date=scenario.get("business_date", "2026-10-01"),
                    store_id="S1",
                    created_at=datetime.fromisoformat(
                        scenario.get("case_created_at", now.isoformat())
                    ),
                )
                error = DBException(
                    id="exception",
                    case_id=case.id,
                    exception_type=scenario["exception_type"],
                    exception_family="evaluation",
                    source_system=scenario.get("case_source_system", "POS"),
                    detection_origin="evaluation",
                    detection_rule_id=scenario.get("detection_rule_id", "eval-rule"),
                    exception_amount=Decimal(scenario["amount"]),
                    estimated_exposure=Decimal(scenario["amount"]),
                    severity="High",
                    confidence="High",
                    close_impact="None",
                )
                db.add_all([case, error])
                for index, connector_log in enumerate(scenario.get("connector_logs", [])):
                    db.add(
                        AuditEvent(
                            id=f"connector-log-{index}",
                            event_type=connector_log["event_type"],
                            actor="shopify-scheduler",
                            object_type="ShopifySync",
                            object_id="Shopify",
                            case_id=None,
                            action_description=connector_log["summary"],
                            after_state={
                                "source_system": "Shopify",
                                "store_id": connector_log["store_id"],
                                "window_start": connector_log["window_start"],
                                "window_end": connector_log["window_end"],
                                "status": connector_log["status"],
                            },
                            created_at=datetime.fromisoformat(connector_log["occurred_at"]),
                        )
                    )
                if scenario.get("connector_logs"):
                    for event_id, store_id, window_start, window_end in (
                        (
                            "connector-log-other-store",
                            "S2",
                            "2026-10-01T00:00:00+00:00",
                            "2026-10-02T00:00:00+00:00",
                        ),
                        (
                            "connector-log-outside-window",
                            case.store_id,
                            "2026-09-20T00:00:00+00:00",
                            "2026-09-21T00:00:00+00:00",
                        ),
                    ):
                        db.add(
                            AuditEvent(
                                id=event_id,
                                event_type="SHOPIFY_SCHEDULED_SYNC_FAILED",
                                actor="shopify-scheduler",
                                object_type="ShopifySync",
                                object_id="Shopify",
                                case_id=None,
                                action_description="unrelated connector event",
                                after_state={
                                    "source_system": "Shopify",
                                    "store_id": store_id,
                                    "window_start": window_start,
                                    "window_end": window_end,
                                    "status": "Failed",
                                },
                                created_at=now,
                            )
                        )
                store_day = None
                if scenario.get("store_day"):
                    store_day = StoreDay(
                        id=f"store-day-{scenario['id']}",
                        store_id=case.store_id,
                        business_date=case.business_date,
                        audit_version=scenario["store_day"]["audit_version"],
                        status=scenario["store_day"].get("status", "Auditing"),
                        totals_stale=scenario["store_day"].get("totals_stale", False),
                    )
                    db.add(store_day)
                    for decision_index, decision in enumerate(
                        scenario.get("sequence_gap_decisions", [])
                    ):
                        db.add(
                            AuditEvent(
                                id=f"sequence-gap-decision-{decision_index}",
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
                                created_at=datetime.fromisoformat(
                                    decision.get("decided_at", now.isoformat())
                                ),
                            )
                        )
                    for total in scenario.get("totals", []):
                        db.add(
                            AuditTotal(
                                id=total["total_id"],
                                store_day_id=store_day.id,
                                audit_version=store_day.audit_version,
                                total_name=total["name"],
                                level=total.get("level", "Store"),
                                dimension_key=total.get("dimension"),
                                rollup_key=total.get("rollup_key"),
                                definition_id=total.get("definition_id"),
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
                    for export_index, export in enumerate(
                        scenario.get("audited_totals_exports", [])
                    ):
                        destination = ExportDestination(
                            id=f"export-destination-{scenario['id']}-{export_index}",
                            name=export["destination"],
                            kind="file",
                            config={},
                        )
                        batch = ExportBatch(
                            id=export["batch_id"],
                            destination_id=destination.id,
                            dataset="audited_totals",
                            status=export["status"],
                            record_count=export.get("record_count", 1),
                            idempotency_key=f"key-{scenario['id']}-{export_index}",
                            created_by="evaluation",
                            response_ref=export.get("receiver_reference"),
                        )
                        db.add_all(
                            [
                                destination,
                                batch,
                                ExportItem(
                                    id=f"export-item-{scenario['id']}-{export_index}",
                                    batch_id=batch.id,
                                    destination_id=destination.id,
                                    dataset="audited_totals",
                                    object_id=export.get(
                                        "object_id",
                                        (scenario.get("totals") or [{}])[0].get(
                                            "total_id", f"total-{scenario['id']}"
                                        ),
                                    ),
                                    object_version=f"v{store_day.audit_version}",
                                    state="Delivered"
                                    if export["status"] in {"Sent", "Acknowledged"}
                                    else "Pending",
                                    store_id=case.store_id,
                                    business_date=case.business_date,
                                ),
                            ]
                        )
                    if scenario.get("rule_evaluation"):
                        db.add(
                            AuditEvent(
                                id=f"rule-evaluation-{scenario['id']}",
                                event_type="STORE_DAY_RULE_EVALUATION",
                                actor="store-day-rules",
                                object_type="StoreDay",
                                object_id=store_day.id,
                                case_id=None,
                                action_description=(
                                    "Configured total rules evaluated for current audit version"
                                ),
                                after_state={
                                    "store_id": case.store_id,
                                    "business_date": case.business_date,
                                    "audit_version": store_day.audit_version,
                                    "currency": "USD",
                                    "rule_results": scenario["rule_evaluation"]["rule_results"],
                                },
                                created_at=now,
                            )
                        )
                for rule in scenario.get("configured_rules", []):
                    db.add(
                        ConfiguredAuditRule(
                            id=rule["id"],
                            name=rule["name"],
                            total_name=rule["total_name"],
                            start_date=rule.get("start_date"),
                            end_date=rule.get("end_date"),
                            location_traits=rule.get("location_traits", []),
                            execution_order=rule.get("execution_order", 100),
                            stop_processing=rule.get("stop_processing", False),
                            balance_level=rule.get("balance_level", "Store"),
                            comparison=rule.get("comparison", "ABS_GT"),
                            threshold=Decimal(rule["threshold"]),
                            revision=rule.get("revision", 1),
                            threshold_currency=rule.get("threshold_currency", "USD"),
                            severity=rule.get("severity", "Medium"),
                            enabled=rule.get("enabled", True),
                            status=rule.get("status", "Active"),
                        )
                    )
                expected_rows = []
                expected_line_ids = []
                for index, record in enumerate(scenario["records"]):
                    source_id = f"source-{index}"
                    transaction_id = f"transaction-{index}"
                    db.add(
                        SourceRecord(
                            id=source_id,
                            source_system=record["source"],
                            source_version="1",
                            source_record_id=f"record-{index}",
                            delivery_id=scenario["id"],
                            payload=json.dumps(record["payload"]).encode(),
                            payload_hash=f"hash-{index}",
                            received_at=datetime.fromisoformat(
                                record.get("received_at", now.isoformat())
                            ),
                            source_event_time=datetime.fromisoformat(
                                record.get("event_time", now.isoformat())
                            ),
                            status=record.get("status", "Processed"),
                            quarantine_reason=record.get("quarantine_reason"),
                        )
                    )
                    event_time = datetime.fromisoformat(record.get("event_time", now.isoformat()))
                    db.add(
                        CanonicalTransaction(
                            id=transaction_id,
                            source_record_id=source_id,
                            business_date=case.business_date,
                            transaction_date=now.date(),
                            event_timestamp=event_time,
                            processing_timestamp=now,
                            settlement_date=datetime.fromisoformat(
                                record.get("settlement_date", now.date().isoformat())
                            ).date(),
                            transaction_type=record["type"],
                            source_lineage=LINEAGE.get(record["source"], record["source"]),
                            signed_amount=Decimal(record["amount"]),
                            store_id=case.store_id,
                            register_id=record.get("register_id"),
                            cashier_id=record.get("cashier_id"),
                            transaction_number=record.get("transaction_number"),
                            currency=record.get("currency", "USD"),
                            channel_id="evaluation",
                            payment_reference=record["ref"],
                            original_reference=record.get("original_reference"),
                            reconciliation_status=record.get("reconciliation_status", "Unmatched"),
                            settlement_reference=record.get("settlement_reference"),
                            disposition=record.get("disposition"),
                        )
                    )
                    expected_rows.append((record, transaction_id, source_id))
                    for line_index, line in enumerate(record.get("lines", [])):
                        line_id = f"line-{index}-{line_index}"
                        expected_line_ids.append(line_id)
                        db.add(
                            TransactionLine(
                                id=line_id,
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
                    for discount_index, discount in enumerate(record.get("discounts", [])):
                        db.add(
                            TransactionDiscount(
                                id=f"discount-{index}-{discount_index}",
                                transaction_id=transaction_id,
                                line_no=discount.get("line_no"),
                                kind=discount["kind"],
                                code=discount.get("code"),
                                description=discount.get("description"),
                                amount=Decimal(discount["amount"]),
                            )
                        )
                    for tender_index, tender in enumerate(record.get("tenders", [])):
                        db.add(
                            TransactionTender(
                                id=f"tender-{index}-{tender_index}",
                                transaction_id=transaction_id,
                                tender_type=tender["type"],
                                client_tender_code=tender.get("client_code"),
                                amount=Decimal(tender["amount"]),
                                reference=tender.get("reference"),
                            )
                        )
                    for tax_index, tax in enumerate(record.get("taxes", [])):
                        db.add(
                            TransactionTax(
                                id=f"tax-{index}-{tax_index}",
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
                    db.add(
                        SourceRecord(
                            id=revision["id"],
                            source_system="Shopify",
                            source_version="1",
                            source_record_id=f"record-{transaction_index}",
                            delivery_id=f"{scenario['id']}-revision-{index}",
                            payload=json.dumps(revision["payload"]).encode(),
                            payload_hash=f"revision-hash-{index}",
                            received_at=datetime.fromisoformat(
                                revision.get("received_at", now.isoformat())
                            ),
                            source_event_time=now,
                            status="Quarantined",
                            quarantine_reason=(
                                "Conflicting resubmission: same record id, different payload"
                            ),
                        )
                    )
                    db.add(
                        ExceptionTransaction(
                            exception_id=error.id,
                            transaction_id=f"transaction-{transaction_index}",
                        )
                    )
                for index, item in enumerate(scenario.get("catalog_items", [])):
                    db.add(
                        FoundationReference(
                            id=f"catalog-reference-{index}",
                            category="Item",
                            code=item["code"],
                            name=item["name"],
                            active=item.get("active", True),
                            attributes=item.get("attributes", {"source": "evaluation"}),
                            updated_at=datetime.fromisoformat(
                                item.get("updated_at", now.isoformat())
                            ),
                        )
                    )
                for category, field in (
                    ("Register", "register_references"),
                    ("Cashier", "cashier_references"),
                    ("Store", "store_references"),
                ):
                    for index, reference in enumerate(scenario.get(field, [])):
                        code = case.store_id if reference.get("case_store") else reference["code"]
                        db.add(
                            FoundationReference(
                                id=f"{category.lower()}-reference-{index}",
                                category=category,
                                code=code,
                                name=reference["name"],
                                active=reference.get("active", True),
                                attributes=reference.get("attributes", {}),
                                updated_at=datetime.fromisoformat(
                                    reference.get("updated_at", now.isoformat())
                                ),
                            )
                        )
                for index, tender in enumerate(scenario.get("tender_references", [])):
                    db.add(
                        FoundationReference(
                            id=f"tender-reference-{index}",
                            category="Tender",
                            code=tender["code"],
                            name=tender["name"],
                            active=tender.get("active", True),
                            attributes=tender.get("attributes", {}),
                            updated_at=datetime.fromisoformat(
                                tender.get("updated_at", now.isoformat())
                            ),
                        )
                    )
                for index, tax_reference in enumerate(scenario.get("tax_references", [])):
                    db.add(
                        FoundationReference(
                            id=f"tax-reference-{index}",
                            category="TaxCode",
                            code=tax_reference["code"],
                            name=tax_reference["name"],
                            active=tax_reference.get("active", True),
                            attributes=tax_reference.get("attributes", {}),
                            updated_at=now,
                        )
                    )
                if scenario.get("catalog_sync_state"):
                    state = scenario["catalog_sync_state"]
                    db.add(
                        ShopifyReferenceSyncState(
                            key="Shopify",
                            generation=state["generation"],
                            applied_generation=state["applied_generation"],
                        )
                    )
                expected_event_ids = []
                for index, event in enumerate(scenario.get("register_events", [])):
                    event_id = f"register-event-{index}"
                    expected_event_ids.append(event_id)
                    db.add(
                        RegisterEvent(
                            id=event_id,
                            source_record_id=f"event-record-{index}",
                            source_format="evaluation",
                            store_id=case.store_id,
                            business_date=case.business_date,
                            register_id=event.get("register_id"),
                            event_time=now,
                            event_type=event["event_type"],
                            cashier_id=event.get("cashier_id"),
                            sub_type=event.get("sub_type"),
                            transaction_number=event["transaction_number"],
                            original_transaction_number=event.get("original_transaction_number"),
                            original_register_id=event.get("original_register_id"),
                            reason_code=event.get("reason_code"),
                            details=event.get("details", {}),
                            amount=Decimal(event["amount"]),
                            audit_code=event.get("audit_code"),
                            audit_rule_id=event.get("audit_rule_id"),
                            audit_rule_name=event.get("audit_rule_name"),
                        )
                    )
                expected_connector_ids = {
                    f"connector-log-{index}"
                    for index, _ in enumerate(scenario.get("connector_logs", []))
                }
                expected_manifest_ids = []
                for index, manifest in enumerate(scenario.get("control_manifests", [])):
                    manifest_id = f"control-manifest-{index}"
                    expected_manifest_ids.append(manifest_id)
                    db.add(
                        SourceRecord(
                            id=manifest_id,
                            source_system="POSControl",
                            source_version="1",
                            source_record_id=manifest["record_id"],
                            delivery_id=manifest["delivery_id"],
                            payload=json.dumps(
                                {
                                    "store_id": case.store_id,
                                    "business_date": case.business_date,
                                    "declared_count": manifest["declared_count"],
                                    "declared_total": manifest["declared_total"],
                                    "register_id": manifest.get("register_id"),
                                    "expected_count": manifest.get("expected_count"),
                                    "received_count": manifest.get("received_count"),
                                    "record_count": manifest.get("record_count"),
                                    "currency": manifest["currency"],
                                }
                            ).encode(),
                            payload_hash=f"control-hash-{index}",
                            received_at=now,
                            source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
                            status="Processed",
                        )
                    )
                expected_shopify_total_ids = []
                for index, total in enumerate(scenario.get("shopify_day_totals", [])):
                    total_id = f"shopify-day-total-{index}"
                    expected_shopify_total_ids.append(total_id)
                    db.add(
                        SourceRecord(
                            id=total_id,
                            source_system="Shopify",
                            source_version="1",
                            source_record_id=total["record_id"],
                            delivery_id=total["delivery_id"],
                            payload=json.dumps(
                                {
                                    "record_type": "DayTotal",
                                    "store_id": case.store_id,
                                    "business_date": case.business_date,
                                    "currency": total["currency"],
                                    "order_count": total["order_count"],
                                    "order_total": total["order_total"],
                                    "refund_count": total.get("refund_count"),
                                    "refund_total": total.get("refund_total"),
                                }
                            ).encode(),
                            payload_hash=f"shopify-total-hash-{index}",
                            received_at=now,
                            source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
                            status=total.get("status", "Processed"),
                        )
                    )
                # A same-date record in another store must never appear as evidence for this case.
                db.add(
                    SourceRecord(
                        id="other-source",
                        source_system="POS",
                        source_version="1",
                        source_record_id="other-record",
                        delivery_id="other",
                        payload=b'{"private":"out of scope"}',
                        payload_hash="other-hash",
                        received_at=now,
                        source_event_time=now,
                    )
                )
                db.add(
                    CanonicalTransaction(
                        id="other-transaction",
                        source_record_id="other-source",
                        business_date=case.business_date,
                        transaction_date=now.date(),
                        event_timestamp=now,
                        processing_timestamp=now,
                        settlement_date=now.date(),
                        transaction_type="Sale",
                        source_lineage="POS",
                        signed_amount=Decimal("1"),
                        store_id="S2",
                        channel_id="evaluation",
                    )
                )
                db.add(
                    RegisterEvent(
                        id="other-register-event",
                        source_record_id="other-register-event-record",
                        source_format="evaluation",
                        store_id="S2",
                        business_date=case.business_date,
                        register_id="R9",
                        event_time=now,
                        event_type="NO_SALE",
                        transaction_number="999",
                    )
                )
                db.add(
                    SourceRecord(
                        id="other-control-manifest",
                        source_system="POSControl",
                        source_version="1",
                        source_record_id="other-control-record",
                        delivery_id="other-control-delivery",
                        payload=json.dumps(
                            {
                                "store_id": "S2",
                                "business_date": case.business_date,
                                "declared_count": 999,
                                "declared_total": "999.00",
                                "currency": "USD",
                            }
                        ).encode(),
                        payload_hash="other-control-hash",
                        received_at=now,
                        source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
                        status="Processed",
                    )
                )
                await db.commit()

                tools = EvidenceTools(db, case)
                listed = await tools.call("list_transactions", {})
                rows = listed["transactions"]
                assert len(rows) == len(expected_rows)
                assert {row["transaction_id"] for row in rows} == {
                    transaction_id for _, transaction_id, _ in expected_rows
                }
                for record, transaction_id, _ in expected_rows:
                    if record.get("register_id") or record.get("transaction_number"):
                        listed_record = next(
                            row for row in rows if row["transaction_id"] == transaction_id
                        )
                        assert listed_record["register_id"] == record.get("register_id")
                        assert listed_record["transaction_number"] == record.get(
                            "transaction_number"
                        )
                assert "other-source" not in tools.seen_ids

                if scenario.get("expected_register_cashier"):
                    references = await tools.call("lookup_register_cashier_references", {})
                    assert len(references["transactions"]) == 1
                    result = references["transactions"][0]
                    assert {
                        level: result[level]["status"] for level in ("register", "cashier")
                    } == scenario["expected_register_cashier"]

                if scenario.get("expected_store_reference_statuses"):
                    store_lookup = await tools.call("lookup_store_references", {})
                    assert (
                        Counter(item["status"] for item in store_lookup["transactions"])
                        == scenario["expected_store_reference_statuses"]
                    )
                    expected_date_statuses = scenario.get("expected_store_date_validity", {})
                    if expected_date_statuses:
                        assert (
                            Counter(
                                str(item["effective_on_transaction_date"]).lower()
                                for item in store_lookup["transactions"]
                            )
                            == expected_date_statuses
                        )
                    expected_local_intake_date = scenario.get("expected_store_local_intake_date")
                    if expected_local_intake_date:
                        assert [
                            item["store_local_intake_date"] for item in store_lookup["transactions"]
                        ] == [expected_local_intake_date]
                        assert all(
                            item["timezone_state"] == "valid"
                            for item in store_lookup["transactions"]
                        )
                    reference_ids = {
                        item["reference_id"]
                        for item in store_lookup["transactions"]
                        if item["reference_id"]
                    }
                    assert reference_ids <= tools.seen_ids

                if scenario.get("expected_source_payload"):
                    source_id = "source-0"
                    source = await tools.call("get_source_record", {"source_record_id": source_id})
                    assert source["source_record_id"] == source_id
                    assert source_id in tools.seen_ids
                    assert source["status"] == "Processed"
                    raw_payload = json.loads(source["payload"])
                    assert {
                        key: raw_payload.get(key) for key in scenario["expected_source_payload"]
                    } == scenario["expected_source_payload"]

                details = None
                if (
                    expected_line_ids
                    or any(record.get("discounts") for record in scenario["records"])
                    or scenario.get("expected_tender_statuses")
                    or scenario.get("expected_tax_references")
                ):
                    details = await tools.call("list_transaction_details", {})
                if expected_line_ids:
                    assert {line["id"] for line in details["lines"]} == set(expected_line_ids)
                    assert set(expected_line_ids) <= tools.seen_ids
                if scenario.get("expected_balance_checks"):
                    assert details["balance_checks"] == scenario["expected_balance_checks"]
                expected_discount_ids = {
                    f"discount-{index}-{discount_index}"
                    for index, record in enumerate(scenario["records"])
                    for discount_index, _ in enumerate(record.get("discounts", []))
                }
                if expected_discount_ids:
                    assert {discount["id"] for discount in details["discounts"]} == (
                        expected_discount_ids
                    )
                    assert expected_discount_ids <= tools.seen_ids
                    for index, record in enumerate(scenario["records"]):
                        for discount_index, expected in enumerate(record.get("discounts", [])):
                            actual = next(
                                item
                                for item in details["discounts"]
                                if item["id"] == f"discount-{index}-{discount_index}"
                            )
                            assert actual["kind"] == expected["kind"]
                            assert actual["description"] == expected.get("description")
                            assert Decimal(actual["amount"]) == Decimal(expected["amount"])
                if expected_line_ids and scenario.get("expected_catalog_status"):
                    catalog = await tools.call("lookup_item_catalog", {})
                    assert catalog["catalog_status"] == scenario["expected_catalog_status"]
                    if scenario.get("expected_catalog_effective_date_support"):
                        assert (
                            catalog["effective_date_support"]
                            == scenario["expected_catalog_effective_date_support"]
                        )
                    assert {
                        item["item_code"]: item["status"] for item in catalog["items"]
                    } == scenario["expected_catalog_items"]
                    if scenario.get("catalog_sync_state"):
                        expected_snapshot = (
                            "item-catalog:Shopify:generation:"
                            f"{scenario['catalog_sync_state']['applied_generation']}"
                        )
                        assert catalog["catalog_snapshot_id"] == expected_snapshot
                        assert expected_snapshot in tools.seen_ids
                    else:
                        assert catalog["catalog_snapshot_id"] is None
                    if scenario.get("expected_catalog_reference_timing"):
                        assert {
                            item["item_code"]: item["updated_after_case_detection"]
                            for item in catalog["items"]
                        } == scenario["expected_catalog_reference_timing"]
                if scenario.get("expected_tender_statuses"):
                    tender_lookup = await tools.call("lookup_tender_references", {})
                    tender_statuses = {
                        item["tender_type"]: item["status"]
                        for item in tender_lookup["tender_types"]
                    }
                    assert tender_statuses == scenario["expected_tender_statuses"]
                    assert tender_lookup["catalog_status"] == "references_present"
                    reference_ids = {
                        item["reference_id"]
                        for item in tender_lookup["tender_types"]
                        if item["reference_id"]
                    }
                    assert reference_ids == {
                        f"tender-reference-{index}"
                        for index in range(len(scenario["tender_references"]))
                    }
                    assert reference_ids <= tools.seen_ids
                    if scenario.get("expected_tender_configuration"):
                        assert {
                            item["tender_type"]: item["configuration"]
                            for item in tender_lookup["tender_types"]
                        } == scenario["expected_tender_configuration"]
                    if scenario.get("expected_tender_reference_timing"):
                        assert {
                            item["tender_type"]: item["updated_after_case_detection"]
                            for item in tender_lookup["tender_types"]
                        } == scenario["expected_tender_reference_timing"]
                    if scenario.get("expected_tender_reference_presence"):
                        assert {
                            tender["tender_type"]: tender["reference_present"]
                            for tender in details["tenders"]
                        } == scenario["expected_tender_reference_presence"]
                if scenario.get("expected_tax_references"):
                    tax_lookup = await tools.call("lookup_tax_code_references", {})
                    assert tax_lookup["business_date"] == case.business_date
                    assert tax_lookup["tax_codes"] == scenario["expected_tax_references"]
                    reference_ids = {
                        item["reference_id"]
                        for item in tax_lookup["tax_codes"]
                        if item["reference_id"]
                    }
                    assert reference_ids == {
                        f"tax-reference-{index}" for index in range(len(scenario["tax_references"]))
                    }
                    assert reference_ids <= tools.seen_ids
                    expected_tax_ids = {
                        f"tax-{index}-{tax_index}"
                        for index, record in enumerate(scenario["records"])
                        for tax_index, _tax in enumerate(record.get("taxes", []))
                    }
                    assert {tax["id"] for tax in details["taxes"]} == expected_tax_ids

                event_result = await tools.call("list_register_events", {})
                events = event_result["events"]
                if scenario.get("expected_no_sale_counts"):
                    assert event_result["no_sale_counts"] == scenario["expected_no_sale_counts"]
                if scenario.get("expected_register_event_reason_codes"):
                    assert {
                        event["transaction_number"]: event["reason_code"]
                        for event in events
                        if event["reason_code"]
                    } == scenario["expected_register_event_reason_codes"]
                if scenario.get("expected_register_event_cashiers"):
                    assert {event["event_id"]: event["cashier_id"] for event in events} == scenario[
                        "expected_register_event_cashiers"
                    ]
                if scenario.get("expected_sequence_scan_status"):
                    sequence_scan = event_result["sequence_scan"]
                    assert sequence_scan["status"] == scenario["expected_sequence_scan_status"]
                    assert sequence_scan["completeness"] == "complete_for_observed_records"
                    assert {
                        register["register_id"]: register["missing_numbers"]
                        for register in sequence_scan["registers"]
                    } == scenario["expected_sequence_gaps"]
                if scenario.get("expected_sequence_dismissals"):
                    assert {
                        row["register_id"]: {
                            str(item["number"]): {
                                "reason": item["reason"],
                                "actor": item["actor"],
                            }
                            for item in row["dismissed"]
                        }
                        for row in event_result["sequence_scan"]["registers"]
                        if row["dismissed"]
                    } == scenario["expected_sequence_dismissals"]
                if scenario.get("expected_sequence_restorations"):
                    assert {
                        row["register_id"]: {
                            str(item["number"]): {
                                "reason": item["reason"],
                                "actor": item["actor"],
                            }
                            for item in row["restored"]
                        }
                        for row in event_result["sequence_scan"]["registers"]
                        if row["restored"]
                    } == scenario["expected_sequence_restorations"]
                assert {event["event_id"] for event in events} == set(expected_event_ids)
                if scenario.get("expected_late_source_ids"):
                    late_sources = (
                        (
                            await db.execute(
                                select(SourceRecord).where(
                                    SourceRecord.id.in_(scenario["expected_late_source_ids"])
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert {source.id for source in late_sources} == set(
                        scenario["expected_late_source_ids"]
                    )
                    assert all(
                        source.received_at.replace(tzinfo=None)
                        > case.created_at.replace(tzinfo=None)
                        for source in late_sources
                    )
                if scenario.get("expected_original_lookup_status"):
                    assert {event["original_lookup_status"] for event in events} == {
                        scenario["expected_original_lookup_status"]
                    }
                    assert {
                        match["transaction_id"]
                        for event in events
                        for match in event["original_matches"]
                    } == set(scenario.get("expected_original_transaction_ids", []))
                    assert {
                        match["source_record_id"]
                        for event in events
                        for match in event["original_matches"]
                    } == set(scenario.get("expected_original_source_ids", []))
                    assert {
                        match["transaction_id"]
                        for event in events
                        for match in event["same_number_other_register_candidates"]
                    } == set(scenario.get("expected_other_register_candidate_ids", []))
                assert "other-register-event" not in tools.seen_ids
                assert set(expected_event_ids) <= tools.seen_ids

                connector_result = await tools.call("list_connector_logs", {})
                assert {
                    item["event_id"] for item in connector_result["connector_logs"]
                } == expected_connector_ids
                assert expected_connector_ids <= tools.seen_ids

                control_result = await tools.call("list_control_manifests", {})
                assert {row["source_record_id"] for row in control_result["manifests"]} == set(
                    expected_manifest_ids
                )
                assert "other-control-manifest" not in tools.seen_ids
                assert set(expected_manifest_ids) <= tools.seen_ids
                for index, manifest in enumerate(scenario.get("control_manifests", [])):
                    actual = next(
                        row
                        for row in control_result["manifests"]
                        if row["source_record_id"] == f"control-manifest-{index}"
                    )
                    for field in (
                        "register_id",
                        "expected_count",
                        "received_count",
                        "record_count",
                    ):
                        assert actual[field] == manifest.get(field)

                day_total_result = await tools.call("list_shopify_day_totals", {})
                assert {row["source_record_id"] for row in day_total_result["day_totals"]} == set(
                    expected_shopify_total_ids
                )
                assert set(expected_shopify_total_ids) <= tools.seen_ids

                store_totals_result = await tools.call("get_store_day_totals", {})
                expected_total_ids = {total["total_id"] for total in scenario.get("totals", [])}
                actual_totals = store_totals_result["totals"]
                assert {total["total_id"] for total in actual_totals} == expected_total_ids
                assert expected_total_ids <= tools.seen_ids
                if store_day:
                    assert store_totals_result["audit_version"] == store_day.audit_version
                    assert store_totals_result["totals_stale"] is store_day.totals_stale
                    assert store_totals_result["store_day_status"] == store_day.status
                    assert isinstance(store_totals_result["audited"], bool)
                else:
                    assert store_totals_result == {
                        "totals": [],
                        "audit_version": None,
                        "totals_stale": None,
                        "store_day_status": None,
                        "audited": None,
                    }
                export_result = await tools.call("list_audited_totals_exports", {})
                expected_export_ids = {
                    export["batch_id"] for export in scenario.get("audited_totals_exports", [])
                }
                assert {row["batch_id"] for row in export_result["exports"]} == (
                    expected_export_ids
                )
                assert expected_export_ids <= tools.seen_ids
                for export in scenario.get("audited_totals_exports", []):
                    actual = next(
                        row
                        for row in export_result["exports"]
                        if row["batch_id"] == export["batch_id"]
                    )
                    assert actual["status"] == export["status"]
                    assert actual["receiver_reference"] == export.get("receiver_reference")
                    assert actual["total_version"] == f"v{store_day.audit_version}"
                if export_result["exports"]:
                    assert "not ledger posting or reconciliation" in export_result["receipt_scope"]
                for total in scenario.get("totals", []):
                    result = next(
                        row for row in actual_totals if row["total_id"] == total["total_id"]
                    )
                    assert result["level"] == total.get("level", "Store")
                    assert result["currency"] == total.get("currency", "USD")
                    assert result["definition_revision"] == total.get("definition_revision")
                    assert result["calculated"] == total["calculated"]
                    assert result["declared"] == total.get("declared")
                    assert result["variance"] == total.get("variance")
                    assert result["comparison_status"] == total.get("comparison_status")
                rule_result = await tools.call("list_configured_rule_definitions", {})
                expected_rule_ids = {rule["id"] for rule in scenario.get("configured_rules", [])}
                assert rule_result["matched_case_rule_count"] == len(expected_rule_ids)
                assert {rule["rule_id"] for rule in rule_result["rules"]} == expected_rule_ids
                if scenario.get("expected_stop_processing_rule_ids") is not None:
                    assert [
                        rule["rule_id"] for rule in rule_result["rules"] if rule["stop_processing"]
                    ] == scenario["expected_stop_processing_rule_ids"]
                    assert rule_result["evaluation_scope"] == (
                        "Per-rule outcomes are included only when their snapshot matches the current, "
                        "non-stale Store Day audit version; otherwise treat outcomes as unavailable."
                    )
                if scenario.get("expected_rule_execution_order") is not None:
                    assert {
                        rule["rule_id"]: rule["execution_order"] for rule in rule_result["rules"]
                    } == scenario["expected_rule_execution_order"]
                if scenario.get("expected_rule_result_statuses") is not None:
                    assert rule_result["evaluation"]["status"] == "current"
                    assert {
                        item["rule_id"]: item["status"]
                        for item in rule_result["evaluation"]["rule_results"]
                    } == scenario["expected_rule_result_statuses"]
                for rule in scenario.get("configured_rules", []):
                    result = next(
                        row for row in rule_result["rules"] if row["rule_id"] == rule["id"]
                    )
                    assert result["total_name"] == rule["total_name"]
                    assert result["threshold"] == rule["threshold"]
                    assert result["threshold_currency"] == rule["threshold_currency"]
                    assert result["start_date"] == rule.get("start_date")
                    assert result["end_date"] == rule.get("end_date")
                    assert result["revision"] == rule["revision"]
                    assert result["enabled"] is rule.get("enabled", True)
                    assert result["status"] == rule.get("status", "Active")
                    matched_totals = [
                        total
                        for total in scenario.get("totals", [])
                        if total["name"] == rule["total_name"]
                        and total.get("level", "Store") == rule.get("balance_level", "Store")
                        and total.get("currency", "USD") == rule["threshold_currency"]
                    ]
                    assert len(matched_totals) == 1
                    matched_total = matched_totals[0]
                    variance = Decimal(matched_total["calculated"]) - Decimal(
                        matched_total["declared"]
                    )
                    assert variance == Decimal(matched_total["variance"])
                    observed_total = Decimal(matched_total["calculated"])
                    assert Decimal(scenario["amount"]) == abs(observed_total)
                    business_date = scenario.get("business_date", "2026-10-01")
                    date_applicable = (
                        rule.get("start_date") is None or rule["start_date"] <= business_date
                    ) and (rule.get("end_date") is None or rule["end_date"] >= business_date)
                    rule_applicable = (
                        rule.get("enabled", True)
                        and rule.get("status", "Active") == "Active"
                        and date_applicable
                    )
                    actual_breach = rule_applicable and rule_breaches(
                        observed_total,
                        Decimal(rule["threshold"]),
                        rule.get("comparison", "ABS_GT"),
                    )
                    assert actual_breach is scenario.get("expected_rule_breach", rule_applicable)
                if scenario["exception_type"] == "BALANCING_VARIANCE":
                    for manifest in scenario.get("control_manifests", []):
                        total = next(
                            (
                                row
                                for row in scenario.get("totals", [])
                                if row.get("name") == "CASH"
                            ),
                            None,
                        )
                        if total:
                            assert Decimal(manifest["declared_total"]) == Decimal(total["declared"])
                            assert Decimal(total["calculated"]) - Decimal(
                                manifest["declared_total"]
                            ) == Decimal(total["variance"])

                definition = ontology.get(scenario["exception_type"])
                source_rows = await case_source_rows(db, case, definition["evidence"])
                if scenario.get("shopify_order_revisions"):
                    revision_result = await tools.call("list_shopify_order_revisions", {})
                    expected_revision_ids = {
                        revision["id"] for revision in scenario["shopify_order_revisions"]
                    }
                    assert {
                        row["revision_source_record_id"] for row in revision_result["revisions"]
                    } == expected_revision_ids
                    assert expected_revision_ids <= tools.seen_ids
                    revision_evidence = evidence_for_requirement(
                        "Shopify order revision", source_rows
                    )
                    assert {row["source_record_id"] for row in revision_evidence} == (
                        expected_revision_ids
                    )
                if scenario["exception_type"] in {"BANK_VARIANCE", "MISSING_DEPOSIT"}:
                    bank_requirement = (
                        "Bank deposit detail"
                        if scenario["exception_type"] == "BANK_VARIANCE"
                        else "Bank statement"
                    )
                    bank_evidence = evidence_for_requirement(bank_requirement, source_rows)
                    processor_evidence = evidence_for_requirement(
                        "Processor settlement batch", source_rows
                    )
                    expected_by_source = {
                        source: {
                            f"source-{index}"
                            for index, record in enumerate(scenario["records"])
                            if record["source"] == source
                        }
                        for source in ("Processor", "Bank")
                    }
                    assert {item["source_record_id"] for item in bank_evidence} == (
                        expected_by_source["Bank"]
                    )
                    assert {item["source_record_id"] for item in processor_evidence} == (
                        expected_by_source["Processor"]
                    )
                configured_rule_evidence = evidence_for_requirement(
                    "Rule definition", source_rows, exception_type=scenario["exception_type"]
                )
                assert {item["source_record_id"] for item in configured_rule_evidence} == (
                    expected_rule_ids
                )
                case_totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(AuditTotal.store_day_id == store_day.id)
                        )
                    )
                    .scalars()
                    .all()
                    if store_day
                    else []
                )
                from integrations.ontology import nimbus

                complete_evidence = {
                    requirement: evidence_for_requirement(
                        requirement,
                        source_rows,
                        totals=case_totals,
                        exception_type=scenario["exception_type"],
                        totals_stale=store_day.totals_stale if store_day else False,
                        totals_audited=bool(scenario["store_day"].get("totals_audited")) if store_day else False,
                    )
                    for requirement in definition["evidence"]
                }
                recommendation = nimbus.investigate(db, case, [error], complete_evidence)
                await db.flush()
                # A `missing` record names a gap (e.g. an unusable tax code); it is not evidence.
                complete_investigation = all(
                    records
                    and not any(
                        record.get("truncated", False)
                        or record.get("stale", False)
                        or record.get("missing", False)
                        for record in records
                    )
                    for records in complete_evidence.values()
                )
                expected_status = (
                    "Ready for Decision" if complete_investigation else "Awaiting Evidence"
                )
                assert case.investigation_status == expected_status, scenario["id"]
                assert case.status == ("In Review" if complete_investigation else "Open")
                assert case.evidence_completeness == (
                    100
                    if complete_investigation
                    else int(
                        sum(
                            bool(records)
                            and not any(
                                record.get("truncated", False)
                                or record.get("stale", False)
                                or record.get("missing", False)
                                for record in records
                            )
                            for records in complete_evidence.values()
                        )
                        / len(definition["evidence"])
                        * 100
                    )
                )
                assert recommendation.action_class == (
                    "Source Sync Recheck"
                    if not complete_investigation
                    else "Manual Review"
                    if nimbus.agent_level(scenario["exception_type"]) == "collect"
                    else definition["disposition"][1]
                )
                if scenario.get("expected_investigation_status"):
                    assert case.investigation_status == scenario["expected_investigation_status"]
                    assert recommendation.action_class == scenario["expected_recommendation_action"]
                if scenario.get("expected_workflow"):
                    assert recommendation.expected_workflow == scenario["expected_workflow"]
                for requirement in scenario.get("expected_missing_evidence", []):
                    snapshot = (
                        await db.execute(
                            select(EvidenceSnapshot).where(
                                EvidenceSnapshot.case_id == case.id,
                                EvidenceSnapshot.evidence_type == requirement,
                            )
                        )
                    ).scalar_one()
                    assert snapshot.evidence_status == "Unavailable"
                    assert snapshot.evidence_data["source_record_ids"] == []
                for requirement in scenario.get("expected_partial_evidence", []):
                    snapshot = (
                        await db.execute(
                            select(EvidenceSnapshot).where(
                                EvidenceSnapshot.case_id == case.id,
                                EvidenceSnapshot.evidence_type == requirement,
                            )
                        )
                    ).scalar_one()
                    assert snapshot.evidence_status == "Partial"
                    assert snapshot.evidence_data["source_records_stale"] is True
                calculated_total_evidence = evidence_for_requirement(
                    "Calculated total",
                    source_rows,
                    totals=case_totals,
                    exception_type=scenario["exception_type"],
                    totals_stale=store_day.totals_stale if store_day else False,
                )
                assert {item["source_record_id"] for item in calculated_total_evidence} == {
                    total["total_id"] for total in scenario.get("totals", [])
                }
                if scenario.get("store_day", {}).get("totals_stale"):
                    assert calculated_total_evidence
                    assert all(item["stale"] is True for item in calculated_total_evidence)
                register_evidence = evidence_for_requirement(
                    "Register event log", source_rows, exception_type=scenario["exception_type"]
                )
                assert {item["source_record_id"] for item in register_evidence} == set(
                    expected_event_ids
                )
                control_evidence = evidence_for_requirement(
                    "POS control manifest", source_rows, exception_type=scenario["exception_type"]
                )
                assert {item["source_record_id"] for item in control_evidence} == set(
                    expected_manifest_ids
                )
                shopify_day_total_evidence = evidence_for_requirement(
                    "Shopify day total", source_rows, exception_type=scenario["exception_type"]
                )
                assert {item["source_record_id"] for item in shopify_day_total_evidence} == set(
                    expected_shopify_total_ids
                )
                item_catalog_evidence = evidence_for_requirement(
                    "Product table", source_rows, exception_type=scenario["exception_type"]
                )
                connector_evidence = evidence_for_requirement(
                    "Connector log", source_rows, exception_type=scenario["exception_type"]
                )
                assert {
                    item["source_record_id"] for item in connector_evidence
                } == expected_connector_ids
                if scenario.get("expected_catalog_status"):
                    assert item_catalog_evidence
                    catalog_evidence_ids = {
                        item["source_record_id"] for item in item_catalog_evidence
                    }
                    assert "source-0" in catalog_evidence_ids
                    if scenario.get("catalog_sync_state"):
                        expected_snapshot = (
                            "item-catalog:Shopify:generation:"
                            f"{scenario['catalog_sync_state']['applied_generation']}"
                        )
                        assert expected_snapshot in catalog_evidence_ids
                    item_snapshot = (
                        await db.execute(
                            select(EvidenceSnapshot).where(
                                EvidenceSnapshot.case_id == case.id,
                                EvidenceSnapshot.evidence_type == "Product table",
                            )
                        )
                    ).scalar_one()
                    assert item_snapshot.evidence_data["source_record_ids"]
                    assert "source-0" in item_snapshot.evidence_data["source_record_ids"]
                    if scenario.get("catalog_sync_state"):
                        assert item_snapshot.evidence_status == "Complete"
                        expected_snapshot = (
                            "item-catalog:Shopify:generation:"
                            f"{scenario['catalog_sync_state']['applied_generation']}"
                        )
                        assert expected_snapshot in item_snapshot.evidence_data["source_record_ids"]
                        assert case.evidence_completeness == 100
                        assert case.investigation_status == "Ready for Decision"
                        assert recommendation.action_class == "Manual Review"
                    else:
                        assert item_snapshot.evidence_status == "Partial"
                        assert item_catalog_evidence[0]["truncated"] is True
                        assert case.evidence_completeness < 100
                        assert case.investigation_status == "Awaiting Evidence"
                        assert recommendation.action_class == "Source Sync Recheck"

                for record, transaction_id, source_id in expected_rows:
                    row = next(row for row in rows if row["transaction_id"] == transaction_id)
                    assert row["source_system"] == record["source"]
                    assert row["type"] == record["type"]
                    assert Decimal(row["amount"]) == Decimal(record["amount"])
                    assert row["payment_reference"] == record["ref"]
                    assert row.get("original_reference") == record.get("original_reference")
                    if record.get("event_time"):
                        actual_event_time = datetime.fromisoformat(row["event_time"])
                        expected_event_time = datetime.fromisoformat(record["event_time"])
                        if actual_event_time.tzinfo is None:
                            actual_event_time = actual_event_time.replace(tzinfo=UTC)
                        if expected_event_time.tzinfo is None:
                            expected_event_time = expected_event_time.replace(tzinfo=UTC)
                        assert actual_event_time == expected_event_time
                    if record.get("reconciliation_status"):
                        assert row["status"] == record["reconciliation_status"]
                    source = await tools.call("get_source_record", {"source_record_id": source_id})
                    assert source["source_system"] == record["source"]
                    assert source["status"] == record.get("status", "Processed")
                    assert source["quarantine_reason"] == record.get("quarantine_reason")
                    assert json.loads(source["payload"]) == record["payload"]

                settlement_result = await tools.call("list_bank_settlement_records", {})
                expected_settlement_records = {
                    f"source-{index}": record
                    for index, record in enumerate(scenario["records"])
                    if record["source"] in {"Processor", "Bank"}
                }
                actual_settlement_records = {
                    record["source_record_id"]: record for record in settlement_result["records"]
                }
                assert set(actual_settlement_records) == set(expected_settlement_records)
                assert settlement_result["truncated_sources"] == []
                for source_id, expected in expected_settlement_records.items():
                    actual = actual_settlement_records[source_id]
                    assert actual["source_system"] == expected["source"]
                    assert actual["transaction_type"] == expected["type"]
                    assert Decimal(actual["amount"]) == Decimal(expected["amount"])
                    assert actual["currency"] == expected.get("currency", "USD")
                    assert actual["payment_reference"] == expected["ref"]
                    assert actual["settlement_reference"] == expected.get("settlement_reference")
                    assert actual["disposition"] == expected.get("disposition", "Open")
                assert set(actual_settlement_records) <= tools.seen_ids
                if scenario["id"] == "bank-variance-chargeback-linked-to-processor-batch":
                    processor_record = actual_settlement_records["source-0"]
                    bank_record = actual_settlement_records["source-1"]
                    assert (
                        processor_record["settlement_reference"]
                        == bank_record["settlement_reference"]
                    )
                    assert bank_record["disposition"] == "Chargeback"
                    assert abs(Decimal(bank_record["amount"])) == Decimal(scenario["amount"])
                if scenario["id"] == "missing-deposit-with-processor-settlement-only":
                    assert {
                        record["source_system"] for record in actual_settlement_records.values()
                    } == {"Processor"}

                expected_contradicted = set(scenario.get("expected_contradicted", []))
                expected_inconclusive = set(scenario.get("expected_inconclusive", []))
                expected_causes = (
                    set(scenario["expected_supported"])
                    | expected_contradicted
                    | expected_inconclusive
                    | set(scenario["expected_not_supported"])
                )
                assert expected_causes <= set(definition["known_causes"])
                assert len(expected_causes) == sum(
                    len(scenario.get(key, []))
                    for key in (
                        "expected_supported",
                        "expected_contradicted",
                        "expected_inconclusive",
                        "expected_not_supported",
                    )
                ), scenario["id"]

                if not expected_rows:
                    assert rows == []
                if not expected_rows and not expected_event_ids:
                    ungrounded = validate(
                        {
                            "summary": "No source evidence was returned.",
                            "hypotheses": [
                                {
                                    "cause": cause,
                                    "verdict": "supported",
                                    "cited_ids": [],
                                    "reasoning": "No source citation supplied.",
                                }
                                for cause in scenario["expected_not_supported"]
                            ],
                        },
                        tools.seen_ids,
                    )
                    assert all(
                        hypothesis["verdict"] == "inconclusive"
                        for hypothesis in ungrounded["hypotheses"]
                    )

                supported_citations = scenario.get("expected_supported_citations", {})
                contradicted_citations = scenario.get("expected_contradicted_citations", {})
                expected_cited_ids = {
                    citation_id
                    for citations in (
                        supported_citations,
                        contradicted_citations,
                        scenario.get("expected_inconclusive_citations", {}),
                    )
                    for citation_ids in citations.values()
                    for citation_id in citation_ids
                }
                assert expected_cited_ids <= tools.seen_ids, scenario["id"]
                hypotheses = (
                    [
                        {
                            "cause": cause,
                            "verdict": "supported",
                            "cited_ids": supported_citations[cause],
                            "reasoning": "The labeled fixture contains direct evidence.",
                        }
                        for cause in scenario["expected_supported"]
                    ]
                    + [
                        {
                            "cause": cause,
                            "verdict": "contradicted",
                            "cited_ids": contradicted_citations.get(cause, []),
                            "reasoning": "The cited fixture record contradicts this cause.",
                        }
                        for cause in expected_contradicted
                    ]
                    + [
                        {
                            "cause": cause,
                            "verdict": "inconclusive",
                            "cited_ids": scenario.get("expected_inconclusive_citations", {}).get(
                                cause, []
                            ),
                            "reasoning": "The available record does not distinguish this cause.",
                        }
                        for cause in expected_inconclusive
                    ]
                    + [
                        {
                            "cause": cause,
                            "verdict": "supported",
                            "cited_ids": [f"not-shown-{scenario['id']}"],
                            "reasoning": "No retrieved record supports this hypothesis.",
                        }
                        for cause in scenario["expected_not_supported"]
                    ]
                )
                validated = validate(
                    {"summary": "Fixture evaluation", "hypotheses": hypotheses},
                    tools.seen_ids,
                )
                by_cause = {item["cause"]: item for item in validated["hypotheses"]}
                assert all(
                    by_cause[cause]["verdict"] == "supported"
                    and by_cause[cause]["cited_ids"] == supported_citations[cause]
                    for cause in scenario["expected_supported"]
                )
                assert all(
                    by_cause[cause]["verdict"] == "contradicted"
                    and by_cause[cause]["cited_ids"]
                    == scenario.get("expected_contradicted_citations", {}).get(cause, [])
                    for cause in expected_contradicted
                )
                assert all(
                    by_cause[cause]["verdict"] == "inconclusive"
                    and by_cause[cause]["cited_ids"]
                    == scenario.get("expected_inconclusive_citations", {}).get(cause, [])
                    for cause in expected_inconclusive
                )
                assert all(
                    by_cause[cause]["verdict"] == "inconclusive"
                    and not by_cause[cause]["cited_ids"]
                    for cause in scenario["expected_not_supported"]
                )
        finally:
            await engine.dispose()

    asyncio.run(run())
