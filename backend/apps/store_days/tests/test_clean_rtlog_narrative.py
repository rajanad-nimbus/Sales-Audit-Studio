"""Clean store day using the checked-in synthetic RTLOG and supporting feeds."""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from apps.cases.records import create_decision
from apps.cases.schemas import HumanDecisionCreate, ValidationWaiveRequest
from apps.cases.workflows import execute_workflow, investigate_case, waive_validation
from apps.exports import routes as export_routes
from apps.exports.schemas import RunIn
from apps.exports.selection import build
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.service import ingest
from apps.store_days import automation
from apps.store_days.closures import (
    ClosureRequestBody,
    ReopenRequest,
    close_blocker,
    close_store_day,
    reopen_store_day,
    request_store_day_closure,
)
from apps.store_days.readiness import readiness
from apps.store_days.routes import retotal_store_day
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from fastapi import HTTPException
from models import (
    AuditEvent,
    AuditTotal,
    AuditTotalDefinition,
    CanonicalTransaction,
    Case,
    ExportDestination,
    FoundationReference,
)
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
DAY = "2026-11-19"


@pytest.mark.parametrize("ack_before_late", [False, True])
def test_clean_rtlog_and_supporting_feeds_close_without_a_person(
    tmp_path, monkeypatch, ack_before_late
):
    monkeypatch.setattr(export_routes, "EXPORT_DIR", tmp_path)
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")

    async def refresh_synthetic_release():
        return set()

    async def no_model_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)
    monkeypatch.setattr(llm, "narrate", no_model_narrative)

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
                FoundationReference(
                    id="store",
                    category="Store",
                    code="9753",
                    name="Store",
                    active=True,
                    attributes={"area": 4500},
                ),
                FoundationReference(
                    id="item", category="Item", code="QA-CLEAN-SHIRT", name="Shirt", active=True
                ),
            ]
        )
        db.add_all(AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS)
        await db.flush()
        request = PosLogRequest(
            format="rtlog",
            delivery_id="clean",
            content=(FIXTURES / "RTLOG_9753_20261119.DAT").read_text(),
        )
        first = await ingest_pos_log(request, db, {"user": "it", "role": "it"})
        replay = await ingest_pos_log(
            request.model_copy(update={"delivery_id": "clean-replay"}),
            db,
            {"user": "it", "role": "it"},
        )
        assert first["sales_and_returns"]["canonical_created"] == 1
        assert replay["sales_and_returns"]["canonical_created"] == 0
        assert replay["register_events"]["created"] == 0
        for system, records in json.loads(
            (FIXTURES / "clean-supporting-feeds.json").read_text()
        ).items():
            await ingest(db, system, f"feed-{system}", records)
        await reconciliation.reconcile(db, DAY)
        await db.commit()
        result = await automation.run_store_day_agent(db, DAY)
        day = await day_of(db, "9753", DAY)
        view = (await readiness(db, [day]))[day.id]
        cases = (await db.execute(select(Case).where(Case.store_id == "9753"))).scalars().all()
        assert result["closed"] == 1, (result, view, [(c.case_type, c.status) for c in cases])
        assert day.status == "Closed" and day.closed_by == automation.AGENT
        assert view["ingest"]["day_close"]["state"] == "Received"
        assert view["ingest"]["state"] == "Complete"
        assert view["audit"]["state"] == "Clean"
        assert not [case for case in cases if case.status != "Closed"]
        totals = (
            (
                await db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                        AuditTotal.level == "Store",
                    )
                )
            )
            .scalars()
            .all()
        )
        comparisons = {row.total_name: row for row in totals}
        assert comparisons["POS Control Declared"].variance_amount == Decimal("0")
        assert comparisons["POS Control Declared"].comparison_status == "MATCHED"
        assert comparisons["POS Control Declared"].variance_amount == Decimal("0")
        assert comparisons["POS Control Declared"].comparison_status == "MATCHED"
        assert comparisons["Processor to Bank Variance"].variance_amount is None
        assert comparisons["Processor to Bank Variance"].comparison_status == "MISSING_BOTH"
        for name, expected in (("CASH", "20"), ("CASHP", "20"), ("CASHO", "0")):
            total = next(row for row in totals if row.total_name == f"Configured: {name}")
            assert total.calculated_amount == Decimal(expected)
        pos = (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.store_id == "9753",
                    CanonicalTransaction.source_lineage == "pos-map-v1",
                )
            )
        ).scalar_one()
        destination = ExportDestination(
            id="dest", name="ERP", kind="file", format="json", config={}
        )
        db.add(destination)
        await db.flush()
        _, items, _, _ = await build(db, destination, "audited_transactions")
        assert pos.id in {item[0] for item in items}
        first_delivery = await export_routes.run_export(
            RunIn(destination_id="dest", dataset="audited_transactions"),
            db,
            {"user": "it", "role": "it"},
        )
        assert first_delivery["status"] == "Sent"
        if ack_before_late:
            ack = await export_routes.acknowledge(
                first_delivery["id"],
                export_routes.AckIn(reference="local-receiver-1"),
                db,
                {"user": "it", "role": "it"},
            )
            assert ack["status"] == "Acknowledged"
        events = (
            (await db.execute(select(AuditEvent.event_type).where(AuditEvent.object_id == day.id)))
            .scalars()
            .all()
        )
        assert "STORE_DAY_CLOSED" in events
        original_version = day.audit_version
        late = await ingest_pos_log(
            request.model_copy(update={"delivery_id": "clean-after-close"}),
            db,
            {"user": "it", "role": "it"},
        )
        assert late["sales_and_returns"]["canonical_created"] == 0
        assert late["register_events"]["created"] == 0
        day = await day_of(db, "9753", DAY)
        assert (day.status, day.audit_version, day.totals_stale) == (
            "Closed",
            original_version,
            False,
        )
        late_sale = await ingest(
            db,
            "POS",
            "late-new-sale",
            [
                {
                    "source_record_id": "late-new-sale",
                    "record_type": "Sale",
                    "store_id": "9753",
                    "event_time": f"{DAY}T12:00:00Z",
                    "amount": "5",
                    "register_id": "001",
                    "transaction_number": "late-new",
                    "tender_type": "Cash",
                    "lines": [{"item_code": "QA-CLEAN-SHIRT", "quantity": "1", "unit_price": "5"}],
                    "tenders": [{"tender_type": "Cash", "amount": "5"}],
                }
            ],
        )
        assert late_sale["canonical_created"] == 1
        await db.commit()
        day = await day_of(db, "9753", DAY)
        assert day.totals_stale is True
        assert day.status == "Closed"
        changed = (
            (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.object_id == day.id,
                        AuditEvent.event_type == "STORE_DAY_SOURCE_CHANGED",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(changed) == 1
        records, items, _, _ = await build(db, destination, "audited_transactions")
        assert items == []
        if ack_before_late:
            with pytest.raises(HTTPException) as refused:
                await reopen_store_day(
                    "9753",
                    DAY,
                    ReopenRequest(rationale="Review late sale"),
                    db,
                    {"user": "finance", "role": "finance"},
                )
            assert refused.value.status_code == 409
            assert "exports are final" in refused.value.detail
            assert "later day" in refused.value.detail
            from apps.corrections.routes import (
                AdjustmentBody,
                approve_adjustment,
                propose_adjustment,
            )

            late_pos = (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.store_id == "9753",
                        CanonicalTransaction.transaction_number == "late-new",
                    )
                )
            ).scalar_one()
            proposal = await propose_adjustment(
                AdjustmentBody(
                    transaction_id=late_pos.id,
                    adjustment_type="Amount",
                    proposed_values={"amount_delta": "1"},
                    rationale="Correct a late sale for this simulated test.",
                ),
                db,
                {"user": "preparer", "role": "it"},
            )
            approval = await approve_adjustment(
                proposal["id"], db, {"user": "reviewer", "role": "finance"}
            )
            assert approval["status"] == "Approved"
            day = await day_of(db, "9753", DAY)
            assert day.status == "Closed" and day.totals_stale is True
            assert late_pos.signed_amount == Decimal("5")
            _, early_items, _, _ = await build(db, destination, "transaction_corrections")
            assert proposal["id"] in {item[0] for item in early_items}
            from apps.system.models import SystemOption
            from apps.system.options import EXPORT_UNIT_KEY

            db.add(
                SystemOption(key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC))
            )
            await reconciliation.reconcile(db, DAY)
            records, items, _, _ = await build(db, destination, "audited_transactions")
            assert late_pos.id in {item[0] for item in items}
            assert (
                next(row for row in records if row["transaction_id"] == late_pos.id)["backpost"]
                is True
            )
            transaction_record = next(
                row for row in records if row["transaction_id"] == late_pos.id
            )
            assert Decimal(transaction_record["amount"]) == Decimal("5")
            corrections, correction_items, _, _ = await build(
                db, destination, "transaction_corrections"
            )
            correction = next(row for row in corrections if row["adjustment_id"] == proposal["id"])
            assert correction["transaction_id"] == late_pos.id
            assert Decimal(correction["original_amount"]) == Decimal("5")
            assert Decimal(correction["proposed_values"]["amount_delta"]) == Decimal("1")
            assert correction["business_date"] == DAY and correction["backpost"] is False
            assert proposal["id"] in {item[0] for item in correction_items}
            correction_delivery = await export_routes.run_export(
                RunIn(destination_id="dest", dataset="transaction_corrections"),
                db,
                {"user": "it", "role": "it"},
            )
            assert correction_delivery["status"] == "Sent"
            correction_payload = json.loads(Path(correction_delivery["response_ref"]).read_text())
            assert any(
                row["transaction_id"] == late_pos.id for row in correction_payload["records"]
            )
            assert late_pos.id in {
                item[0] for item in (await build(db, destination, "audited_transactions"))[1]
            }
            sale_delivery = await export_routes.run_export(
                RunIn(destination_id="dest", dataset="audited_transactions"),
                db,
                {"user": "it", "role": "it"},
            )
            assert sale_delivery["status"] == "Sent"
            sale_payload = json.loads(Path(sale_delivery["response_ref"]).read_text())
            assert any(row["transaction_id"] == late_pos.id for row in sale_payload["records"])
            return
        await reopen_store_day(
            "9753",
            DAY,
            ReopenRequest(rationale="Review late sale"),
            db,
            {"user": "finance", "role": "finance"},
        )
        await reconciliation.reconcile(db, DAY)
        await retotal_store_day("9753", DAY, db, {"user": "finance", "role": "finance"})
        day = await day_of(db, "9753", DAY)
        assert day.audit_version == original_version + 1 and day.totals_stale is False
        totals = (
            (
                await db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                        AuditTotal.total_name == "POS Control Declared",
                        AuditTotal.level == "Store",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(totals) == 1 and totals[0].variance_amount == Decimal("5")
        blocker = await close_blocker(db, day)
        assert blocker is None
        updated_view = (await readiness(db, [day]))[day.id]
        assert not updated_view["audit"]["audited"]
        with pytest.raises(HTTPException) as not_ready:
            await close_store_day("9753", DAY, db, {"user": "finance", "role": "finance"})
        assert not_ready.value.status_code == 422
        assert not updated_view["audit"]["audited"]
        _, items, _, _ = await build(db, destination, "audited_transactions")
        assert items == []
        await ingest(
            db,
            "POSControl",
            "supplemental-control",
            [
                {
                    "source_record_id": "late-control",
                    "store_id": "9753",
                    "business_date": DAY,
                    "declared_count": 1,
                    "declared_total": "5",
                    "currency": "USD",
                }
            ],
        )
        await ingest(
            db,
            "ERP",
            "supplemental-gl",
            [
                {
                    "source_record_id": "late-gl",
                    "record_type": "Posting",
                    "store_id": "9753",
                    "business_date": DAY,
                    "event_time": f"{DAY}T23:00:00Z",
                    "amount": "5",
                    "currency": "USD",
                }
            ],
        )
        await reconciliation.reconcile(db, DAY)
        await retotal_store_day("9753", DAY, db, {"user": "finance", "role": "finance"})
        day = await day_of(db, "9753", DAY)
        view = (await readiness(db, [day]))[day.id]
        cases = (await db.execute(select(Case).where(Case.store_id == "9753"))).scalars().all()
        assert view["ingest"]["state"] == "Control variance"
        assert view["audit"]["unexplained_variances"] == 0
        assert [(case.case_type, case.status) for case in cases] == [("Balancing Variance", "Open")]
        assert await close_blocker(db, day) is None
        case = cases[0]
        rec = await investigate_case(case.id, db, {"user": "finance", "role": "finance"})
        decision = HumanDecisionCreate(
            case_id=case.id,
            recommendation_id=rec.id,
            decision_type="Finance",
            decision="Approved",
            rationale="Review the balanced supplemental controls.",
        )
        await create_decision(decision, db, {"user": "finance", "role": "finance"})
        from models import Workflow

        workflow = (
            await db.execute(select(Workflow).where(Workflow.case_id == case.id))
        ).scalar_one()
        outcome = await execute_workflow(workflow.id, db, {"user": "finance", "role": "finance"})
        waived = await waive_validation(
            outcome["validation_id"],
            db,
            ValidationWaiveRequest(rationale="Controls reviewed manually in this test."),
            {"user": "finance", "role": "finance"},
        )
        assert (waived["case_status"], waived["verification_result"]) == ("Closed", "Waived")
        await request_store_day_closure(
            "9753",
            DAY,
            ClosureRequestBody(evidence_basis="Reviewed supplemental controls"),
            db,
            {"user": "requester", "role": "finance"},
        )
        closed = await close_store_day("9753", DAY, db, {"user": "approver", "role": "finance"})
        assert closed["status"] == "Closed"
        records, items, _, _ = await build(db, destination, "audited_transactions")
        late_pos = (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.store_id == "9753",
                    CanonicalTransaction.transaction_number == "late-new",
                )
            )
        ).scalar_one()
        assert pos.id not in {item[0] for item in items}
        assert late_pos.id in {item[0] for item in items}
        late_record = next(row for row in records if row["transaction_id"] == late_pos.id)
        assert late_record["backpost"] is True
        second_delivery = await export_routes.run_export(
            RunIn(destination_id="dest", dataset="audited_transactions", scope="backposts"),
            db,
            {"user": "it", "role": "it"},
        )
        assert second_delivery["status"] == "Sent"
        assert second_delivery["backposted_count"] > 0
        payloads = [json.loads(path.read_text()) for path in (tmp_path / "ERP").glob("*.json")]
        assert len(payloads) == 2
        payload = next(
            p for p in payloads if any(r["transaction_id"] == late_pos.id for r in p["records"])
        )
        assert all(r["transaction_id"] != pos.id for r in payload["records"])
        assert (
            next(r for r in payload["records"] if r["transaction_id"] == late_pos.id)["backpost"]
            is True
        )
        assert (await build(db, destination, "audited_transactions"))[1] == []
        path = Path(second_delivery["response_ref"])
        assert hashlib.sha256(path.read_bytes()).hexdigest() == second_delivery["payload_hash"]
        ack = await export_routes.acknowledge(
            second_delivery["id"],
            export_routes.AckIn(reference="local-receiver-2"),
            db,
            {"user": "it", "role": "it"},
        )
        assert ack["status"] == "Acknowledged"
        with pytest.raises(HTTPException) as duplicate_ack:
            await export_routes.acknowledge(
                second_delivery["id"],
                export_routes.AckIn(reference="replay"),
                db,
                {"user": "it", "role": "it"},
            )
        assert duplicate_ack.value.status_code == 409

    run_with_db(scenario)
