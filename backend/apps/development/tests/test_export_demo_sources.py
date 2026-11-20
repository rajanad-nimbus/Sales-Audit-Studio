import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal

from apps.audit.models import AuditEvent
from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as AuditException
from apps.development import export_demo_sources
from apps.ingest.models import SourceRecord
from apps.transactions.models import CanonicalTransaction
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_export_contains_only_marked_demo_records(monkeypatch, tmp_path):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            async with sessions() as db:
                now = datetime(2026, 10, 1, tzinfo=UTC)
                for name in ("demo", "unmarked"):
                    db.add(
                        Case(
                            id=name,
                            case_number=f"DEMO-SC-{name}",
                            case_type="Scenario demonstration",
                            business_date="2026-10-01",
                            store_id=name,
                        )
                    )
                    db.add(
                        AuditException(
                            id=f"e-{name}",
                            case_id=name,
                            exception_type="UNMATCHED_SALE",
                            exception_family="Audit",
                            source_system="POS",
                            detection_origin="Demo",
                            detection_rule_id="demo",
                            exception_amount=Decimal("5"),
                            estimated_exposure=Decimal("5"),
                            severity="High",
                            confidence="High",
                            close_impact="No",
                        )
                    )
                    db.add(
                        SourceRecord(
                            id=f"s-{name}",
                            source_system="POS",
                            source_version="demo",
                            source_record_id=name,
                            delivery_id=name,
                            payload=json.dumps({"receipt": name}).encode(),
                            payload_hash=name,
                            received_at=now,
                            source_event_time=now,
                        )
                    )
                    if name == "demo":
                        db.add(
                            SourceRecord(
                                id="quarantined-revision", source_system="Shopify",
                                source_version="demo", source_record_id=name,
                                delivery_id="demo-revision",
                                payload=json.dumps({"amount": "7", "source_record_id": name}).encode(),
                                payload_hash="revision", received_at=now, source_event_time=now,
                                status="Quarantined", quarantine_reason="Conflicting resubmission",
                            )
                        )
                    await db.flush()
                    db.add(
                        CanonicalTransaction(
                            id=f"t-{name}",
                            source_record_id=f"s-{name}",
                            business_date="2026-10-01",
                            transaction_date=now,
                            event_timestamp=now,
                            processing_timestamp=now,
                            settlement_date="2026-10-01",
                            transaction_type="Sale",
                            source_lineage="POS",
                            signed_amount=Decimal("5"),
                            store_id=name,
                            channel_id="demo",
                        )
                    )
                    await db.flush()
                    db.add(
                        ExceptionTransaction(exception_id=f"e-{name}", transaction_id=f"t-{name}")
                    )
                    if name == "demo":
                        db.add(
                            AuditEvent(
                                id="marker",
                                event_type="DEMO_SCENARIO_CREATED",
                                actor="demo.seed",
                                object_type="Case",
                                object_id=name,
                                case_id=name,
                                action_description="Synthetic",
                                after_state={"scenario_id": "demo-sale"},
                            )
                        )
                await db.commit()
            monkeypatch.setattr(export_demo_sources, "async_session", sessions)
            monkeypatch.setenv("NIMBUS_EXPORT_DIR", str(tmp_path))
            await export_demo_sources.main()
            output = json.loads((tmp_path / "demo-source-records.json").read_text())
            assert len(output["cases"]) == 1
            assert output["cases"][0]["scenario"] == "demo-sale"
            assert output["cases"][0]["transactions"][0]["source_payload"] == {"receipt": "demo"}
            revisions = output["cases"][0]["shopify_order_revisions"]
            assert len(revisions) == 1
            assert revisions[0]["source_record_id"] == "quarantined-revision"
            assert revisions[0]["external_record_id"] == "demo"
            assert revisions[0]["status"] == "Quarantined"
            assert revisions[0]["quarantine_reason"] == "Conflicting resubmission"
            assert revisions[0]["payload"] == {"amount": "7", "source_record_id": "demo"}
            assert output["cases"][0]["scenario"] == "demo-sale"
        finally:
            await engine.dispose()

    asyncio.run(run())
