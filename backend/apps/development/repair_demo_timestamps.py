"""Normalize fixture timestamps for synthetic cases that have not been investigated."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from database import async_session
from sqlalchemy import select

from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as AuditException
from apps.ingest.models import SourceRecord
from apps.transactions.models import CanonicalTransaction


async def main():
    scenarios = json.loads((Path(__file__).parents[2] / "evals/scenarios.json").read_text())
    default = datetime(2026, 10, 1, 10, tzinfo=UTC)
    changed = 0
    async with async_session() as db:
        for scenario in scenarios:
            key = hashlib.sha256(scenario["id"].encode()).hexdigest()[:16].upper()
            case = (
                await db.execute(
                    select(Case).where(
                        Case.case_number == f"DEMO-SC-{key}", Case.investigation_status == "Pending"
                    )
                )
            ).scalar_one_or_none()
            if not case:
                continue
            case.created_at = datetime.fromisoformat(
                scenario.get("case_created_at", default.isoformat())
            )
            pairs = (
                await db.execute(
                    select(CanonicalTransaction, SourceRecord)
                    .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
                    .join(
                        ExceptionTransaction,
                        ExceptionTransaction.transaction_id == CanonicalTransaction.id,
                    )
                    .join(AuditException, AuditException.id == ExceptionTransaction.exception_id)
                    .where(AuditException.case_id == case.id)
                )
            ).all()
            for transaction, source in pairs:
                payload = json.loads(source.payload)
                matches = [
                    r
                    for r in scenario["records"]
                    if r["source"] == source.source_system
                    and r["ref"] == transaction.payment_reference
                    and r["payload"] == payload
                ]
                if len(matches) != 1:
                    continue
                record = matches[0]
                event = datetime.fromisoformat(record.get("event_time", default.isoformat()))
                source.received_at = datetime.fromisoformat(
                    record.get("received_at", default.isoformat())
                )
                source.source_event_time = event
                transaction.event_timestamp = event
                transaction.transaction_date = event
                transaction.processing_timestamp = default
            changed += 1
        await db.commit()
    print(f"Normalized {changed} pending synthetic cases")


if __name__ == "__main__":
    asyncio.run(main())
