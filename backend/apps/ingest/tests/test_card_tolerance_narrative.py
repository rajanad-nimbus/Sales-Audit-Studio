"""Card narrative: characterize reconciliation with an explicitly supplied $5 policy."""

import asyncio
from decimal import Decimal

import pytest
from apps.ingest import reconciliation, service
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    Recommendation,
    ReconciliationMatch,
    ReconciliationPolicy,
    Workflow,
)
from models import Exception as ExceptionRow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest.fixture(autouse=True)
def no_live_model(monkeypatch):
    """Keep reconciliation scenarios deterministic even when the host has model credentials."""
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("processor_amount", "currency", "expected_match"),
    [
        ("47829.16", "USD", True),
        ("47825.74", "USD", True),
        ("47824.16", "USD", True),
        ("47824.15", "USD", False),
        ("47825.74", "EUR", False),
    ],
)
@pytest.mark.parametrize("sales_source", ["POS", "OMS"])
def test_card_reconciliation_under_a_five_dollar_usd_policy(
    processor_amount, currency, expected_match, sales_source
):
    """Verify accepted card differences retain a structured audit disposition."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ReconciliationPolicy(
                        id="policy",
                        name="test",
                        active=True,
                        amount_tolerance=Decimal("5"),
                        amount_tolerance_currency="USD",
                        settlement_day_tolerance=0,
                    )
                )
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "card-ref",
                    "currency": currency,
                }
                await service.ingest(
                    db,
                    sales_source,
                    f"{sales_source.lower()}-sale",
                    [
                        {
                            **common,
                            "source_record_id": f"{sales_source.lower()}-1",
                            "record_type": "Sale",
                            "amount": "47829.16",
                            "tenders": [{"tender_type": "Card", "amount": "47829.16"}],
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "Processor",
                    "processor",
                    [
                        {
                            **common,
                            "source_record_id": "capture",
                            "record_type": "Capture",
                            "amount": processor_amount,
                        }
                    ],
                )
                result = await reconciliation.reconcile(db, "2026-10-01")
                rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
                if expected_match:
                    assert result["matched_pairs"] == 1
                    assert "AMOUNT_MISMATCH" not in result["exceptions"]
                    assert all(
                        (r.reconciliation_status, r.disposition) == ("Matched", "Closed")
                        for r in rows
                    )
                    assert (
                        await db.execute(
                            select(ExceptionRow).where(
                                ExceptionRow.exception_type == "AMOUNT_MISMATCH"
                            )
                        )
                    ).scalars().all() == []
                    assert (await db.execute(select(ReconciliationMatch))).scalars().all() == []
                    assert (await db.execute(select(Case))).scalars().all() == []
                    assert (await db.execute(select(Recommendation))).scalars().all() == []
                    assert (await db.execute(select(Workflow))).scalars().all() == []
                    events = (
                        await db.execute(
                            select(AuditEvent).where(
                                AuditEvent.event_type == "CARD_TOLERANCE_MATCHED"
                            )
                        )
                    ).scalars().all()
                    if processor_amount == "47829.16" and currency == "USD":
                        assert len(events) == 0
                    else:
                        assert len(events) == 1
                        event = events[0]
                        assert event.event_type == "CARD_TOLERANCE_MATCHED"
                        assert event.object_id == next(
                            row.id
                            for row in rows
                            if row.source_lineage == service.LINEAGE[sales_source]
                        )
                        assert (
                            event.after_state["sales_source_lineage"]
                            == service.LINEAGE[sales_source]
                        )
                        assert event.after_state["difference"] == str(
                            Decimal(processor_amount) - Decimal("47829.16")
                        )
                        assert Decimal(event.after_state["tolerance"]) == Decimal("5")
                else:
                    assert result["matched_pairs"] == 0
                    assert "AMOUNT_MISMATCH" in result["exceptions"]
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("sales_type", "processor_type"), [("Sale", "Capture"), ("Return", "Refund")]
)
def test_oms_card_tender_reconciles_to_processor_without_matching_cash_tender(
    sales_type, processor_type
):
    """An OMS sale or return matches only its card portion, like a POS transaction."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ReconciliationPolicy(
                        id="policy",
                        name="test",
                        active=True,
                        amount_tolerance=Decimal("1.00"),
                        amount_tolerance_currency="USD",
                        settlement_day_tolerance=0,
                    )
                )
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "online-payment-1",
                    "currency": "USD",
                }
                await service.ingest(
                    db,
                    "OMS",
                    "oms-order",
                    [
                        {
                            **common,
                            "source_record_id": "oms-order-1",
                            "record_type": sales_type,
                            "amount": "100.00",
                            "tenders": [
                                {"tender_type": "Card", "amount": "80.00"},
                                {"tender_type": "Cash", "amount": "20.00"},
                            ],
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "Processor",
                    "processor-capture",
                    [
                        {
                            **common,
                            "source_record_id": "capture-1",
                            "record_type": processor_type,
                            "amount": "79.00",
                        }
                    ],
                )

                result = await reconciliation.reconcile(db, "2026-10-01")

                rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
                assert result["matched_pairs"] == 1
                assert result["exceptions"] == {}
                assert all(
                    (row.reconciliation_status, row.disposition) == ("Matched", "Closed")
                    for row in rows
                )
                assert (await db.execute(select(Case))).scalars().all() == []
                sale = next(row for row in rows if row.source_lineage == service.LINEAGE["OMS"])
                tolerance_event = (
                    await db.execute(
                        select(AuditEvent).where(AuditEvent.event_type == "CARD_TOLERANCE_MATCHED")
                    )
                ).scalar_one()
                assert tolerance_event.object_id == sale.id
                assert tolerance_event.after_state["sales_transaction_id"] == sale.id
                assert tolerance_event.after_state["sales_source_lineage"] == sale.source_lineage
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("declared", ["193.16", "200"])
def test_individual_tolerances_can_hide_a_larger_day_card_difference(install_controls, declared):
    """Characterize aggregate exposure when each pair is within tolerance."""
    from apps.cases.routes_lifecycle import review_case_amounts, review_cleared_rule
    from apps.cases.schemas import CaseAmountReview, CaseAmountReviewItem, ClearedRuleReview
    from apps.ingest.pos_formats.standard import StandardLog
    from apps.ingest.register_events import ingest_register_events
    from apps.store_days.closures import close_blocker
    from apps.store_days.routes import retotal_store_day
    from apps.totals.client_totals import CLIENT_TOTALS
    from integrations.ontology.audit_controls import TotalRule
    from models import AuditTotal, AuditTotalDefinition, Case, StoreDay
    from models import Exception as AuditException

    install_controls(
        total_rules=[
            TotalRule(
                id="visa-difference",
                name="VISA difference",
                total_name="Configured: VISAO",
                balance_level="Store",
                comparison="ABS_GT",
                threshold=Decimal("5"),
                threshold_currency="USD",
                severity="High",
            )
        ]
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(StoreDay(id="day", store_id="S1", business_date="2026-10-01"))
                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                db.add(
                    ReconciliationPolicy(
                        id="policy",
                        name="test",
                        active=True,
                        amount_tolerance=Decimal("5"),
                        amount_tolerance_currency="USD",
                        settlement_day_tolerance=0,
                    )
                )
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "currency": "USD",
                }
                for index in (1, 2):
                    reference = f"card-{index}"
                    await service.ingest(
                        db,
                        "POS",
                        f"pos-{index}",
                        [
                            {
                                **common,
                                "source_record_id": f"sale-{index}",
                                "payment_reference": reference,
                                "record_type": "Sale",
                                "amount": "100",
                                "tenders": [
                                    {
                                        "tender_type": "Card",
                                        "amount": "100",
                                        "client_tender_code": "VISA",
                                    }
                                ],
                            }
                        ],
                    )
                    await service.ingest(
                        db,
                        "Processor",
                        f"processor-{index}",
                        [
                            {
                                **common,
                                "source_record_id": f"capture-{index}",
                                "payment_reference": reference,
                                "record_type": "Capture",
                                "amount": "96.58",
                                "settlement_reference": "batch",
                            }
                        ],
                    )
                await service.ingest(
                    db,
                    "Bank",
                    "bank",
                    [
                        {
                            **common,
                            "source_record_id": "deposit",
                            "record_type": "Deposit",
                            "amount": "193.16",
                            "settlement_reference": "batch",
                        }
                    ],
                )
                result = await reconciliation.reconcile(db, "2026-10-01")
                assert result["matched_pairs"] == 2
                assert not {"AMOUNT_MISMATCH", "BANK_VARIANCE"} & result["exceptions"].keys()
                rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
                assert len(rows) == 5
                assert all(row.reconciliation_status == "Matched" for row in rows)
                assert Decimal("200") - Decimal("193.16") == Decimal("6.84")
                # This is a synthetic POS declaration, not an automatic settlement mapping.
                event = {
                    "source_record_id": "declared-visa",
                    "store_id": "S1",
                    "business_date": "2026-10-01",
                    "register_id": "001",
                    "transaction_number": "1",
                    "event_time": "2026-10-01T11:00:00Z",
                    "cashier_id": "",
                    "salesperson_id": "",
                    "type": "total",
                    "rtlog_type": "TOTAL",
                    "sub_type": "",
                    "original_transaction_number": None,
                    "original_register_id": None,
                    "reason_code": None,
                    "vendor": None,
                    "value": declared,
                    "lines": [],
                    "discounts": [],
                    "taxes": [],
                    "tenders": [],
                    "details": {"user_references": [{"field": 1, "value": "VISAP"}]},
                }
                log = StandardLog(
                    "rtlog", "S1", "2026-10-01", "2026-10-01T00:00:00Z", "POS", [event]
                )
                assert (await ingest_register_events(db, log))["created"] == 1
                await db.commit()
                await retotal_store_day(
                    "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                )
                totals = (
                    (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.total_name.in_(
                                    ["Configured: VISA", "Configured: VISAP", "Configured: VISAO"]
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {row.total_name: row.calculated_amount for row in totals} == {
                    "Configured: VISA": Decimal("200"),
                    "Configured: VISAP": Decimal(declared),
                    "Configured: VISAO": Decimal("200") - Decimal(declared),
                }
                cases = (
                    (
                        await db.execute(
                            select(Case).where(Case.case_type == "Rule breach: VISA difference")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(cases) == (1 if declared == "193.16" else 0)
                if cases:
                    assert cases[0].total_exception_amount == Decimal("6.84")
                    day = await db.get(StoreDay, "day")
                    assert await close_blocker(db, day) is None
                    event.update(
                        source_record_id="additional-visa-declaration",
                        transaction_number="2",
                        value="6.84",
                    )
                    followup = StandardLog(
                        "rtlog", "S1", "2026-10-01", "2026-10-01T00:00:00Z", "POS", [event]
                    )
                    assert (await ingest_register_events(db, followup))["created"] == 1
                    await db.commit()
                    await retotal_store_day(
                        "S1", "2026-10-01", db, {"user": "finance", "role": "finance"}
                    )
                    latest = (
                        await db.execute(
                            select(AuditTotal).where(
                                AuditTotal.store_day_id == day.id,
                                AuditTotal.audit_version == day.audit_version,
                                AuditTotal.total_name == "Configured: VISAO",
                            )
                        )
                    ).scalar_one()
                    assert latest.calculated_amount == Decimal("0")
                    assert cases[0].status == "Open"
                    assert cases[0].total_exception_amount == Decimal("0")
                    assert cases[0].amount_needs_review is True
                    assert await close_blocker(db, day) is None
                    exception = (
                        await db.execute(
                            select(AuditException).where(AuditException.case_id == cases[0].id)
                        )
                    ).scalar_one()
                    assert exception.exception_amount == Decimal("0")
                    assert exception.status == "Superseded"
                    finance = {"user": "finance@example.test", "role": "finance"}
                    await review_case_amounts(
                        cases[0].id,
                        CaseAmountReview(
                            rationale="Reviewed the current card declaration and cleared variance",
                            exceptions=[
                                CaseAmountReviewItem(
                                    exception_id=exception.id,
                                    amount=Decimal("0"),
                                    exposure=Decimal("0"),
                                )
                            ],
                        ),
                        db,
                        finance,
                    )
                    closed = await review_cleared_rule(
                        cases[0].id,
                        ClearedRuleReview(
                            rationale="Current card total is within the approved rule"
                        ),
                        db,
                        finance,
                    )
                    assert closed.status == "Closed"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("capture", "settled_on", "error", "error_amount"),
    [
        ("70", "2026-10-01", None, None),
        ("69", "2026-10-01", "AMOUNT_MISMATCH", "1"),
        (None, None, "UNMATCHED_SALE", "100"),
        ("70", "2026-10-02", "TIMING_DIFFERENCE", "100"),
    ],
)
def test_split_tender_sale_and_processor_capture(capture, settled_on, error, error_amount):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "sale-ref",
                    "currency": "USD",
                }
                await service.ingest(
                    db,
                    "POS",
                    "pos",
                    [
                        {
                            **common,
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "amount": "100",
                            "tenders": [
                                {"tender_type": "Cash", "amount": "30"},
                                {"tender_type": "Card", "amount": "70"},
                            ],
                        }
                    ],
                )
                if capture is not None:
                    await service.ingest(
                        db,
                        "Processor",
                        "proc",
                        [
                            {
                                **common,
                                "source_record_id": "capture",
                                "record_type": "Capture",
                                "amount": capture,
                                "settled_on": settled_on,
                            }
                        ],
                    )
                result = await reconciliation.reconcile(db, "2026-10-01")
                if error is None:
                    assert result["matched_pairs"] == 1
                    assert "AMOUNT_MISMATCH" not in result["exceptions"]
                else:
                    assert result["matched_pairs"] == 0 and error in result["exceptions"]
                    exception = (
                        await db.execute(
                            select(ExceptionRow).where(ExceptionRow.exception_type == error)
                        )
                    ).scalar_one()
                    assert exception.exception_amount == Decimal(error_amount)
                    if error == "UNMATCHED_SALE":
                        from models import Case

                        case = await db.get(Case, exception.case_id)
                        assert (case.total_exception_amount, case.total_exposure) == (
                            Decimal("100"),
                            Decimal("100"),
                        )
                    if error == "TIMING_DIFFERENCE":
                        assert exception.estimated_exposure == Decimal("0")
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_split_sale_timing_amount_changes_a_simulated_policy_threshold(monkeypatch):
    from types import SimpleNamespace

    from integrations.ontology import nimbus
    from models import Case

    monkeypatch.setattr(
        nimbus,
        "policy_limits",
        lambda: SimpleNamespace(
            limit_currency="USD",
            autonomy_limit=Decimal("1000"),
            timing_autonomy_limit=Decimal("250"),
        ),
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "split",
                    "currency": "USD",
                }
                await service.ingest(
                    db,
                    "POS",
                    "pos",
                    [
                        {
                            **common,
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "amount": "300",
                            "tenders": [
                                {"tender_type": "Cash", "amount": "100"},
                                {"tender_type": "Card", "amount": "200"},
                            ],
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "Processor",
                    "proc",
                    [
                        {
                            **common,
                            "source_record_id": "capture",
                            "record_type": "Capture",
                            "amount": "200",
                            "settled_on": "2026-10-02",
                        }
                    ],
                )
                await reconciliation.reconcile(db, "2026-10-01")
                exception = (
                    await db.execute(
                        select(ExceptionRow).where(
                            ExceptionRow.exception_type == "TIMING_DIFFERENCE"
                        )
                    )
                ).scalar_one()
                case = await db.get(Case, exception.case_id)
                assert case.total_exception_amount == Decimal("300")
                case.evidence_completeness = (
                    100  # Isolate the threshold; evidence has not been verified.
                )
                rec = SimpleNamespace(
                    id="hypothetical", disposition_type="Timing", financial_impact=Decimal("0")
                )
                sink = SimpleNamespace(add=lambda item: None)
                assert nimbus.evaluate_policy(sink, case, rec).outcome == "RequireHuman"
                case.total_exception_amount = Decimal("200")  # Counterfactual card-only amount.
                assert nimbus.evaluate_policy(sink, case, rec).outcome == "Permit"
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(("tender_type", "expected_error"), [("Card", True), ("Other", False)])
def test_visa_client_code_with_missing_capture_depends_on_generic_tender_type(
    tender_type, expected_error
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                from apps.totals.calculation import calculate_store_day, effective_definitions
                from apps.totals.client_totals import CLIENT_TOTALS
                from models import AuditTotalDefinition

                db.add_all(
                    AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS
                )
                result = await service.ingest(
                    db,
                    "POS",
                    "sale",
                    [
                        {
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "event_time": "2026-10-01T10:00:00Z",
                            "store_id": "S1",
                            "amount": "10",
                            "payment_reference": "card-ref",
                            "tenders": [
                                {
                                    "tender_type": tender_type,
                                    "client_tender_code": "VISA",
                                    "amount": "10",
                                }
                            ],
                        }
                    ],
                )
                assert result["canonical_created"] == 1 and result["quarantined"] == 0
                definitions = await effective_definitions(db, "2026-10-01", "S1")
                calculated = await calculate_store_day(db, "S1", "2026-10-01", definitions)
                visa_id = next(
                    definition.id for definition in definitions if definition.name == "VISA"
                )
                assert sum(calculated.configured_totals[visa_id].values()) == Decimal("10")
                outcome = await reconciliation.reconcile(db, "2026-10-01")
                transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
                if expected_error:
                    assert "UNMATCHED_SALE" in outcome["exceptions"]
                    assert transaction.reconciliation_status == "Exception"
                else:
                    assert "UNMATCHED_SALE" not in outcome["exceptions"]
                    assert (transaction.reconciliation_status, transaction.disposition) == (
                        "Matched",
                        "Closed",
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("group", "type_id", "client_code"),
    [
        ("CCARD", "3000", "VISA"),
        ("DCARD", "1300", "MCVISADBT"),
    ],
)
def test_rtlog_card_mapping_is_checked_for_missing_capture(group, type_id, client_code):
    from apps.ingest.pos_formats import rtlog, standard
    from apps.ingest.tests.test_rtlog import build

    def sale(builder):
        builder.head(transaction_number="1")
        builder.item("SHIRT", unit="100000")
        builder.add("TTEND", group=group, amount="100000", type_id=type_id, sign="P")

    log = rtlog.parse_rtlog(build((sale, None)))
    assert not log.problems
    records, _ = standard.ingest_records(log)
    [record] = records
    assert (record["tenders"][0]["tender_type"], record["tenders"][0]["client_tender_code"]) == (
        "Card",
        client_code,
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                result = await service.ingest(db, "POS", "rtlog", records)
                assert result["canonical_created"] == 1 and result["quarantined"] == 0
                outcome = await reconciliation.reconcile(db, log.business_date)
                assert "UNMATCHED_SALE" in outcome["exceptions"]
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_two_card_captures_for_one_sale_are_not_matched_as_a_pair():
    """Characterize the current single-processor-record matching behavior."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "sale-ref",
                    "currency": "USD",
                }
                await service.ingest(
                    db,
                    "POS",
                    "sale",
                    [
                        {
                            **common,
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "amount": "100",
                            "tenders": [
                                {"tender_type": "Card", "amount": "40", "reference": "card-1"},
                                {"tender_type": "Card", "amount": "60", "reference": "card-2"},
                            ],
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "Processor",
                    "captures",
                    [
                        {
                            **common,
                            "source_record_id": "capture-1",
                            "record_type": "Capture",
                            "amount": "40",
                        },
                        {
                            **common,
                            "source_record_id": "capture-2",
                            "record_type": "Capture",
                            "amount": "60",
                        },
                    ],
                )
                result = await reconciliation.reconcile(db, "2026-10-01")
                assert result["matched_pairs"] == 0
                assert "UNMATCHED_SALE" in result["exceptions"]
                assert "ORPHAN_PAYMENT" in result["exceptions"]
                exceptions = (
                    (
                        await db.execute(
                            select(ExceptionRow).where(
                                ExceptionRow.exception_type.in_(
                                    ("UNMATCHED_SALE", "ORPHAN_PAYMENT")
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {row.exception_type: row.exception_amount for row in exceptions} == {
                    "UNMATCHED_SALE": Decimal("100"),
                    "ORPHAN_PAYMENT": Decimal("100"),
                }
                from apps.ingest.contracts import ManualMatchRequest
                from apps.ingest.manual_matches import approve_manual_match, propose_manual_match
                from models import Case

                transactions = (await db.execute(select(CanonicalTransaction))).scalars().all()
                assert len(transactions) == 3
                proposed = await propose_manual_match(
                    ManualMatchRequest(
                        transaction_ids=[row.id for row in transactions],
                        rationale="Two captures match the two card tenders in this test.",
                    ),
                    db,
                    {"user": "preparer", "role": "it"},
                )
                approved = await approve_manual_match(
                    proposed["id"], db, {"user": "reviewer", "role": "finance"}
                )
                assert approved["status"] == "Approved"
                assert all(row.reconciliation_status == "Manually Matched" for row in transactions)
                cases = (await db.execute(select(Case))).scalars().all()
                assert len(cases) == 2 and all(case.status == "Open" for case in cases)
                from datetime import UTC, datetime

                from apps.exports.selection import build
                from apps.system.models import SystemOption
                from apps.system.options import EXPORT_UNIT_KEY
                from models import ExportDestination

                destination = ExportDestination(
                    id="dest", name="ERP", kind="file", format="json", config={}
                )
                db.add_all(
                    [
                        destination,
                        SystemOption(
                            key=EXPORT_UNIT_KEY, value="Transaction", updated_at=datetime.now(UTC)
                        ),
                    ]
                )
                await db.flush()
                _, items, _, _ = await build(db, destination, "audited_transactions")
                assert {row.id for row in transactions} <= {item[0] for item in items}
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("same_user", [False, True])
def test_manual_match_can_be_approved_when_two_captures_are_short(same_user):
    """Characterize manual-match amount validation with simulated reviewer approval."""
    from apps.ingest.contracts import ManualMatchRequest
    from apps.ingest.manual_matches import (
        approve_manual_match,
        list_manual_matches,
        propose_manual_match,
    )

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                common = {"event_time": "2026-10-01T10:00:00Z", "store_id": "S1", "currency": "USD"}
                await service.ingest(
                    db,
                    "POS",
                    "sale",
                    [
                        {
                            **common,
                            "source_record_id": "sale",
                            "record_type": "Sale",
                            "amount": "100",
                            "payment_reference": "sale-ref",
                            "tenders": [
                                {"tender_type": "Card", "amount": "40"},
                                {"tender_type": "Card", "amount": "60"},
                            ],
                        }
                    ],
                )
                await service.ingest(
                    db,
                    "Processor",
                    "captures",
                    [
                        {
                            **common,
                            "source_record_id": "first",
                            "record_type": "Capture",
                            "amount": "40",
                            "payment_reference": "sale-ref",
                        },
                        {
                            **common,
                            "source_record_id": "second",
                            "record_type": "Capture",
                            "amount": "59",
                            "payment_reference": "sale-ref",
                        },
                    ],
                )
                await reconciliation.reconcile(db, "2026-10-01")
                transactions = (await db.execute(select(CanonicalTransaction))).scalars().all()
                proposed = await propose_manual_match(
                    ManualMatchRequest(
                        transaction_ids=[t.id for t in transactions],
                        rationale="Test a one-dollar difference.",
                    ),
                    db,
                    {"user": "preparer", "role": "finance"},
                )
                listed = await list_manual_matches(
                    "Proposed", db, {"user": "reviewer", "role": "finance"}
                )
                [listed_match] = listed
                assert listed_match["id"] == proposed["id"]
                assert set(listed_match["transaction_ids"]) == {t.id for t in transactions}
                assert {transaction["amount"] for transaction in listed_match["transactions"]} == {
                    Decimal("100"),
                    Decimal("40"),
                    Decimal("59"),
                }
                assert listed_match["source_totals"] == {
                    "POS": Decimal("100"),
                    "Processor": Decimal("99"),
                }
                assert listed_match["pos_processor_variance"] == Decimal("1")
                result = await approve_manual_match(
                    proposed["id"],
                    db,
                    {"user": "preparer" if same_user else "reviewer", "role": "finance"},
                )
                assert result["status"] == "Approved"
                assert all(t.reconciliation_status == "Manually Matched" for t in transactions)
                from models import ReconciliationMatch

                match = await db.get(ReconciliationMatch, proposed["id"])
                assert (match.proposed_by == match.reviewed_by) is same_user
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("refund_amount", "expected"),
    [("20", None), ("19", "AMOUNT_MISMATCH"), (None, "MISSING_REFUND")],
)
def test_split_tender_return_reconciles_only_its_card_portion(refund_amount, expected, monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                common = {
                    "event_time": "2026-10-01T10:00:00Z",
                    "store_id": "S1",
                    "payment_reference": "refund-ref",
                    "currency": "USD",
                }
                await service.ingest(
                    db,
                    "POS",
                    "pos",
                    [
                        {
                            **common,
                            "source_record_id": "return",
                            "record_type": "Return",
                            "amount": "30",
                            "tenders": [
                                {"tender_type": "Cash", "amount": "10"},
                                {"tender_type": "Card", "amount": "20"},
                            ],
                        }
                    ],
                )
                if refund_amount is not None:
                    await service.ingest(
                        db,
                        "Processor",
                        "processor",
                        [
                            {
                                **common,
                                "source_record_id": "refund",
                                "record_type": "Refund",
                                "amount": refund_amount,
                            }
                        ],
                    )
                result = await reconciliation.reconcile(db, "2026-10-01")
                if expected is None:
                    assert result["matched_pairs"] == 1
                    assert "MISSING_REFUND" not in result["exceptions"]
                    assert "AMOUNT_MISMATCH" not in result["exceptions"]
                else:
                    assert result["matched_pairs"] == 0 and expected in result["exceptions"]
                    row = (
                        await db.execute(
                            select(ExceptionRow).where(ExceptionRow.exception_type == expected)
                        )
                    ).scalar_one()
                    assert row.exception_amount == (
                        Decimal("1") if refund_amount else Decimal("30")
                    )
                    if expected == "MISSING_REFUND":
                        from apps.cases.workflows import investigate_case
                        from integrations.ontology import nimbus
                        from models import Case

                        case = await db.get(Case, row.case_id)
                        assert (
                            case.total_exception_amount,
                            case.total_exposure,
                            row.estimated_exposure,
                        ) == (Decimal("30"), Decimal("30"), Decimal("30"))
                        await service.ingest(
                            db,
                            "Processor",
                            "unrelated-refund",
                            [
                                {
                                    **common,
                                    "payment_reference": "unrelated",
                                    "source_record_id": "unrelated-refund",
                                    "record_type": "Refund",
                                    "amount": "1",
                                }
                            ],
                        )
                        await service.ingest(
                            db,
                            "Bank",
                            "unrelated-bank",
                            [
                                {
                                    **common,
                                    "payment_reference": "unrelated-bank",
                                    "source_record_id": "unrelated-bank",
                                    "record_type": "Deposit",
                                    "amount": "2",
                                }
                            ],
                        )
                        monkeypatch.setattr(nimbus, "agent_level", lambda code: "propose")
                        recommendation = await investigate_case(
                            case.id, db, {"user": "finance", "role": "finance"}
                        )
                        assert case.evidence_completeness == 33
                        assert case.status == "Open"
                        assert case.investigation_status == "Awaiting Evidence"
                        assert recommendation.disposition_type == "Awaiting Source Data"
        finally:
            await engine.dispose()

    asyncio.run(run())
