"""Oracle ReSA audit-rule ordering and store-day short-circuit scenarios."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.controls.foundation.models import FoundationReference
from apps.ingest import audit_rules, reconciliation
from apps.ingest.audit_rules import run_configured_transaction_rules
from integrations.ontology.audit_controls import (
    AuditControls,
    AuditRulesUnavailable,
    TotalRule,
    TransactionRule,
)
from integrations.ontology.ontology_integration import integration
from models import (
    AuditTotal,
    Base,
    CanonicalTransaction,
    Case,
    SalesAuditErrorDefinition,
    StoreDay,
    TransactionLine,
)
from models import Exception as DBException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def transaction(store_id: str, amount: str, business_date: str = "2026-10-01"):
    return SimpleNamespace(
        store_id=store_id,
        business_date=business_date,
        transaction_type="Sale",
        signed_amount=Decimal(amount),
        reconciliation_status="Unmatched",
        processing_timestamp=datetime(2026, 10, 2, 7, 30, tzinfo=UTC),
    )


def test_a_stop_rule_halts_later_rules_for_its_store_day_only(monkeypatch):
    stop = TransactionRule(
        id="missing-prerequisite",
        name="Required data missing",
        error_code="MISSING_PREREQUISITE",
        conditions=({"field": "signed_amount", "operator": "gt", "value": "0"},),
        execution_order=10,
        stop_processing=True,
    )
    later = TransactionRule(
        id="later-check",
        name="Later audit check",
        error_code="LATER_AUDIT_CHECK",
        conditions=({"field": "signed_amount", "operator": "lt", "value": "0"},),
        execution_order=20,
    )
    controls = AuditControls(release_id="test", transaction_rules=(stop, later))
    monkeypatch.setattr(integration, "audit_controls", lambda: controls)

    findings = []

    def capture(code, _amount, row, **_details):
        findings.append((code, row.store_id))

    async def scenario():
        await run_configured_transaction_rules(
            db=object(),
            transactions=[
                transaction("S1", "10.00"),
                transaction("S1", "-10.00"),
                transaction("S2", "-10.00"),
                transaction("S1", "-10.00", "2026-10-02"),
            ],
            flag=capture,
        )

    asyncio.run(scenario())

    assert findings == [
        ("MISSING_PREREQUISITE", "S1"),
        ("LATER_AUDIT_CHECK", "S2"),
        ("LATER_AUDIT_CHECK", "S1"),
    ]


def test_effective_dated_transaction_rule_includes_both_boundaries_only(monkeypatch):
    rule = TransactionRule(
        id="seasonal-high-value",
        name="Seasonal high-value sale",
        error_code="SEASONAL_HIGH_VALUE",
        conditions=({"field": "signed_amount", "operator": "gt", "value": "0"},),
        start_date="2026-11-01",
        end_date="2026-11-30",
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", transaction_rules=(rule,)),
    )
    findings = []
    dates = ("2026-10-31", "2026-11-01", "2026-11-30", "2026-12-01")

    asyncio.run(
        run_configured_transaction_rules(
            db=object(),
            transactions=[transaction("S1", "10.00", day) for day in dates],
            flag=lambda code, _amount, row, **_details: findings.append((code, row.business_date)),
        )
    )

    assert findings == [
        ("SEASONAL_HIGH_VALUE", "2026-11-01"),
        ("SEASONAL_HIGH_VALUE", "2026-11-30"),
    ]


def test_future_business_date_uses_synced_store_timezone_and_keeps_overnight_day_valid(monkeypatch):
    rule = TransactionRule(
        id="future-business-date",
        name="Future business date",
        error_code="FUTURE_DATED_TRANSACTION",
        conditions=(
            {"field": "business_date", "operator": "after_store_local_intake_date", "value": None},
        ),
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-test", transaction_rules=(rule,)),
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="store-la",
                            category="Store",
                            code="LA",
                            name="Los Angeles",
                            active=True,
                            attributes={"iana_timezone": "America/Los_Angeles"},
                        ),
                        FoundationReference(
                            id="store-ktm",
                            category="Store",
                            code="KTM",
                            name="Kathmandu",
                            active=True,
                            attributes={"iana_timezone": "Asia/Kathmandu"},
                        ),
                    ]
                )
                await db.flush()
                rows = [
                    transaction("LA", "12.00", "2026-10-01"),  # Previous Store Day after midnight
                    transaction("LA", "12.00", "2026-10-02"),  # Today in LA
                    transaction("LA", "12.00", "2026-10-03"),  # Future in LA
                    transaction("KTM", "12.00", "2026-10-02"),  # Today in Kathmandu
                    transaction("KTM", "12.00", "2026-10-03"),  # Future in Kathmandu
                ]
                findings = []
                await run_configured_transaction_rules(
                    db,
                    rows,
                    lambda code, _amount, row, **_details: findings.append(
                        (code, row.store_id, row.business_date)
                    ),
                )
                return findings
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == [
        ("FUTURE_DATED_TRANSACTION", "LA", "2026-10-03"),
        ("FUTURE_DATED_TRANSACTION", "KTM", "2026-10-03"),
    ]


def test_future_date_rule_fails_closed_when_an_active_store_timezone_is_missing(monkeypatch):
    rule = TransactionRule(
        id="future-business-date",
        name="Future business date",
        error_code="FUTURE_DATED_TRANSACTION",
        conditions=(
            {"field": "business_date", "operator": "after_store_local_intake_date", "value": None},
        ),
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-test", transaction_rules=(rule,)),
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    FoundationReference(
                        id="store-no-timezone",
                        category="Store",
                        code="S1",
                        name="Store 1",
                        active=True,
                        attributes={},
                    )
                )
                await db.flush()
                with pytest.raises(AuditRulesUnavailable, match="iana_timezone"):
                    await run_configured_transaction_rules(
                        db,
                        [transaction("S1", "12.00", "2026-10-03")],
                        lambda *_args, **_kwargs: None,
                    )
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_approved_rule_can_flag_return_without_original_sale_reference(monkeypatch):
    """A missing return reference is reported only when an approved rule requires it."""
    rule = TransactionRule(
        id="return-reference-required",
        name="Return reference required",
        error_code="RETURN_REF_REQ",
        record_type="Return",
        conditions=({"field": "original_reference", "operator": "is_empty"},),
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-test", transaction_rules=(rule,)),
    )
    missing = transaction("S1", "-12.00")
    missing.transaction_type = "Return"
    missing.original_reference = None
    whitespace = transaction("S1", "-5.00")
    whitespace.transaction_type = "Return"
    whitespace.original_reference = "   "
    referenced_return = transaction("S1", "-8.00")
    referenced_return.transaction_type = "Return"
    referenced_return.original_reference = "POS-SALE-1"
    sale = transaction("S1", "20.00")
    sale.transaction_type = "Sale"
    sale.original_reference = None
    findings = []

    asyncio.run(
        run_configured_transaction_rules(
            db=object(),
            transactions=[missing, whitespace, referenced_return, sale],
            flag=lambda code, amount, row, **details: findings.append((code, amount, row, details)),
        )
    )

    assert [(code, amount, row) for code, amount, row, _ in findings] == [
        ("RETURN_REF_REQ", Decimal("12.00"), missing),
        ("RETURN_REF_REQ", Decimal("5.00"), whitespace),
    ]
    assert all(
        details["detection_rule_id"] == "return-reference-required" for _, _, _, details in findings
    )


def test_approved_sale_line_rule_flags_negative_prices_once_and_ignores_returns(monkeypatch):
    rule = TransactionRule(
        id="negative-sale-price",
        name="Negative selling price",
        error_code="NEGATIVE_SELLING_PRICE",
        conditions=({"field": "unit_price", "operator": "lt", "value": "0"},),
        record_type="Sale",
        evaluation_scope="TransactionLine",
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="approved-test", transaction_rules=(rule,)),
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                def transaction_row(transaction_id, transaction_type, amount):
                    return CanonicalTransaction(
                        id=transaction_id,
                        business_date="2026-10-01",
                        transaction_date=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        event_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        processing_timestamp=datetime(2026, 10, 1, 10, tzinfo=UTC),
                        settlement_date="2026-10-01",
                        transaction_type=transaction_type,
                        source_lineage="pos-map-v1",
                        currency="USD",
                        signed_amount=Decimal(amount),
                        store_id="S1",
                        channel_id="store",
                        reconciliation_status="Unmatched",
                    )

                bad_sale = transaction_row("bad-sale", "Sale", "5.00")
                good_sale = transaction_row("good-sale", "Sale", "10.00")
                return_tx = transaction_row("valid-return", "Return", "-5.00")
                db.add_all([bad_sale, good_sale, return_tx])
                db.add_all(
                    [
                        TransactionLine(
                            id="bad-line-1",
                            transaction_id=bad_sale.id,
                            line_no=2,
                            item_code="SKU-NEG-1",
                            quantity=Decimal("1"),
                            unit_price=Decimal("-5.00"),
                            gross_amount=Decimal("-5.00"),
                        ),
                        TransactionLine(
                            id="bad-line-2",
                            transaction_id=bad_sale.id,
                            line_no=3,
                            item_code="SKU-NEG-2",
                            quantity=Decimal("1"),
                            unit_price=Decimal("-2.00"),
                            gross_amount=Decimal("-2.00"),
                        ),
                        TransactionLine(
                            id="good-line",
                            transaction_id=good_sale.id,
                            line_no=1,
                            item_code="SKU-OK",
                            quantity=Decimal("1"),
                            unit_price=Decimal("10.00"),
                            gross_amount=Decimal("10.00"),
                        ),
                        TransactionLine(
                            id="return-line",
                            transaction_id=return_tx.id,
                            line_no=1,
                            item_code="SKU-RETURN",
                            quantity=Decimal("-1"),
                            unit_price=Decimal("5.00"),
                            gross_amount=Decimal("-5.00"),
                        ),
                    ]
                )
                await db.flush()
                findings = []
                await run_configured_transaction_rules(
                    db,
                    [bad_sale, good_sale, return_tx],
                    lambda code, amount, row, **details: findings.append(
                        (code, amount, row.id, details["detection_rule_id"])
                    ),
                )
                assert await audit_rules.recheck_correctable_detail(
                    db, [bad_sale, good_sale, return_tx], "NEGATIVE_SELLING_PRICE"
                ) == {"bad-sale"}
                (await db.get(TransactionLine, "bad-line-1")).unit_price = Decimal("5.00")
                (await db.get(TransactionLine, "bad-line-1")).gross_amount = Decimal("5.00")
                (await db.get(TransactionLine, "bad-line-2")).unit_price = Decimal("2.00")
                (await db.get(TransactionLine, "bad-line-2")).gross_amount = Decimal("2.00")
                assert await audit_rules.recheck_correctable_detail(
                    db, [bad_sale, good_sale, return_tx], "NEGATIVE_SELLING_PRICE"
                ) == set()
                return findings
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == [
        ("NEGATIVE_SELLING_PRICE", Decimal("7.00"), "bad-sale", "negative-sale-price")
    ]


def test_failing_stop_rule_exposes_global_order_boundary_for_retotal(monkeypatch):
    stop = TransactionRule(
        id="missing-prerequisite",
        name="Required data missing",
        error_code="MISSING_PREREQUISITE",
        conditions=({"field": "signed_amount", "operator": "gt", "value": "0"},),
        execution_order=10,
        stop_processing=True,
    )
    later = TransactionRule(
        id="later-stop",
        name="Later stop",
        error_code="LATER_STOP",
        conditions=({"field": "signed_amount", "operator": "lt", "value": "0"},),
        execution_order=20,
        stop_processing=True,
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", transaction_rules=(stop, later)),
    )

    result = asyncio.run(
        audit_rules.first_failing_stop_rule_key(
            object(),
            [transaction("S1", "10"), transaction("S1", "-1")],
            store_id="S1",
            business_date="2026-10-01",
        )
    )

    assert result == (10, "Required data missing", "missing-prerequisite")


def test_total_stop_rule_suppresses_later_ordered_transaction_rules(monkeypatch):
    earlier = TransactionRule(
        id="earlier-transaction-rule",
        name="Earlier transaction check",
        error_code="EARLIER_CHECK",
        conditions=({"field": "signed_amount", "operator": "gt", "value": "0"},),
        execution_order=10,
    )
    later = TransactionRule(
        id="later-transaction-rule",
        name="Later transaction check",
        error_code="LATER_CHECK",
        conditions=({"field": "signed_amount", "operator": "lt", "value": "0"},),
        execution_order=20,
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(
            release_id="test",
            total_rules=(
                TotalRule(
                    id="sales-total-stop",
                    name="Sales total stop",
                    total_name="POS Net",
                    execution_order=15,
                    balance_level="Store",
                    comparison="GT",
                    threshold=Decimal("100"),
                    threshold_currency="USD",
                    severity="Medium",
                    stop_processing=True,
                ),
            ),
            transaction_rules=(earlier, later),
        ),
    )
    findings = []

    def capture(code, _amount, row, **_details):
        findings.append((code, row.store_id))

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="day",
                        store_id="S1",
                        business_date="2026-10-01",
                        status="Closed",
                        audit_version=2,
                    )
                )
                db.add(
                    AuditTotal(
                        id="sales-total",
                        store_day_id="day",
                        audit_version=2,
                        total_name="POS Net",
                        level="Store",
                        calculated_amount=Decimal("120"),
                        currency="USD",
                    )
                )
                await db.flush()
                from apps.store_days.rule_evaluation import first_failing_total_stop_rule_key

                assert await first_failing_total_stop_rule_key(db, "S1", "2026-10-01") == (
                    15,
                    "Sales total stop",
                    "sales-total-stop",
                )
                await run_configured_transaction_rules(
                    db=db,
                    transactions=[transaction("S1", "10"), transaction("S1", "-10")],
                    flag=capture,
                )
        finally:
            await engine.dispose()

    asyncio.run(scenario())

    assert findings == [("EARLIER_CHECK", "S1")]


def test_absence_rules_run_after_source_day_audit_but_not_while_day_is_open(monkeypatch):
    absence = TransactionRule(
        id="no-orders",
        name="No matching sale",
        error_code="NO_MATCHING_SALE",
        conditions=(),
        record_type="Sale",
        evaluation_scope="StoreDayAbsence",
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", transaction_rules=(absence,)),
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(
                            id="open-day",
                            store_id="S1",
                            business_date="2026-10-01",
                            status="Open",
                        ),
                        StoreDay(
                            id="auditing-day",
                            store_id="S2",
                            business_date="2026-10-01",
                            status="Auditing",
                        ),
                        StoreDay(
                            id="closed-day",
                            store_id="S3",
                            business_date="2026-10-01",
                            status="Closed",
                        ),
                        StoreDay(
                            id="reopened-day",
                            store_id="S4",
                            business_date="2026-10-01",
                            status="Reopened",
                        ),
                    ]
                )
                await db.flush()
                findings = []

                def capture(code, amount, *rows, **scope):
                    findings.append((code, amount, scope["store_id"], scope["business_date"]))

                await audit_rules.run_configured_transaction_rules(
                    db,
                    [],
                    capture,
                    business_date="2026-10-01",
                )
                assert findings == [
                    ("NO_MATCHING_SALE", Decimal("0"), "S2", "2026-10-01"),
                    ("NO_MATCHING_SALE", Decimal("0"), "S3", "2026-10-01"),
                    ("NO_MATCHING_SALE", Decimal("0"), "S4", "2026-10-01"),
                ]
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_reconciliation_raises_absence_case_for_a_closed_day(monkeypatch):
    absence = TransactionRule(
        id="no-orders",
        name="No matching sale",
        error_code="NO_MATCHING_SALE",
        conditions=(),
        record_type="Sale",
        evaluation_scope="StoreDayAbsence",
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", transaction_rules=(absence,)),
    )

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        StoreDay(
                            id="closed-day",
                            store_id="S1",
                            business_date="2026-10-01",
                            status="Closed",
                        ),
                        SalesAuditErrorDefinition(
                            code="NO_MATCHING_SALE",
                            description="No matching sale",
                            short_description="No matching sale",
                            recommended_solution="Review the Store Day transactions.",
                        ),
                    ]
                )
                await db.commit()

                result = await reconciliation.reconcile(db, "2026-10-01", store_ids={"S1"})
                retry_result = await reconciliation.reconcile(db, "2026-10-01", store_ids={"S1"})

                case = (await db.execute(select(Case))).scalar_one()
                assert result["exceptions"] == {"NO_MATCHING_SALE": 1}
                assert result["cases_created"] == 1
                assert retry_result["exceptions"] == {}
                assert retry_result["cases_created"] == 0
                assert await db.scalar(select(func.count(Case.id))) == 1
                assert await db.scalar(select(func.count(DBException.id))) == 1
                assert case.store_id == "S1" and case.business_date == "2026-10-01"
                assert (await db.get(StoreDay, "closed-day")).status == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(scenario())
