"""Characterize export selection following an agent-resolved duplicate POS sale."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from apps.cases.models import Exception as DBException
from apps.cash.routes import CashControlBody, CashDepositBody, declare_cash, record_deposit
from apps.exports import routes as export_routes
from apps.exports.schemas import RunIn
from apps.exports.selection import build
from apps.store_days import automation
from apps.store_days.closures import ReopenRequest, reopen_store_day
from apps.store_days.tests.test_store_day_agent import (
    DATE,
    day_of,
    load,
    pos_sale,
    run_with_db,
    shopify_feed,
)
from apps.system.models import SystemOption
from apps.system.options import EXPORT_UNIT_KEY
from models import (
    AuditEvent,
    AuditTotal,
    CanonicalTransaction,
    Case,
    CashControl,
    CashDeposit,
    ExportDestination,
)
from sqlalchemy import select


def test_transaction_export_selection_after_duplicate_resolution(tmp_path, monkeypatch):
    monkeypatch.setattr(export_routes, "EXPORT_DIR", tmp_path)

    async def scenario(db):
        db.add(SystemOption(key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)))
        dest = ExportDestination(id="dest", name="ERP", kind="file", format="json", config={})
        db.add(dest)
        duplicate = pos_sale("B", amount="20.00")
        duplicate["payment_reference"] = "PAY-2"
        await load(db, {"POS": [pos_sale("A", amount="20.00"), duplicate]})
        await automation.run_store_day_agent(db, DATE)
        rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
        assert len(rows) == 2
        original = next(row for row in rows if row.disposition != "Duplicate")
        copy = next(row for row in rows if row.disposition == "Duplicate")
        cases = (await db.execute(select(Case))).scalars().all()
        assert len(cases) == 1 and cases[0].status == "Closed"
        event = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "DUPLICATE_SALE_EXCLUDED")
            )
        ).scalar_one()
        assert event.after_state["original_transaction_id"] == original.id
        assert event.after_state["matched_fields"] == [
            "transaction type",
            "balanced transaction detail",
            "customer identity",
            "currency and amount",
            "tender type and cashier",
            "item codes, quantities, prices, overrides, and tax detail",
            "discount type, code, scope, and amount",
            "tax code, rate, taxable amount, and tax amount",
            "tender lines",
        ]
        assert {
            event.after_state["original_payment_reference"],
            event.after_state["copy_payment_reference"],
        } == {"PAY-1", "PAY-2"}
        records, items, _, _ = await build(db, dest, "audited_transactions")
        selected_ids = {item[0] for item in items}
        assert original.id in selected_ids
        assert copy.id not in selected_ids
        assert len(records) == 1
        delivery = await export_routes.run_export(
            RunIn(destination_id=dest.id, dataset="audited_transactions"),
            db,
            {"user": "it", "role": "it"},
        )
        assert delivery["status"] == "Sent"
        payload = json.loads(Path(delivery["response_ref"]).read_text())
        exported = {record["transaction_id"]: record for record in payload["records"]}
        assert set(exported) == {original.id}
        assert Decimal(exported[original.id]["amount"]) == Decimal("20")
        ack = await export_routes.acknowledge(
            delivery["id"],
            export_routes.AckIn(reference="test-receiver"),
            db,
            {"user": "it", "role": "it"},
        )
        assert ack["status"] == "Acknowledged"
        assert (await build(db, dest, "audited_transactions"))[1] == []

    run_with_db(scenario)


def test_duplicate_with_original_forty_dollar_controls_exports_without_finance_posting_status():
    async def scenario(db):
        duplicate = pos_sale("B", amount="20.00")
        duplicate["payment_reference"] = "PAY-2"
        await load(
            db,
            {
                "POS": [pos_sale("A", amount="20.00"), duplicate],
                "POSControl": [
                    {
                        "source_record_id": "control",
                        "store_id": "S1",
                        "business_date": DATE,
                        "declared_count": 2,
                        "declared_total": "40.00",
                        "currency": "USD",
                    }
                ],
            },
            shopify_feed("S1"),
        )
        await automation.open_days_with_data(db, DATE)
        declaration = await declare_cash(
            CashControlBody(
                store_id="S1", business_date=DATE, register_id="R1", declared_cash=Decimal("40")
            ),
            db,
            {"user": "finance", "role": "finance"},
        )
        assert declaration["status"] == "Balanced"
        deposit = await record_deposit(
            CashDepositBody(
                store_id="S1",
                business_date=DATE,
                deposit_reference="bank-1",
                deposited_amount=Decimal("40"),
            ),
            db,
            {"user": "finance", "role": "finance"},
        )
        assert deposit["status"] == "Balanced"
        result = await automation.run_store_day_agent(db, DATE)
        day = await day_of(db, "S1")
        finance_reference = Case(
            id="finance-posting-reference",
            case_number="CASE-FINANCE-REFERENCE",
            case_type="Finance posting reference",
            business_date=DATE,
            store_id="S1",
            currency="USD",
            status="Open",
        )
        db.add_all(
            [
                finance_reference,
                DBException(
                    id="finance-posting-reference-error",
                    case_id=finance_reference.id,
                    exception_type="GL_VARIANCE",
                    exception_family="Finance Handoff",
                    source_system="Finance",
                    detection_origin="Finance",
                    detection_rule_id="legacy-finance-reference",
                    exception_amount=Decimal("20.00"),
                    estimated_exposure=Decimal("0.00"),
                    severity="Low",
                    confidence="Medium",
                    close_impact="No",
                ),
            ]
        )
        await db.flush()
        cases = (await db.execute(select(Case))).scalars().all()
        totals = (
            (
                await db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert result["closed"] == 1 and day.status == "Closed"
        await reopen_store_day(
            "S1",
            DATE,
            ReopenRequest(rationale="Review cash declaration after duplicate resolution"),
            db,
            {"user": "finance", "role": "finance"},
        )
        recount = await declare_cash(
            CashControlBody(
                store_id="S1", business_date=DATE, register_id="R1", declared_cash=Decimal("40")
            ),
            db,
            {"user": "finance", "role": "finance"},
        )
        assert (recount["expected_amount"], recount["variance_amount"], recount["status"]) == (
            Decimal("20"),
            Decimal("-20"),
            "Over/Short",
        )
        control = await db.get(CashControl, declaration["id"])
        await db.refresh(control)
        assert (control.expected_amount, control.variance_amount, control.status) == (
            Decimal("20"),
            Decimal("-20"),
            "Over/Short",
        )
        deposit_row = await db.get(CashDeposit, deposit["id"])
        await db.refresh(deposit_row)
        assert (deposit_row.expected_amount, deposit_row.variance_amount, deposit_row.status) == (
            Decimal("40"),
            Decimal("0"),
            "Balanced",
        )
        assert {(c.case_type, c.status) for c in cases} == {
            ("Duplicate Sales", "Closed"),
            ("Finance posting reference", "Open"),
            ("Incomplete Feed", "Open"),
        }
        dest = ExportDestination(
            id="store-day-dest", name="ERP", kind="file", format="json", config={}
        )
        db.add(dest)
        await db.flush()
        records, items, _, _ = await build(db, dest, "audited_transactions")
        assert records == [] and items == []
        for name in ("POS Control Declared",):
            total = next(t for t in totals if t.total_name == name)
            assert (total.calculated_amount, total.declared_amount, total.variance_amount) == (
                Decimal("20"),
                Decimal("40"),
                Decimal("-20"),
            )

        # An open Finance posting reference does not gate the audited sales export.
        records, items, _, _ = await build(db, dest, "audited_transactions")
        assert records == [] and items == []
        for case in cases:
            if case.id != finance_reference.id:
                case.status = "Closed"
        day.status = "Closed"
        await db.flush()
        records, items, _, _ = await build(db, dest, "audited_transactions")
        pos_rows = (
            (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.source_lineage == "pos-map-v1"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(pos_rows) == 2
        exported_ids = {item[0] for item in items}
        original = next(row for row in pos_rows if row.disposition != "Duplicate")
        copy = next(row for row in pos_rows if row.disposition == "Duplicate")
        assert original.id in exported_ids
        assert copy.id not in exported_ids
        record_ids = {record["transaction_id"] for record in records}
        assert original.id in record_ids
        assert copy.id not in record_ids

    run_with_db(scenario)
