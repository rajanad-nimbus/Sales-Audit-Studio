"""Run every scenario of the POS matrix through real ingest and reconciliation."""

import asyncio
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.controls.foundation.models import FoundationReference
from apps.ingest import reconciliation, scenarios, service
from apps.system.models import SystemOption
from apps.system.options import CARD_NUMBER_MASK_KEY, CARD_SECURITY_LEVEL_KEY
from models import Base, StoreDay
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture(autouse=True)
def no_live_model(monkeypatch):
    """Keep scenario results deterministic when developer credentials are present."""
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


ALL = scenarios.scenarios()
SINGLE_ERRORS = [scenario for scenario in ALL if len(scenario.pos) == 1 and scenario.expect]
RETURN_ERRORS = [scenario for scenario in ALL if "RETURN_OVER_SOLD" in scenario.expect]


def raised(scenario: scenarios.Scenario) -> set[str]:
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="scenario-register",
                            category="Register",
                            code="R1",
                            name="Register 1",
                            active=True,
                        ),
                        FoundationReference(
                            id="scenario-cashier",
                            category="Cashier",
                            code="C1",
                            name="Cashier 1",
                            active=True,
                        ),
                        FoundationReference(
                            id="scenario-store",
                            category="Store",
                            code=scenarios.STORE,
                            name="Scenario store",
                            active=True,
                            attributes={"effective_from": scenarios.DAY},
                        ),
                    ]
                )
                for code in scenario.catalog:
                    db.add(
                        FoundationReference(
                            id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                        )
                    )
                result = await service.ingest(db, "POS", "pos", scenario.pos)
                assert result["quarantined"] == 0, result
                if scenario.processor:
                    await service.ingest(db, "Processor", "processor", scenario.processor)
                await reconciliation.reconcile(db)
                exception_rows = (await db.execute(select(DBException))).scalars().all()
                types = [row.exception_type for row in exception_rows]
                if scenario.expect:
                    expected_rows = [
                        row for row in exception_rows if row.exception_type in scenario.expect
                    ]
                    assert {row.exception_type for row in expected_rows} == scenario.expect
                    assert all(row.case_id for row in expected_rows)
                    cases = (
                        (
                            await db.execute(
                                select(Case).where(
                                    Case.id.in_({row.case_id for row in expected_rows})
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert cases and all(case.status == "Open" for case in cases)
                    created_case_ids = set(
                        (
                            await db.execute(
                                select(AuditEvent.object_id).where(
                                    AuditEvent.event_type == "CASE_CREATED",
                                    AuditEvent.object_id.in_({case.id for case in cases}),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert created_case_ids == {case.id for case in cases}
                # This matrix asserts transaction audit rules. Reconciliation-level
                # exceptions such as UNMATCHED_SALE are verified in their own cases.
                return set(types) & scenarios.AUDIT_ERRORS
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_scenario_names_are_unique():
    names = [s.name for s in ALL]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("scenario", ALL, ids=[s.name for s in ALL])
def test_scenario_raises_exactly_the_expected_audit_errors(scenario):
    actual = raised(scenario)
    assert actual & scenarios.AUDIT_ERRORS == scenario.expect
    assert actual <= scenarios.AUDIT_ERRORS


def test_matrix_covers_every_tender_type_and_every_error_rule():
    tenders = {t["tender_type"] for s in ALL for r in s.pos for t in r["tenders"]}
    assert tenders >= {"Cash", "Card", "Voucher", "GiftCard", "StoreCredit", "Other"}
    assert set().union(*(s.expect for s in ALL)) == scenarios.AUDIT_ERRORS
    assert {s.group for s in ALL} >= {"sale", "discount", "return", "edge", "exchange", "error"}


def test_exchange_demo_scenarios_explicitly_group_the_two_exchange_components():
    for scenario_name in (
        "exchange even",
        "exchange customer pays more",
        "exchange customer refunded the difference",
    ):
        scenario = next(item for item in ALL if item.name == scenario_name)
        grouped_records = [
            record for record in scenario.pos if record.get("source_transaction_group_id")
        ]
        assert len(grouped_records) == 2
        assert {record["record_type"] for record in grouped_records} == {"Sale", "Return"}
        assert len({record["source_transaction_group_id"] for record in grouped_records}) == 1


def test_header_only_transaction_raises_item_detail_missing():
    scenario = next(s for s in ALL if s.name == "error transaction has no item detail")
    assert raised(scenario) == {"ITEM_DETAIL_MISSING"}


@pytest.mark.parametrize(
    ("security_level", "expected_status", "canonical_count"),
    [("Restricted Access", "Processed", 1), ("Block", "Quarantined", 0)],
)
def test_card_security_option_redacts_or_blocks_source_records(
    security_level, expected_status, canonical_count
):
    """The retailer option must mask card data by default and quarantine it in Block mode."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime.now(UTC)
                db.add_all(
                    [
                        SystemOption(
                            key=CARD_SECURITY_LEVEL_KEY,
                            value=security_level,
                            updated_at=now,
                        ),
                        SystemOption(key=CARD_NUMBER_MASK_KEY, value="*", updated_at=now),
                    ]
                )
                record = {
                    "source_record_id": "card-security-sale",
                    "event_time": "2026-10-01T10:00:00Z",
                    "record_type": "Sale",
                    "amount": "100.00",
                    "store_id": "S1",
                    "tender_type": "Card",
                    "payment_reference": "4111111111111111",
                    "details": {"card_number": "4111111111111111", "cvv": "123"},
                }

                result = await service.ingest(db, "POS", "card-security", [record])
                source = (await db.execute(select(service.SourceRecord))).scalar_one()
                canonical = (await db.execute(select(service.CanonicalTransaction))).scalars().all()
                payload = source.payload.decode()

                assert source.status == expected_status
                assert result["quarantined"] == (1 if expected_status == "Quarantined" else 0)
                assert len(canonical) == canonical_count
                assert "4111111111111111" not in payload
                assert '"cvv": "[REDACTED]"' in payload
                if expected_status == "Processed":
                    assert '"card_number": "****1111"' in payload
                    assert canonical[0].payment_reference == "****1111"
                else:
                    assert source.quarantine_reason == (
                        "Cardholder data is blocked by the configured card security policy"
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("scenario", SINGLE_ERRORS, ids=[s.name for s in SINGLE_ERRORS])
def test_single_transaction_audit_errors_are_held_from_erp_selection(scenario):
    """Exercise the project matrix through the local transaction-export gate."""
    from apps.exports.selection import build
    from apps.system.models import SystemOption
    from apps.system.options import EXPORT_UNIT_KEY
    from models import CanonicalTransaction, ExportDestination

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                clean = next(s for s in ALL if s.name == "sale cash flat")
                db.add_all(
                    [
                        FoundationReference(
                            id="export-register",
                            category="Register",
                            code="R1",
                            name="Register 1",
                            active=True,
                        ),
                        FoundationReference(
                            id="export-cashier",
                            category="Cashier",
                            code="C1",
                            name="Cashier 1",
                            active=True,
                        ),
                        FoundationReference(
                            id="export-store",
                            category="Store",
                            code=scenarios.STORE,
                            name="Scenario store",
                            active=True,
                            attributes={"effective_from": scenarios.DAY},
                        ),
                        FoundationReference(
                            id="export-control-store",
                            category="Store",
                            code="CONTROL",
                            name="Control store",
                            active=True,
                            attributes={"effective_from": scenarios.DAY},
                        ),
                    ]
                )
                for code in set(scenario.catalog) | {"SHIRT", "PEN"}:
                    db.add(
                        FoundationReference(
                            id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                        )
                    )
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                assert (await service.ingest(db, "POS", "pos", scenario.pos))["quarantined"] == 0
                control = {
                    **clean.pos[0],
                    "store_id": "CONTROL",
                    "source_record_id": "clean-control",
                }
                assert (await service.ingest(db, "POS", "control", [control]))["quarantined"] == 0
                if scenario.processor:
                    await service.ingest(db, "Processor", "processor", scenario.processor)
                await reconciliation.reconcile(db)
                errors = (await db.execute(select(DBException.exception_type))).scalars().all()
                assert scenario.expect <= set(errors)
                transaction = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.source_lineage == service.LINEAGE["POS"],
                            CanonicalTransaction.store_id != "CONTROL",
                        )
                    )
                ).scalar_one()
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert transaction.id not in {item[0] for item in items}
                clean_transaction = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.store_id == "CONTROL"
                        )
                    )
                ).scalar_one()
                assert clean_transaction.id in {item[0] for item in items}
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("scenario", RETURN_ERRORS, ids=[s.name for s in RETURN_ERRORS])
def test_over_return_export_selection_preserves_the_original_sale(scenario):
    """Check the local transaction gate for each project over-return example."""
    from apps.exports.selection import build
    from apps.system.models import SystemOption
    from apps.system.options import EXPORT_UNIT_KEY
    from models import CanonicalTransaction, ExportDestination

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for code in scenario.catalog:
                    db.add(
                        FoundationReference(
                            id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                        )
                    )
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                assert (await service.ingest(db, "POS", "pos", scenario.pos))["quarantined"] == 0
                if scenario.processor:
                    await service.ingest(db, "Processor", "processor", scenario.processor)
                await reconciliation.reconcile(db)
                exceptions = (
                    (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "RETURN_OVER_SOLD"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert exceptions
                transactions = (
                    (
                        await db.execute(
                            select(CanonicalTransaction).where(
                                CanonicalTransaction.source_lineage == service.LINEAGE["POS"]
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                _, items, _, _ = await build(db, destination, "audited_transactions")
                selected = {item[0] for item in items}
                assert all(t.id in selected for t in transactions if t.transaction_type == "Sale")
                if scenario.name == "return twice the same item":
                    returns = sorted(
                        (t for t in transactions if t.transaction_type == "Return"),
                        key=lambda t: (t.event_timestamp, t.processing_timestamp, t.id),
                    )
                    assert len(returns) == 2
                    assert returns[0].id in selected
                    assert returns[1].id not in selected
                    assert sum(e.exception_amount for e in exceptions) == Decimal("113")
                else:
                    assert all(
                        t.id not in selected for t in transactions if t.transaction_type == "Return"
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_repeated_return_after_first_export_only_flags_the_later_return(tmp_path, monkeypatch):
    """Characterize the same matrix example when the two returns arrive in separate runs."""
    from pathlib import Path

    from apps.exports import routes as export_routes
    from apps.exports.schemas import RunIn
    from apps.exports.selection import build
    from apps.system.models import SystemOption
    from apps.system.options import EXPORT_UNIT_KEY
    from models import CanonicalTransaction, ExportDestination

    monkeypatch.setattr(export_routes, "EXPORT_DIR", tmp_path)
    scenario = next(s for s in ALL if s.name == "return twice the same item")

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                assert (await service.ingest(db, "POS", "first", scenario.pos[:2]))[
                    "quarantined"
                ] == 0
                first_reconcile = await reconciliation.reconcile(db)
                assert "RETURN_OVER_SOLD" not in first_reconcile["exceptions"]
                rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
                first_ids = {row.id for row in rows}
                delivery = await export_routes.run_export(
                    RunIn(destination_id=destination.id, dataset="audited_transactions"),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert delivery["status"] == "Sent"
                payload = json.loads(Path(delivery["response_ref"]).read_text())
                assert {record["transaction_id"] for record in payload["records"]} == first_ids
                await export_routes.acknowledge(
                    delivery["id"],
                    export_routes.AckIn(reference="test-receiver"),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert (await service.ingest(db, "POS", "second", scenario.pos[2:]))[
                    "quarantined"
                ] == 0
                second_reconcile = await reconciliation.reconcile(db)
                assert "RETURN_OVER_SOLD" in second_reconcile["exceptions"]
                error = (
                    await db.execute(
                        select(DBException).where(DBException.exception_type == "RETURN_OVER_SOLD")
                    )
                ).scalar_one()
                assert error.exception_amount == Decimal("113")
                rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
                later = next(row for row in rows if row.id not in first_ids)
                assert later.transaction_type == "Return"
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert later.id not in {item[0] for item in items}
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("missing_checks", ["true", "false"])
@pytest.mark.parametrize("export_before_overreturn_audit", [False, True])
@pytest.mark.parametrize("original_prior_day", [False, True])
def test_over_return_before_original_sale_is_reaudited_when_sale_arrives(
    missing_checks, export_before_overreturn_audit, original_prior_day, tmp_path, monkeypatch
):
    """Characterize late linkage and the next reconciliation for the project example."""
    from apps.exports import routes as export_routes
    from apps.exports.schemas import RunIn
    from apps.exports.selection import build
    from apps.ingest.routes import refresh_audit_errors
    from apps.system.models import SystemOption
    from apps.system.options import DUPLICATE_MISSING_CHECKS_KEY, EXPORT_UNIT_KEY
    from models import CanonicalTransaction, ExportDestination

    scenario = next(s for s in ALL if s.name == "return more than sold")
    monkeypatch.setattr(export_routes, "EXPORT_DIR", tmp_path)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    SystemOption(
                        key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                    )
                )
                db.add(
                    SystemOption(
                        key=DUPLICATE_MISSING_CHECKS_KEY,
                        value=missing_checks,
                        updated_at=datetime.now(UTC),
                    )
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                returned_record = {**scenario.pos[1], "transaction_number": "2"}
                sale_record = {**scenario.pos[0], "transaction_number": "1"}
                if original_prior_day:
                    sale_record["event_time"] = "2026-09-30T10:00:00Z"
                assert (await service.ingest(db, "POS", "return-first", [returned_record]))[
                    "quarantined"
                ] == 0
                first = await reconciliation.reconcile(db)
                assert "RETURN_OVER_SOLD" not in first["exceptions"]
                assert "MISSING_TRAN" not in first["exceptions"]
                assert "RETURN_LINK_UNRESOLVED" in first["exceptions"]
                returned = (await db.execute(select(CanonicalTransaction))).scalar_one()
                assert returned.transaction_number == "2"
                assert returned.original_transaction_id is None
                assert (returned.reconciliation_status, returned.disposition) == (
                    "Exception",
                    "Awaiting",
                )
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert returned.id not in {item[0] for item in items}
                if export_before_overreturn_audit:
                    delivery = await export_routes.run_export(
                        RunIn(destination_id=destination.id, dataset="audited_transactions"),
                        db,
                        {"user": "it", "role": "it"},
                    )
                    assert delivery == {
                        "dry_run": False,
                        "count": 0,
                        "message": "Nothing new to export.",
                    }
                assert (await service.ingest(db, "POS", "sale-late", [sale_record]))[
                    "quarantined"
                ] == 0
                await db.refresh(returned)
                assert returned.original_transaction_id is not None
                assert (returned.reconciliation_status, returned.disposition) == (
                    ("Exception", "Awaiting")
                )
                if export_before_overreturn_audit:
                    unresolved_error = (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "RETURN_LINK_UNRESOLVED"
                            )
                        )
                    ).scalar_one()
                    unresolved_case = await db.get(Case, unresolved_error.case_id)
                    unresolved_case.status = "Closed"  # Simulate validation of the exact new Sale.
                    await db.flush()
                    delivery = await export_routes.run_export(
                        RunIn(destination_id=destination.id, dataset="audited_transactions"),
                        db,
                        {"user": "it", "role": "it"},
                    )
                    assert delivery["status"] == "Sent"
                    payload = json.loads(Path(delivery["response_ref"]).read_text())
                    assert {record["transaction_id"] for record in payload["records"]} == {
                        returned.id
                    }
                sale = await db.get(CanonicalTransaction, returned.original_transaction_id)
                sale_day = await db.scalar(
                    select(StoreDay).where(
                        StoreDay.store_id == returned.store_id,
                        StoreDay.business_date == sale.business_date,
                    )
                )
                if sale_day is None:
                    sale_day = StoreDay(
                        id="sale-day",
                        store_id=returned.store_id,
                        business_date=sale.business_date,
                        status="Closed",
                    )
                    db.add(sale_day)
                else:
                    sale_day.status = "Closed"
                await db.flush()
                second = await refresh_audit_errors(
                    business_date=sale.business_date,
                    store_id=returned.store_id,
                    db=db,
                    user={"user": "finance", "role": "finance"},
                )
                assert "RETURN_OVER_SOLD" in second["exceptions"]
                errors = (
                    (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "RETURN_OVER_SOLD"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(errors) == 1
                assert returned.reconciliation_status == "Exception"
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert returned.id not in {item[0] for item in items}
                if export_before_overreturn_audit:
                    from apps.cash.routes import CashControlBody, declare_cash
                    from apps.cash.service import calculate_declaration
                    from apps.corrections.effects import effective_amounts
                    from apps.corrections.routes import (
                        AdjustmentBody,
                        approve_adjustment,
                        propose_adjustment,
                    )
                    from apps.totals.calculation import calculate_store_day, effective_definitions
                    from apps.totals.client_totals import CLIENT_TOTALS
                    from fastapi import HTTPException
                    from models import (
                        AuditTotalDefinition,
                        CashControl,
                        ExportItem,
                        TransactionLine,
                    )

                    error = (
                        await db.execute(
                            select(DBException).where(
                                DBException.exception_type == "RETURN_OVER_SOLD"
                            )
                        )
                    ).scalar_one()
                    case = await db.get(Case, error.case_id)
                    case.status = (
                        "Closed"  # Counterfactual to isolate the prior export reservation.
                    )
                    await db.flush()
                    _, items, _, _ = await build(db, destination, "audited_transactions")
                    assert returned.id not in {item[0] for item in items}
                    exported = (
                        (
                            await db.execute(
                                select(ExportItem).where(ExportItem.object_id == returned.id)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(exported) == 1 and exported[0].state == "Delivered"
                    case.status = "Open"  # Restore the detected case before exercising correction.
                    await db.flush()
                    with pytest.raises(HTTPException) as invalid:
                        await propose_adjustment(
                            AdjustmentBody(
                                transaction_id=returned.id,
                                adjustment_type="Item",
                                proposed_values={"item": "SHIRT", "quantity": "1"},
                                rationale="Test hypothetical source quantity correction.",
                            ),
                            db,
                            {"user": "preparer", "role": "finance"},
                        )
                    assert invalid.value.status_code == 422
                    return_day = await db.scalar(
                        select(StoreDay).where(
                            StoreDay.store_id == returned.store_id,
                            StoreDay.business_date == returned.business_date,
                        )
                    )
                    if return_day is None:
                        return_day = StoreDay(
                            id="day",
                            store_id=returned.store_id,
                            business_date=returned.business_date,
                            status="Auditing",
                        )
                        db.add(return_day)
                    else:
                        return_day.status = "Auditing"
                    await db.flush()
                    declaration = await declare_cash(
                        CashControlBody(
                            store_id=returned.store_id,
                            business_date=returned.business_date,
                            declared_cash=Decimal("0"),
                        ),
                        db,
                        {"user": "finance", "role": "finance"},
                    )
                    control = await db.get(CashControl, declaration["id"])
                    before_cash_expected = control.expected_amount
                    db.add_all(
                        AuditTotalDefinition(**definition, revision=1)
                        for definition in CLIENT_TOTALS
                    )
                    await db.flush()
                    definitions = await effective_definitions(
                        db, returned.business_date, returned.store_id
                    )
                    before_totals = await calculate_store_day(
                        db, returned.store_id, returned.business_date, definitions
                    )
                    correction = await propose_adjustment(
                        AdjustmentBody(
                            transaction_id=returned.id,
                            adjustment_type="Amount",
                            proposed_values={"corrected_amount": "-113.00"},
                            rationale="Hypothetical amount correction for export test.",
                        ),
                        db,
                        {"user": "preparer", "role": "finance"},
                    )
                    approval = await approve_adjustment(
                        correction["id"], db, {"user": "reviewer", "role": "finance"}
                    )
                    assert approval["status"] == "Approved"
                    await db.refresh(case)
                    await db.refresh(returned)
                    assert case.status == "Open" and case.amount_needs_review
                    assert case.total_exception_amount == Decimal("226")
                    assert returned.reconciliation_status == "Exception"
                    return_day.status = "Closed"
                    await db.flush()
                    refreshed = await refresh_audit_errors(
                        business_date=returned.business_date,
                        store_id=returned.store_id,
                        db=db,
                        user={"user": "finance", "role": "finance"},
                    )
                    assert "RETURN_OVER_SOLD" not in refreshed["exceptions"]
                    records, correction_items, _, _ = await build(
                        db, destination, "transaction_corrections"
                    )
                    assert [item[0] for item in correction_items] == [correction["id"]]
                    assert records[0]["transaction_id"] == returned.id
                    assert records[0]["proposed_values"] == {"corrected_amount": "-113.00"}
                    line = (
                        await db.execute(
                            select(TransactionLine).where(
                                TransactionLine.transaction_id == returned.id
                            )
                        )
                    ).scalar_one()
                    assert line.quantity == Decimal("-2")
                    assert (await effective_amounts(db, [returned]))[returned.id] == Decimal("-113")
                    after_totals = await calculate_store_day(
                        db, returned.store_id, returned.business_date, definitions
                    )
                    cash_id = next(
                        definition.id for definition in definitions if definition.name == "CASH"
                    )
                    assert after_totals.source_totals[
                        ("POS Net", "Store", None)
                    ] - before_totals.source_totals[("POS Net", "Store", None)] == Decimal("113")
                    assert (
                        after_totals.configured_totals[cash_id]
                        == before_totals.configured_totals[cash_id]
                    )
                    assert after_totals.source_totals[("POS Net", "Store", None)] - sum(
                        after_totals.configured_totals[cash_id].values()
                    ) == Decimal("113")
                    await db.refresh(control)
                    assert control.expected_amount == before_cash_expected
                    await calculate_declaration(db, control)
                    assert returned.tender_type is None
                    expected_cash = Decimal("-226") if original_prior_day else Decimal("-22.60")
                    assert before_cash_expected == expected_cash
                    assert control.expected_amount == expected_cash
                    assert control.status == "Over/Short"
                    assert sum(after_totals.configured_totals[cash_id].values()) == (
                        Decimal("-226") if original_prior_day else Decimal("-22.60")
                    )
                    correction_delivery = await export_routes.run_export(
                        RunIn(destination_id=destination.id, dataset="transaction_corrections"),
                        db,
                        {"user": "it", "role": "it"},
                    )
                    assert correction_delivery["status"] == "Sent"
                    correction_payload = json.loads(
                        Path(correction_delivery["response_ref"]).read_text()
                    )
                    assert correction_payload["records"][0]["adjustment_id"] == correction["id"]
                    from apps.cases.routes_lifecycle import review_case_amounts
                    from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem

                    reviewed = await review_case_amounts(
                        case.id,
                        CaseAmountReview(
                            rationale="Hypothetical review of the corrected amount for this test.",
                            exceptions=[
                                CaseAmountReviewItem(
                                    exception_id=error.id, amount="113", exposure="113"
                                )
                            ],
                        ),
                        db,
                        {"user": "finance-reviewer", "role": "finance"},
                    )
                    assert reviewed.status == "Open" and not reviewed.amount_needs_review
                    assert reviewed.total_exception_amount == Decimal("113")
                    await db.refresh(returned)
                    assert returned.reconciliation_status == "Exception"
                    assert line.quantity == Decimal("-2")
                    from apps.agents.investigation_service import run_investigation
                    from models import EvidenceSnapshot

                    await service.ingest(
                        db,
                        "Bank",
                        "unrelated-bank",
                        [
                            {
                                "source_record_id": "unrelated-bank",
                                "record_type": "Deposit",
                                "event_time": "2026-10-01T15:00:00Z",
                                "store_id": returned.store_id,
                                "amount": "1",
                                "currency": "USD",
                                "payment_reference": "unrelated",
                            }
                        ],
                    )

                    recommendation = await run_investigation(db, reviewed, [error], use_agent=False)
                    assert reviewed.evidence_completeness == 100
                    assert (recommendation.disposition_type, recommendation.financial_impact) == (
                        "Escalation",
                        Decimal("113"),
                    )
                    await db.flush()
                    snapshots = (
                        (
                            await db.execute(
                                select(EvidenceSnapshot).where(
                                    EvidenceSnapshot.case_id == reviewed.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    evidence = {snapshot.evidence_type: snapshot for snapshot in snapshots}
                    original_ids = set(
                        evidence["Original sale"].evidence_data["canonical_transaction_ids"]
                    )
                    return_ids = set(
                        evidence["Return detail"].evidence_data["canonical_transaction_ids"]
                    )
                    unrelated = (
                        await db.execute(
                            select(CanonicalTransaction).where(
                                CanonicalTransaction.payment_reference == "unrelated"
                            )
                        )
                    ).scalar_one()
                    assert original_ids == return_ids
                    assert {returned.id, unrelated.id} <= original_ids
                    assert (
                        returned.original_transaction_id in original_ids
                    ) is not original_prior_day
                    second_destination = ExportDestination(
                        id="erp-2", name="Second ERP", kind="file", format="json", config={}
                    )
                    db.add(second_destination)
                    await db.flush()
                    _, before_items, _, _ = await build(
                        db, second_destination, "audited_transactions"
                    )
                    assert returned.id not in {item[0] for item in before_items}
                    from apps.cases.records import create_decision
                    from apps.cases.schemas import HumanDecisionCreate
                    from integrations.ontology import nimbus

                    await db.flush()
                    evaluation = nimbus.evaluate_policy(db, reviewed, recommendation)
                    assert evaluation.outcome == "RequireHuman"
                    decision = await create_decision(
                        HumanDecisionCreate(
                            case_id=reviewed.id,
                            recommendation_id=recommendation.id,
                            decision_type="Finance",
                            decision="Approved",
                            rationale="Simulated human approval to test escalation handling.",
                        ),
                        db,
                        {"user": "simulated-finance", "role": "finance"},
                    )
                    assert decision.authority_check == "RequireHuman"
                    assert reviewed.status == "Resolving"
                    from apps.cases.schemas import ValidationRunRequest
                    from apps.cases.workflows import execute_workflow, run_validation
                    from models import SourceRecord, Workflow

                    workflow = (
                        await db.execute(select(Workflow).where(Workflow.case_id == reviewed.id))
                    ).scalar_one()
                    executed = await execute_workflow(
                        workflow.id, db, {"user": "finance", "role": "finance"}
                    )
                    assert executed["state"] == "Reported"
                    await service.ingest(
                        db,
                        "Bank",
                        "fresh-bank",
                        [
                            {
                                "source_record_id": "fresh-unrelated-bank",
                                "record_type": "Deposit",
                                "event_time": "2026-10-01T16:00:00Z",
                                "store_id": returned.store_id,
                                "amount": "3",
                                "currency": "USD",
                                "payment_reference": "fresh-unrelated",
                            }
                        ],
                    )
                    fresh_record = (
                        await db.execute(
                            select(SourceRecord).where(
                                SourceRecord.source_record_id == "fresh-unrelated-bank"
                            )
                        )
                    ).scalar_one()
                    with pytest.raises(HTTPException) as unrelated_evidence:
                        await run_validation(
                            executed["validation_id"],
                            db,
                            ValidationRunRequest(
                                source_record_ids=[fresh_record.id],
                                rationale="Simulated unrelated evidence check.",
                            ),
                            {"user": "finance", "role": "finance"},
                        )
                    assert unrelated_evidence.value.status_code == 422
                    assert (
                        "investigated POS return evidence is stale"
                        in unrelated_evidence.value.detail
                    )
                    assert "rerun the investigation" in unrelated_evidence.value.detail
                    assert reviewed.status == "Pending Validation"
                    await db.refresh(returned)
                    assert (
                        returned.reconciliation_status == "Exception"
                        and line.quantity == Decimal("-2")
                    )
                    after_records, after_items, _, _ = await build(
                        db, second_destination, "audited_transactions"
                    )
                    assert returned.id not in {item[0] for item in after_items}
                    second_corrections, _, _, _ = await build(
                        db, second_destination, "transaction_corrections"
                    )
                    assert any(
                        row["adjustment_id"] == correction["id"] for row in second_corrections
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_late_original_sale_detects_overreturn_and_cases_hold_store_day_export():
    from apps.exports.selection import build
    from apps.ingest.sequence import find_gaps
    from apps.system.models import SystemOption
    from apps.system.options import DUPLICATE_MISSING_CHECKS_KEY, EXPORT_UNIT_KEY
    from models import CanonicalTransaction, Case, ExportDestination, StoreDay

    scenario = next(s for s in ALL if s.name == "return more than sold")
    unrelated = {
        **scenario.pos[0],
        "source_record_id": "earlier-sale",
        "payment_reference": "earlier-ref",
        "transaction_number": "1",
    }
    returned_record = {**scenario.pos[1], "transaction_number": "3"}

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        SystemOption(
                            key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                        ),
                        SystemOption(
                            key=DUPLICATE_MISSING_CHECKS_KEY,
                            value="true",
                            updated_at=datetime.now(UTC),
                        ),
                    ]
                )
                destination = ExportDestination(
                    id="erp", name="ERP", kind="file", format="json", config={}
                )
                db.add(destination)
                assert (await service.ingest(db, "POS", "gap", [unrelated, returned_record]))[
                    "quarantined"
                ] == 0
                result = await reconciliation.reconcile(db)
                assert "MISSING_TRAN" in result["exceptions"]
                assert "RETURN_LINK_UNRESOLVED" in result["exceptions"]
                assert "RETURN_OVER_SOLD" not in result["exceptions"]
                returned = (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.transaction_type == "Return"
                        )
                    )
                ).scalar_one()
                assert returned.original_transaction_id is None
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert returned.id not in {item[0] for item in items}
                assert await find_gaps(db, returned.business_date) == {
                    (returned.store_id, returned.business_date): {"R1": [2]}
                }
                sale = {**scenario.pos[0], "transaction_number": "2"}
                assert (await service.ingest(db, "POS", "late-sale", [sale]))["quarantined"] == 0
                await db.refresh(returned)
                assert returned.original_transaction_id is not None
                assert await find_gaps(db, returned.business_date) == {}
                second = await reconciliation.reconcile(db)
                assert "RETURN_OVER_SOLD" in second["exceptions"]
                case = (
                    await db.execute(
                        select(Case).where(Case.case_type == "Missing Transaction Number")
                    )
                ).scalar_one()
                assert case.status == "Open"
                return_case = (
                    await db.execute(
                        select(Case).where(Case.case_type == "Return Exceeds Original Sale")
                    )
                ).scalar_one()
                assert return_case.status == "Open"
                unresolved_link_case = (
                    await db.execute(
                        select(Case)
                        .join(DBException, DBException.case_id == Case.id)
                        .where(DBException.exception_type == "RETURN_LINK_UNRESOLVED")
                    )
                ).scalar_one()
                # Directly simulate a closed day to isolate store-day export selection.
                db.add(
                    StoreDay(
                        id="day",
                        store_id=returned.store_id,
                        business_date=returned.business_date,
                        status="Closed",
                        totals_stale=False,
                    )
                )
                option = await db.get(SystemOption, EXPORT_UNIT_KEY)
                option.value = "Store Day"
                await db.flush()
                _, store_day_items, _, _ = await build(db, destination, "audited_transactions")
                assert returned.id not in {item[0] for item in store_day_items}
                case.status = "Closed"  # Counterfactual: isolate this case's effect, not an actual resolution.
                return_case.status = "Closed"
                unresolved_link_case.status = "Closed"
                await db.flush()
                _, store_day_items, _, _ = await build(db, destination, "audited_transactions")
                assert returned.id in {item[0] for item in store_day_items}
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("header_cash", [False, True])
def test_cash_declaration_uses_tender_details_with_or_without_header_tender(header_cash):
    from apps.cash.routes import CashControlBody, declare_cash
    from apps.totals.calculation import calculate_store_day, effective_definitions
    from apps.totals.client_totals import CLIENT_TOTALS
    from models import AuditTotalDefinition, CashControl, StoreDay

    scenario = next(s for s in ALL if s.name == "sale cash flat")
    record = dict(scenario.pos[0])
    if header_cash:
        record["tender_type"] = "Cash"

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="day",
                        store_id=record["store_id"],
                        business_date="2026-10-01",
                        status="Auditing",
                    )
                )
                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                assert (await service.ingest(db, "POS", "sale", [record]))["quarantined"] == 0
                result = await declare_cash(
                    CashControlBody(
                        store_id=record["store_id"],
                        business_date="2026-10-01",
                        declared_cash=Decimal("121.48"),
                    ),
                    db,
                    {"user": "finance", "role": "finance"},
                )
                control = await db.get(CashControl, result["id"])
                assert control.expected_amount == Decimal("121.48")
                assert control.status == "Balanced"
                definitions = await effective_definitions(db, "2026-10-01", record["store_id"])
                totals = await calculate_store_day(
                    db, record["store_id"], "2026-10-01", definitions
                )
                cash_id = next(
                    definition.id for definition in definitions if definition.name == "CASH"
                )
                assert sum(totals.configured_totals[cash_id].values()) == Decimal("121.48")
        finally:
            await engine.dispose()

    asyncio.run(run())
