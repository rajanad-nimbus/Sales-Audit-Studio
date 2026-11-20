"""Export only source records linked to synthetic demo scenarios."""

import asyncio
import json
import os
from pathlib import Path

from database import async_session
from sqlalchemy import select

from apps.audit.models import AuditEvent
from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as AuditException
from apps.controls.foundation.models import FoundationReference
from apps.controls.rules.models import ConfiguredAuditRule
from apps.ingest.models import RegisterEvent, SourceRecord
from apps.store_days.models import AuditTotal, StoreDay
from apps.totals.models import AuditTotalDefinition  # noqa: F401 - foreign key metadata
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)


def amount(value):
    return str(value) if value is not None else None


async def main():
    output = []
    async with async_session() as db:
        cases = (
            await db.execute(
                select(Case, AuditEvent)
                .join(AuditEvent, AuditEvent.case_id == Case.id)
                .where(
                    Case.case_number.like("DEMO-SC-%"),
                    AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
                    AuditEvent.actor == "demo.seed",
                )
                .order_by(Case.case_number)
            )
        ).all()
        for case, marker in cases:
            transactions = (
                await db.execute(
                    select(CanonicalTransaction, SourceRecord)
                    .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                    .join(
                        ExceptionTransaction,
                        ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                    )
                    .join(AuditException, AuditException.id == ExceptionTransaction.exception_id)
                    .where(AuditException.case_id == case.id)
                    .order_by(CanonicalTransaction.id)
                )
            ).all()
            data = []
            for transaction, source in transactions:
                txid = transaction.id
                lines = (
                    (
                        await db.execute(
                            select(TransactionLine)
                            .where(TransactionLine.transaction_id == txid)
                            .order_by(TransactionLine.line_no)
                        )
                    )
                    .scalars()
                    .all()
                )
                tenders = (
                    (
                        await db.execute(
                            select(TransactionTender).where(
                                TransactionTender.transaction_id == txid
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                taxes = (
                    (
                        await db.execute(
                            select(TransactionTax).where(TransactionTax.transaction_id == txid)
                        )
                    )
                    .scalars()
                    .all()
                )
                discounts = (
                    (
                        await db.execute(
                            select(TransactionDiscount).where(
                                TransactionDiscount.transaction_id == txid
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                data.append(
                    {
                        "transaction_id": txid,
                        "source_record_id": source.id,
                        "source": source.source_system,
                        "type": transaction.transaction_type,
                        "amount": amount(transaction.signed_amount),
                        "currency": transaction.currency,
                        "payment_reference": transaction.payment_reference,
                        "source_status": source.status,
                        "received_at": source.received_at.isoformat(),
                        "source_payload": json.loads(source.payload),
                        "lines": [
                            {
                                "line_no": x.line_no,
                                "item_code": x.item_code,
                                "quantity": amount(x.quantity),
                                "unit_price": amount(x.unit_price),
                                "gross_amount": amount(x.gross_amount),
                            }
                            for x in lines
                        ],
                        "tenders": [
                            {
                                "type": x.tender_type,
                                "amount": amount(x.amount),
                                "reference": x.reference,
                            }
                            for x in tenders
                        ],
                        "taxes": [
                            {
                                "tax_code": x.tax_code,
                                "rate": amount(x.rate),
                                "taxable_amount": amount(x.taxable_amount),
                                "tax_amount": amount(x.tax_amount),
                            }
                            for x in taxes
                        ],
                        "discounts": [
                            {"kind": x.kind, "amount": amount(x.amount)} for x in discounts
                        ],
                    }
                )
            original_record_ids = {source.source_record_id for _, source in transactions}
            revisions = (
                (
                    await db.execute(
                        select(SourceRecord)
                        .where(
                            SourceRecord.source_system == "Shopify",
                            SourceRecord.status == "Quarantined",
                            SourceRecord.source_record_id.in_(original_record_ids),
                        )
                        .order_by(SourceRecord.received_at, SourceRecord.id)
                    )
                )
                .scalars()
                .all()
                if original_record_ids
                else []
            )
            events = (
                (
                    await db.execute(
                        select(RegisterEvent)
                        .where(
                            RegisterEvent.store_id == case.store_id,
                            RegisterEvent.business_date == case.business_date,
                        )
                        .order_by(RegisterEvent.event_time, RegisterEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            key = case.case_number.removeprefix("DEMO-SC-")
            delivery_rows = (
                (
                    await db.execute(
                        select(SourceRecord).where(
                            SourceRecord.delivery_id == f"DEMO-{key}",
                            SourceRecord.source_system.in_(("POSControl", "Shopify")),
                        )
                    )
                )
                .scalars()
                .all()
            )
            control_records = []
            for record in delivery_rows:
                payload = json.loads(record.payload)
                if record.source_system == "POSControl" or payload.get("record_type") == "DayTotal":
                    control_records.append(
                        {
                            "source_record_id": record.id,
                            "source": record.source_system,
                            "status": record.status,
                            "payload": payload,
                        }
                    )
            references = (
                (
                    await db.execute(
                        select(FoundationReference).where(
                            FoundationReference.updated_by == "demo.seed",
                            FoundationReference.name.like(f"Demo {key}:%"),
                        )
                    )
                )
                .scalars()
                .all()
            )
            totals = (
                (
                    await db.execute(
                        select(AuditTotal)
                        .join(StoreDay, StoreDay.id == AuditTotal.store_day_id)
                        .where(
                            StoreDay.store_id == case.store_id,
                            StoreDay.business_date == case.business_date,
                        )
                    )
                )
                .scalars()
                .all()
            )
            exceptions = (
                (await db.execute(select(AuditException).where(AuditException.case_id == case.id)))
                .scalars()
                .all()
            )
            rules = (
                (
                    await db.execute(
                        select(ConfiguredAuditRule).where(
                            ConfiguredAuditRule.id.in_([e.detection_rule_id for e in exceptions])
                        )
                    )
                )
                .scalars()
                .all()
            )
            connector_logs = (
                (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.object_type == "ShopifySync",
                            AuditEvent.actor == "demo.shopify-scheduler",
                            AuditEvent.after_state["store_id"].as_string() == case.store_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            rule_snapshots = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .join(StoreDay, StoreDay.id == AuditEvent.object_id)
                        .where(
                            AuditEvent.object_type == "StoreDay",
                            AuditEvent.event_type == "STORE_DAY_RULE_EVALUATION",
                            StoreDay.store_id == case.store_id,
                            StoreDay.business_date == case.business_date,
                        )
                    )
                )
                .scalars()
                .all()
            )
            catalog_snapshots = (
                (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.case_id == case.id,
                            AuditEvent.event_type == "DEMO_ITEM_CATALOG_SNAPSHOT",
                            AuditEvent.actor == "demo.seed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            gap_decisions = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .join(StoreDay, StoreDay.id == AuditEvent.object_id)
                        .where(
                            AuditEvent.object_type == "RegisterSequenceGap",
                            AuditEvent.event_type.in_(
                                (
                                    "REGISTER_SEQUENCE_GAP_DISMISSED",
                                    "REGISTER_SEQUENCE_GAP_RESTORED",
                                )
                            ),
                            StoreDay.store_id == case.store_id,
                            StoreDay.business_date == case.business_date,
                        )
                    )
                )
                .scalars()
                .all()
            )
            output.append(
                {
                    "scenario": (marker.after_state or {}).get("scenario_id"),
                    "case_number": case.case_number,
                    "case_id": case.id,
                    "store_id": case.store_id,
                    "business_date": case.business_date,
                    "exceptions": [
                        {
                            "id": e.id,
                            "type": e.exception_type,
                            "rule_id": e.detection_rule_id,
                            "amount": amount(e.exception_amount),
                        }
                        for e in exceptions
                    ],
                    "transactions": data,
                    "shopify_order_revisions": [
                        {
                            "source_record_id": revision.id,
                            "external_record_id": revision.source_record_id,
                            "status": revision.status,
                            "received_at": revision.received_at.isoformat(),
                            "quarantine_reason": revision.quarantine_reason,
                            "payload": json.loads(revision.payload),
                        }
                        for revision in revisions
                    ],
                    "control_records": control_records,
                    "reference_data": [
                        {
                            "id": r.id,
                            "category": r.category,
                            "code": r.code,
                            "name": r.name,
                            "active": r.active,
                            "attributes": r.attributes,
                        }
                        for r in references
                    ],
                    "store_day_totals": [
                        {
                            "id": t.id,
                            "name": t.total_name,
                            "audit_version": t.audit_version,
                            "calculated": amount(t.calculated_amount),
                            "declared": amount(t.declared_amount),
                            "variance": amount(t.variance_amount),
                            "currency": t.currency,
                        }
                        for t in totals
                    ],
                    "configured_rules": [
                        {
                            "id": r.id,
                            "name": r.name,
                            "total_name": r.total_name,
                            "comparison": r.comparison,
                            "threshold": amount(r.threshold),
                            "status": r.status,
                            "enabled": r.enabled,
                        }
                        for r in rules
                    ],
                    "rule_evaluations": [event.after_state for event in rule_snapshots],
                    "catalog_snapshots": [
                        {"event_id": event.id, "details": event.after_state}
                        for event in catalog_snapshots
                    ],
                    "sequence_gap_decisions": [
                        {
                            "event_id": event.id,
                            "type": event.event_type,
                            "actor": event.actor,
                            "details": event.after_state,
                        }
                        for event in gap_decisions
                    ],
                    "connector_logs": [
                        {
                            "event_id": event.id,
                            "type": event.event_type,
                            "description": event.action_description,
                            "details": event.after_state,
                        }
                        for event in connector_logs
                    ],
                    "register_events": [
                        {
                            "event_id": event.id,
                            "type": event.event_type,
                            "transaction_number": event.transaction_number,
                            "reason_code": event.reason_code,
                            "amount": amount(event.amount),
                            "details": event.details,
                        }
                        for event in events
                    ],
                }
            )
    target = (
        Path(os.getenv("NIMBUS_EXPORT_DIR", str(Path(__file__).parents[3] / "exports")))
        / "demo-source-records.json"
    )
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"synthetic": True, "cases": output}, indent=2) + "\n")
    temp.replace(target)
    print(f"Exported synthetic source records for {len(output)} cases to {target}")


if __name__ == "__main__":
    asyncio.run(main())
