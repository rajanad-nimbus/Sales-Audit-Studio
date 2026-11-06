"""Oracle ReSA total-rule ordering and stop-processing scenarios."""

import asyncio
from dataclasses import replace
from decimal import Decimal

import pytest
from apps.store_days import rule_evaluation
from apps.store_days.rule_evaluation import RuleEvaluation
from integrations.ontology.audit_controls import AuditControls, TotalRule, parse_controls
from integrations.ontology.ontology_integration import integration
from models import AuditEvent, AuditTotal, Base, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def total_rule(rule_id: str, *, stop_processing: bool = False) -> TotalRule:
    return TotalRule(
        id=rule_id,
        name=rule_id,
        total_name=rule_id,
        balance_level="Store",
        comparison="GT",
        threshold=Decimal("10"),
        threshold_currency="USD",
        severity="Medium",
        stop_processing=stop_processing,
    )


@pytest.mark.parametrize(
    ("first_amount", "expected_calls"),
    [
        (Decimal("11"), ["first"]),
        (Decimal("10"), ["first", "second"]),
    ],
    ids=["breach-stops-later-thresholds", "no-breach-continues-to-next-threshold"],
)
def test_total_stop_processing_only_applies_after_a_breach(
    monkeypatch, first_amount, expected_calls
):
    calls = []

    async def capture(_db, rule, breaches, _store, _date, _currency):
        calls.append((rule.id, breaches))

    monkeypatch.setattr(rule_evaluation, "create_rule_breach", capture)
    evaluation = RuleEvaluation(
        rules=[total_rule("first", stop_processing=True), total_rule("second")],
        observations={"first": [(None, first_amount)], "second": [(None, Decimal("12"))]},
        errors={},
    )

    asyncio.run(
        rule_evaluation.evaluate_configured_rules(
            db=object(),
            evaluation=evaluation,
            store_id="S1",
            business_date="2026-10-01",
            currency="USD",
        )
    )

    assert [rule_id for rule_id, _breaches in calls] == expected_calls
    combined_results = sorted(
        [*evaluation.rule_results, *evaluation.skipped_rules],
        key=lambda item: item["execution_order"],
    )
    assert [item["status"] for item in combined_results] == (
        ["Breach", "Skipped"]
        if first_amount > Decimal("10")
        else ["WithinThreshold", "Breach"]
    )
    if first_amount > Decimal("10"):
        assert evaluation.skipped_rules[0]["stopped_by_rule_id"] == "first"


def test_total_rule_outcomes_are_recorded_against_the_evaluated_store_day_version(monkeypatch):
    async def capture(_db, _rule, _breaches, _store, _date, _currency):
        return None

    monkeypatch.setattr(rule_evaluation, "create_rule_breach", capture)

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                day = StoreDay(
                    id="outcome-day",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Open",
                    audit_version=7,
                    totals_stale=False,
                )
                db.add(day)
                await db.flush()
                evaluation = RuleEvaluation(
                    rules=[
                        total_rule("first", stop_processing=True),
                        total_rule("second"),
                    ],
                    observations={
                        "first": [(None, Decimal("11"))],
                        "second": [(None, Decimal("12"))],
                    },
                    errors={},
                )
                await rule_evaluation.evaluate_configured_rules(
                    db,
                    evaluation,
                    "S1",
                    "2026-10-01",
                    "USD",
                    store_day_id=day.id,
                    audit_version=day.audit_version,
                )
                event = (
                    await db.execute(
                        select(AuditEvent).where(
                            AuditEvent.event_type == "STORE_DAY_RULE_EVALUATION",
                            AuditEvent.object_id == day.id,
                        )
                    )
                ).scalar_one()
                return event.after_state
        finally:
            await engine.dispose()

    result = asyncio.run(scenario())
    assert result["audit_version"] == 7
    assert [item["status"] for item in result["rule_results"]] == ["Breach", "Skipped"]
    assert result["rule_results"][1]["stopped_by_rule_id"] == "first"


def test_transaction_stop_boundary_suppresses_only_later_total_rules(monkeypatch):
    earlier = replace(total_rule("earlier-total"), execution_order=5)
    later = replace(total_rule("later-total"), execution_order=20)
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", total_rules=(earlier, later)),
    )

    evaluation = asyncio.run(
        rule_evaluation.prepare_rule_evaluation(
            db=object(),
            calculated={
                ("earlier-total", "Store", None): Decimal("12"),
                ("later-total", "Store", None): Decimal("12"),
            },
            definitions=[],
            currency="USD",
            business_date="2026-10-01",
            store_id="S1",
            stop_after_rule_key=(10, "Required data missing", "stop-rule"),
        )
    )

    assert [rule.id for rule in evaluation.rules] == ["earlier-total"]
    assert [rule["rule_id"] for rule in evaluation.skipped_rules] == ["later-total"]
    assert evaluation.skipped_rules[0]["stopped_by_rule_id"] == "stop-rule"


def test_rules_within_the_same_execute_order_run_alphabetically(monkeypatch):
    controls = parse_controls(
        "test",
        [
            {
                "ruleType": "audit_control",
                "ruleCode": "autonomy",
                "name": "Autonomy limit",
                "config": {"family": "policy_limit", "limit": "autonomy_limit", "amount": "100"},
            },
            {
                "ruleType": "audit_control",
                "ruleCode": "timing",
                "name": "Timing limit",
                "config": {
                    "family": "policy_limit",
                    "limit": "timing_autonomy_limit",
                    "amount": "100",
                },
            },
            {
                "ruleType": "audit_control",
                "ruleCode": "rule-zulu",
                "name": "Zulu stop",
                "config": {
                    "family": "store_day_total",
                    "total_name": "CASH",
                    "comparison": "GT",
                    "threshold": "10",
                    "threshold_currency": "USD",
                    "execution_order": 10,
                    "stop_processing": True,
                },
            },
            {
                "ruleType": "audit_control",
                "ruleCode": "rule-alpha",
                "name": "Alpha first",
                "config": {
                    "family": "store_day_total",
                    "total_name": "CASH",
                    "comparison": "GT",
                    "threshold": "10",
                    "threshold_currency": "USD",
                    "execution_order": 10,
                },
            },
        ],
    )
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: controls,
    )
    calls = []

    async def capture(_db, rule, _breaches, _store, _date, _currency):
        calls.append(rule.name)

    monkeypatch.setattr(rule_evaluation, "create_rule_breach", capture)

    async def scenario():
        evaluation = await rule_evaluation.prepare_rule_evaluation(
            db=object(),
            calculated={("CASH", "Store", None): Decimal("12")},
            definitions=[],
            currency="USD",
            business_date="2026-10-01",
            store_id="S1",
        )
        await rule_evaluation.evaluate_configured_rules(
            db=object(),
            evaluation=evaluation,
            store_id="S1",
            business_date="2026-10-01",
            currency="USD",
        )
        return [rule.name for rule in evaluation.rules]

    ordered_names = asyncio.run(scenario())

    assert ordered_names == ["Alpha first", "Zulu stop"]
    assert calls == ["Alpha first", "Zulu stop"]


def test_first_failing_total_stop_uses_current_nonstale_audit_version(monkeypatch):
    stop = replace(total_rule("sales-total-stop", stop_processing=True), total_name="POS Net")
    monkeypatch.setattr(
        integration,
        "audit_controls",
        lambda: AuditControls(release_id="test", total_rules=(stop,)),
    )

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
                        totals_stale=False,
                    )
                )
                db.add_all(
                    [
                        AuditTotal(
                            id="current-total",
                            store_day_id="day",
                            audit_version=2,
                            total_name="POS Net",
                            level="Store",
                            calculated_amount=Decimal("12"),
                            currency="USD",
                        ),
                        AuditTotal(
                            id="stale-total",
                            store_day_id="day",
                            audit_version=1,
                            total_name="POS Net",
                            level="Store",
                            calculated_amount=Decimal("100"),
                            currency="USD",
                        ),
                    ]
                )
                await db.flush()

                key = await rule_evaluation.first_failing_total_stop_rule_key(
                    db, "S1", "2026-10-01"
                )
                assert key == (100, "sales-total-stop", "sales-total-stop")

                day = await db.get(StoreDay, "day")
                day.totals_stale = True
                await db.flush()
                stale_key = await rule_evaluation.first_failing_total_stop_rule_key(
                    db, "S1", "2026-10-01"
                )
                assert stale_key is None
        finally:
            await engine.dispose()

    asyncio.run(scenario())
