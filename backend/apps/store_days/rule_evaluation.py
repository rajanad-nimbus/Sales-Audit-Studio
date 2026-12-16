"""Configured audit-rule evaluation for a calculated store-day totals version."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from fastapi import HTTPException
from integrations.ontology.audit_controls import AuditRulesUnavailable, TotalRule
from integrations.ontology.nimbus import audit, sla_due
from integrations.ontology.ontology_integration import integration
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cases.identifiers import generate_case_number
from apps.cases.models import Case, Recommendation, Workflow
from apps.cases.models import Exception as DBException
from apps.store_days.freshness import lock_store_day_identity
from apps.store_days.models import AuditTotal, StoreDay
from apps.totals.calculation import TotalKey, effective_level, store_location_traits
from apps.totals.models import AuditTotalDefinition


def current_controls():
    """Audit rules from the approved ontology release; with none, a re-total is refused (fail closed)."""
    try:
        return integration.audit_controls()
    except AuditRulesUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Sales Audit configuration is unavailable: {exc}",
        ) from exc


@dataclass(slots=True)
class RuleEvaluation:
    """Rules selected and validated before a totals version is persisted."""

    rules: list[TotalRule]
    observations: dict[str, list[tuple[str | None, Decimal]]]
    errors: dict[str, HTTPException]
    rule_results: list[dict] = field(default_factory=list)
    skipped_rules: list[dict] = field(default_factory=list)


def add_configured_totals(
    calculated: dict[TotalKey, Decimal],
    definitions: Sequence[AuditTotalDefinition],
    configured_totals: Mapping[str, Mapping[str | None, Decimal]],
) -> dict[TotalKey, AuditTotalDefinition]:
    """Merge configured totals into a version and map each value to its definition."""
    definition_by_key: dict[TotalKey, AuditTotalDefinition] = {}
    for definition in definitions:
        for dimension, amount in configured_totals.get(definition.id, {}).items():
            key = (f"Configured: {definition.name}", effective_level(definition), dimension)
            calculated[key] = amount
            definition_by_key[key] = definition
    return definition_by_key


async def prepare_rule_evaluation(
    db: AsyncSession,
    calculated: Mapping[TotalKey, Decimal],
    definitions: Sequence[AuditTotalDefinition],
    currency: str,
    business_date: str,
    store_id: str,
    stop_after_rule_key: tuple[int, str, str] | None = None,
) -> RuleEvaluation:
    """Select relevant rules once, validate targets, and capture balancing observations."""
    controls = (
        current_controls()
    )  # refuse even a day with no totals when the ontology is unavailable
    totals_by_name: dict[str, dict[tuple[str, str | None], Decimal]] = {}
    for (name, level, dimension), amount in calculated.items():
        level_totals = totals_by_name.setdefault(name, {})
        key = (level, dimension)
        level_totals[key] = level_totals.get(key, Decimal("0")) + amount

    definitions_by_total = {f"Configured: {item.name}": item for item in definitions}
    for total_name, definition in definitions_by_total.items():
        # Every configured total is known, so a rule aimed at the wrong level is reported even on a day with no data.
        levels = totals_by_name.setdefault(total_name, {})
        if effective_level(definition) == "Store":
            levels.setdefault(("Store", None), Decimal("0"))
    applicable_totals = set(totals_by_name)
    if not applicable_totals:
        return RuleEvaluation(rules=[], observations={}, errors={})

    eligible_rules = [
        rule
        for rule in controls.total_rules
        if rule.total_name in applicable_totals
        and (rule.start_date is None or rule.start_date <= business_date)
        and (rule.end_date is None or rule.end_date >= business_date)
    ]
    if any(rule.location_traits for rule in eligible_rules):
        store_traits = await store_location_traits(db, store_id)
        eligible_rules = [
            rule
            for rule in eligible_rules
            if not rule.location_traits or set(rule.location_traits).intersection(store_traits)
        ]
    skipped_rules = []
    rules = []
    for rule in eligible_rules:
        rule_key = (rule.execution_order, rule.name, rule.id)
        if stop_after_rule_key is not None and rule_key >= stop_after_rule_key:
            skipped_rules.append(
                {
                    "rule_id": rule.id,
                    "name": rule.name,
                    "total_name": rule.total_name,
                    "execution_order": rule.execution_order,
                    "stop_processing": rule.stop_processing,
                    "comparison": rule.comparison,
                    "threshold": str(rule.threshold),
                    "threshold_currency": rule.threshold_currency,
                    "revision": rule.revision,
                    "status": "Skipped",
                    "reason": "A prior transaction rule stopped processing before this rule.",
                    "stopped_by_rule_id": stop_after_rule_key[2],
                }
            )
            continue
        rules.append(rule)

    observations: dict[str, list[tuple[str | None, Decimal]]] = {}
    errors: dict[str, HTTPException] = {}
    for rule in rules:
        if not rule_applies_to_currency(rule, currency):
            continue
        available_levels = totals_by_name.get(rule.total_name)
        if available_levels is None:
            continue
        balance_level = rule.balance_level or "Store"
        definition = definitions_by_total.get(rule.total_name)
        valid_levels = (
            {effective_level(definition)}
            if definition is not None
            else {"Store", "Register"}
            if rule.total_name == "POS Net"
            else {"Store"}
        )
        if balance_level not in valid_levels:
            errors[rule.id] = HTTPException(
                status_code=422,
                detail=f"Rule {rule.name} targets {balance_level}, but {rule.total_name} is not available at that level",
            )
            continue
        level_observations = [
            (dimension, amount)
            for (level, dimension), amount in available_levels.items()
            if level == balance_level
        ]
        if rule.threshold_currency is None:
            if definition is None or definition.aggregation != "Count":
                errors[rule.id] = HTTPException(
                    status_code=422,
                    detail=f"Currency-free rule {rule.name} requires a Count total",
                )
                continue
        observations[rule.id] = level_observations
    return RuleEvaluation(
        rules=rules,
        observations=observations,
        errors=errors,
        skipped_rules=skipped_rules,
    )


def raise_first_rule_error(evaluation: RuleEvaluation) -> None:
    """Refuse a re-total before it changes anything when an active rule cannot be evaluated."""
    for rule in evaluation.rules:
        if error := evaluation.errors.get(rule.id):
            raise error


async def evaluate_configured_rules(
    db: AsyncSession,
    evaluation: RuleEvaluation,
    store_id: str,
    business_date: str,
    currency: str,
    *,
    store_day_id: str | None = None,
    audit_version: int | None = None,
) -> None:
    """Create cases for prevalidated rules whose store totals exceed their thresholds."""
    for index, rule in enumerate(evaluation.rules):
        if error := evaluation.errors.get(rule.id):
            raise error
        if rule.id not in evaluation.observations:
            evaluation.rule_results.append(
                {
                    "rule_id": rule.id,
                    "name": rule.name,
                    "total_name": rule.total_name,
                    "execution_order": rule.execution_order,
                    "stop_processing": rule.stop_processing,
                    "comparison": rule.comparison,
                    "threshold": str(rule.threshold),
                    "threshold_currency": rule.threshold_currency,
                    "revision": rule.revision,
                    "status": "NotEvaluated",
                    "reason": "Rule currency or balance scope did not match this evaluation.",
                    "dimensions": [],
                }
            )
            continue
        observed = evaluation.observations[rule.id]
        dimensions = [
            {
                "dimension": dimension,
                "observed": str(amount),
                "breached": rule_breaches(amount, rule.threshold, rule.comparison),
            }
            for dimension, amount in observed
        ]
        breaches = [
            (dimension, amount)
            for (dimension, amount), result in zip(observed, dimensions, strict=True)
            if result["breached"]
        ]
        evaluation.rule_results.append(
            {
                "rule_id": rule.id,
                "name": rule.name,
                "total_name": rule.total_name,
                "execution_order": rule.execution_order,
                "stop_processing": rule.stop_processing,
                "comparison": rule.comparison,
                "threshold": str(rule.threshold),
                "threshold_currency": rule.threshold_currency,
                "revision": rule.revision,
                "status": "Breach" if breaches else "WithinThreshold",
                "dimensions": dimensions,
            }
        )
        await create_rule_breach(db, rule, breaches, store_id, business_date, currency)
        if breaches and rule.stop_processing:
            for later_rule in evaluation.rules[index + 1 :]:
                evaluation.skipped_rules.append(
                    {
                        "rule_id": later_rule.id,
                        "name": later_rule.name,
                        "total_name": later_rule.total_name,
                        "execution_order": later_rule.execution_order,
                        "stop_processing": later_rule.stop_processing,
                        "comparison": later_rule.comparison,
                        "threshold": str(later_rule.threshold),
                        "threshold_currency": later_rule.threshold_currency,
                        "revision": later_rule.revision,
                        "status": "Skipped",
                        "reason": "An earlier total rule breached and stopped processing.",
                        "stopped_by_rule_id": rule.id,
                    }
                )
            break
    if store_day_id is not None and audit_version is not None:
        rule_outcomes = sorted(
            [*evaluation.rule_results, *evaluation.skipped_rules],
            key=lambda item: (item["execution_order"], item["name"], item["rule_id"]),
        )
        audit(
            db,
            "STORE_DAY_RULE_EVALUATION",
            None,
            "StoreDay",
            store_day_id,
            f"Configured total rules evaluated for audit version {audit_version}",
            actor="store-day-rules",
            after={
                "store_id": store_id,
                "business_date": business_date,
                "audit_version": audit_version,
                "currency": currency,
                "rule_results": rule_outcomes,
            },
        )


def rule_breaches(observed: Decimal, threshold: Decimal, comparison: str) -> bool:
    """Evaluate the configured signed or absolute comparison deterministically."""
    if comparison == "ABS_GT":
        return abs(observed) > threshold
    if comparison == "GT":
        return observed > threshold
    if comparison == "GTE":
        return observed >= threshold
    if comparison == "LT":
        return observed < threshold
    if comparison == "LTE":
        return observed <= threshold
    if comparison == "EQ":
        return observed == threshold
    if comparison == "NE":
        return observed != threshold
    raise ValueError(f"Unsupported audit-rule comparison: {comparison}")


async def first_failing_total_stop_rule_key(
    db: AsyncSession,
    store_id: str,
    business_date: str,
    *,
    before_rule_key: tuple[int, str, str] | None = None,
) -> tuple[int, str, str] | None:
    """Find the first breached total stop rule in the current Store Day version."""
    controls = current_controls()
    day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == store_id,
                StoreDay.business_date == business_date,
            )
        )
    ).scalar_one_or_none()
    if day is None or day.audit_version < 1 or day.totals_stale:
        return None

    rows = (
        (
            await db.execute(
                select(AuditTotal).where(
                    AuditTotal.store_day_id == day.id,
                    AuditTotal.audit_version == day.audit_version,
                    AuditTotal.rollup_key.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    totals: dict[str, dict[tuple[str, str | None], Decimal]] = {}
    for row in rows:
        levels = totals.setdefault(row.total_name, {})
        key = (row.level, row.dimension_key)
        levels[key] = levels.get(key, Decimal("0")) + row.calculated_amount
    if not totals:
        return None

    rules = [
        rule
        for rule in controls.total_rules
        if rule.stop_processing
        and rule.total_name in totals
        and (rule.start_date is None or rule.start_date <= business_date)
        and (rule.end_date is None or rule.end_date >= business_date)
        and (
            before_rule_key is None or (rule.execution_order, rule.name, rule.id) < before_rule_key
        )
    ]
    if any(rule.location_traits for rule in rules):
        store_traits = await store_location_traits(db, store_id)
        rules = [
            rule
            for rule in rules
            if not rule.location_traits or set(rule.location_traits).intersection(store_traits)
        ]

    day_currency = next((row.currency for row in rows if row.currency), "USD")
    for rule in rules:
        if not rule_applies_to_currency(rule, day_currency):
            continue
        balance_level = rule.balance_level or "Store"
        breaches = any(
            level == balance_level and rule_breaches(amount, rule.threshold, rule.comparison)
            for (level, _dimension), amount in totals[rule.total_name].items()
        )
        if breaches:
            return (rule.execution_order, rule.name, rule.id)
    return None


def rule_applies_to_currency(rule: TotalRule, currency: str) -> bool:
    """Currency-scoped rules apply only when their currency matches the store day."""
    return rule.threshold_currency is None or rule.threshold_currency == currency


async def create_rule_breach(
    db: AsyncSession,
    rule: TotalRule,
    breaches: list[tuple[str | None, Decimal]],
    store_id: str,
    business_date: str,
    currency: str,
) -> None:
    """Create a configured-rule case or refresh its current breach amounts."""
    # Finding or creating a case is check-then-insert, so hold the Store Day's lock first.
    await lock_store_day_identity(db, store_id, business_date)
    case_type = f"Rule breach: {rule.name}"[:50]
    amount = sum((abs(observed) for _, observed in breaches), Decimal("0"))
    exposure = amount if rule.threshold_currency is not None else Decimal("0")
    priority = (
        "Critical"
        if rule.severity == "Critical"
        else "High"
        if rule.severity == "High"
        else "Normal"
    )
    case = (
        (
            await db.execute(
                select(Case)
                .join(DBException, DBException.case_id == Case.id)
                .where(
                    Case.store_id == store_id,
                    Case.business_date == business_date,
                    DBException.detection_rule_id == rule.id,
                    Case.status.not_in(("Closed",)),
                )
                .order_by(Case.created_at, Case.id)
                .limit(1)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .first()
    )

    if case is None:
        if not breaches:
            return
        case_id = str(uuid.uuid4())
        db.add(
            Case(
                id=case_id,
                case_number=generate_case_number(business_date),
                status="Open",
                case_type=case_type,
                business_date=business_date,
                store_id=store_id,
                currency=currency if rule.threshold_currency is not None else None,
                total_exception_amount=amount,
                total_exposure=exposure,
                investigation_status="Pending",
                evidence_completeness=0,
                assigned_to=rule.owner,
                priority=priority,
                sla_due_at=sla_due(priority),
            )
        )
        await db.flush()
        for dimension, observed in breaches:
            exception_amount = abs(observed)
            db.add(
                DBException(
                    id=str(uuid.uuid4()),
                    case_id=case_id,
                    exception_type="CONFIGURED_RULE_VARIANCE",
                    error_code=rule.error_code,
                    exception_family="Configured Control",
                    source_system="Configured Rule",
                    detection_origin="Configured Rule",
                    detection_rule_id=rule.id,
                    detection_rule_name=rule.name,
                    balance_level=rule.balance_level or "Store",
                    balance_dimension=dimension,
                    exception_amount=exception_amount,
                    estimated_exposure=exception_amount
                    if rule.threshold_currency
                    else Decimal("0"),
                    severity=rule.severity,
                    confidence="High",
                    close_impact="Yes" if rule.threshold_currency else "No",
                )
            )
        await db.flush()
        audit(
            db,
            "CONFIGURED_RULE_BREACH",
            case_id,
            "OntologyAuditControl",
            rule.id,
            f"{rule.name} breached at {len(breaches)} {rule.balance_level or 'Store'} balance(s); "
            f"{rule.comparison} threshold {rule.threshold}",
            actor="total-engine",
            after={"amount": str(amount), "exposure": str(exposure)},
        )
        return

    exceptions = (
        (
            await db.execute(
                select(DBException)
                .where(DBException.case_id == case.id, DBException.detection_rule_id == rule.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    before = {
        "amount": str(case.total_exception_amount),
        "exposure": str(case.total_exposure),
        "exceptions": [
            {
                "dimension": item.balance_dimension,
                "amount": str(item.exception_amount),
                "exposure": str(item.estimated_exposure),
                "close_impact": item.close_impact,
            }
            for item in exceptions
        ],
    }
    by_dimension = {item.balance_dimension: item for item in exceptions}
    original_dimensions = {
        dimension: (
            item.exception_amount,
            item.estimated_exposure,
            item.close_impact,
            item.status,
        )
        for dimension, item in by_dimension.items()
    }
    current_dimensions = set()
    for dimension, observed in breaches:
        current_dimensions.add(dimension)
        exception_amount = abs(observed)
        exception = by_dimension.get(dimension)
        if exception is None:
            exception = DBException(
                id=str(uuid.uuid4()),
                case_id=case.id,
                exception_type="CONFIGURED_RULE_VARIANCE",
                error_code=rule.error_code,
                exception_family="Configured Control",
                source_system="Configured Rule",
                detection_origin="Configured Rule",
                detection_rule_id=rule.id,
                detection_rule_name=rule.name,
                balance_level=rule.balance_level or "Store",
                balance_dimension=dimension,
                exception_amount=exception_amount,
                estimated_exposure=exception_amount if rule.threshold_currency else Decimal("0"),
                severity=rule.severity,
                confidence="High",
                close_impact="Yes" if rule.threshold_currency else "No",
            )
            db.add(exception)
            by_dimension[dimension] = exception
            continue
        exception.detection_rule_name = rule.name
        exception.balance_level = rule.balance_level or "Store"
        exception.exception_amount = exception_amount
        exception.estimated_exposure = exception_amount if rule.threshold_currency else Decimal("0")
        exception.severity = rule.severity
        exception.confidence = "High"
        exception.close_impact = "Yes" if rule.threshold_currency else "No"
        exception.status = "Open"

    for dimension, exception in by_dimension.items():
        if dimension not in current_dimensions:
            exception.exception_amount = Decimal("0")
            exception.estimated_exposure = Decimal("0")
            exception.close_impact = "No"
            exception.status = "Superseded"

    changed = (
        case.total_exception_amount != amount
        or case.total_exposure != exposure
        or any(
            original_dimensions.get(dimension)
            != (
                abs(observed),
                abs(observed) if rule.threshold_currency else Decimal("0"),
                "Yes" if rule.threshold_currency else "No",
                "Open",
            )
            for dimension, observed in breaches
        )
        or any(dimension not in current_dimensions for dimension in original_dimensions)
    )
    if not changed:
        return

    case.total_exception_amount = amount
    case.total_exposure = exposure
    case.currency = currency if rule.threshold_currency is not None else None
    case.priority = priority
    case.investigation_status = "Pending"
    case.evidence_completeness = 0
    case.amount_needs_review = True
    recommendations = (
        (
            await db.execute(
                select(Recommendation).where(
                    Recommendation.case_id == case.id,
                    Recommendation.status.in_(("Proposed", "Approved")),
                )
            )
        )
        .scalars()
        .all()
    )
    for recommendation in recommendations:
        recommendation.status = "Needs Review"
    pending_workflows = (
        (
            await db.execute(
                select(Workflow)
                .where(Workflow.case_id == case.id, Workflow.state == "Pending")
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for workflow in pending_workflows:
        workflow.state = "Cancelled"
        workflow.current_step = "Cancelled: store-day totals changed; review the new amounts"
    if pending_workflows and case.status == "Resolving":
        case.status = "Open"
    await db.flush()
    after = {
        "amount": str(case.total_exception_amount),
        "exposure": str(case.total_exposure),
        "cancelled_workflow_ids": [workflow.id for workflow in pending_workflows],
        "exceptions": [
            {
                "dimension": item.balance_dimension,
                "amount": str(item.exception_amount),
                "exposure": str(item.estimated_exposure),
                "close_impact": item.close_impact,
            }
            for item in by_dimension.values()
        ],
    }
    audit(
        db,
        "CONFIGURED_RULE_BREACH_UPDATED",
        case.id,
        "Case",
        case.id,
        f"{rule.name} breach amounts changed after re-total; finance review is required",
        actor="total-engine",
        before=before,
        after=after,
    )
