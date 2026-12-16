"""Audit rules over calculated totals, read from Ontology Studio (read-only)."""

from datetime import date
from typing import Annotated

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import StoreLocationTrait
from apps.controls.rules.ontology_view import controls, filter_rules, read_only, total_rule_view
from apps.ingest.manifests import validate_business_date
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.models import AuditTotal, StoreDay
from apps.store_days.rule_evaluation import rule_breaches

router = APIRouter(prefix="/api/audit-rules", tags=["Audit rules"])
READERS = ("finance", "it", "analyst", "admin")


@router.get("")
async def list_rules(
    q: Annotated[str | None, Query(max_length=100)] = None,
    total_name: Annotated[str | None, Query(max_length=150)] = None,
    location_trait: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[str | None, Query(max_length=24)] = None,
    _: dict = Depends(require_role(*READERS)),
):
    current = controls()
    return filter_rules(
        [
            total_rule_view(rule, current.release_id, current.release_version)
            for rule in current.total_rules
        ],
        q=q,
        total_name=total_name,
        location_trait=location_trait,
        status=status,
    )


@router.get("/{rule_id}/preview")
async def preview_rule(
    rule_id: str,
    date_from: str = Query(min_length=10, max_length=10),
    date_to: str = Query(min_length=10, max_length=10),
    store_id: str | None = Query(default=None, min_length=1, max_length=50),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Compare one approved rule with bounded, current Store Day total snapshots."""
    try:
        validate_business_date(date_from)
        validate_business_date(date_to)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
    if start > end:
        raise HTTPException(status_code=422, detail="date_from must not be after date_to")
    if (end - start).days >= 366:
        raise HTTPException(status_code=422, detail="Rule preview range may not exceed 366 days")

    rule = next(
        (candidate for candidate in controls().total_rules if candidate.id == rule_id),
        None,
    )
    if rule is None:
        raise HTTPException(status_code=404, detail="Approved total rule not found")
    if not rule.enabled or rule.status != "Active":
        raise HTTPException(status_code=409, detail="Only active approved rules can be previewed")

    allowed = scope.allowed_stores(user)
    if store_id is not None:
        scope.require_store(user, store_id)

    statement = (
        select(
            StoreDay.store_id.label("store_id"),
            StoreDay.business_date.label("business_date"),
            AuditTotal.currency.label("currency"),
            AuditTotal.dimension_key.label("dimension"),
            func.sum(AuditTotal.calculated_amount).label("observed"),
        )
        .join(
            AuditTotal,
            (AuditTotal.store_day_id == StoreDay.id)
            & (AuditTotal.audit_version == StoreDay.audit_version),
        )
        .where(
            StoreDay.totals_stale.is_(False),
            StoreDay.audit_version > 0,
            StoreDay.business_date >= date_from,
            StoreDay.business_date <= date_to,
            AuditTotal.total_name == rule.total_name,
            AuditTotal.level == (rule.balance_level or "Store"),
        )
    )
    effective_from = max(filter(None, (date_from, rule.start_date)))
    effective_to = min(filter(None, (date_to, rule.end_date))) if rule.end_date else date_to
    statement = statement.where(
        StoreDay.business_date >= effective_from,
        StoreDay.business_date <= effective_to,
    )
    if rule.threshold_currency:
        statement = statement.where(AuditTotal.currency == rule.threshold_currency)
    if store_id is not None:
        statement = statement.where(StoreDay.store_id == store_id)
    if allowed is not None:
        statement = statement.where(StoreDay.store_id.in_(allowed))
    if rule.location_traits:
        statement = statement.where(
            exists(
                select(StoreLocationTrait.id).where(
                    StoreLocationTrait.store_id == StoreDay.store_id,
                    StoreLocationTrait.location_trait.in_(rule.location_traits),
                )
            )
        )

    grouped = statement.group_by(
        StoreDay.store_id,
        StoreDay.business_date,
        AuditTotal.currency,
        AuditTotal.dimension_key,
    ).subquery()
    evaluated = await db.scalar(select(func.count()).select_from(grouped)) or 0
    rows = (
        await db.execute(
            select(
                grouped.c.store_id,
                grouped.c.business_date,
                grouped.c.currency,
                grouped.c.dimension,
                grouped.c.observed,
            )
            .order_by(
                grouped.c.business_date.desc(),
                grouped.c.store_id,
                grouped.c.currency,
                grouped.c.dimension,
            )
            .limit(50)
        )
    ).all()
    samples = [
        {
            "store_id": store,
            "business_date": business_date,
            "currency": currency,
            "dimension": dimension,
            "observed": str(observed),
            "would_breach": rule_breaches(observed, rule.threshold, rule.comparison),
        }
        for store, business_date, currency, dimension, observed in rows
    ]
    return {
        "rule_id": rule.id,
        "rule_name": rule.name,
        "total_name": rule.total_name,
        "comparison": rule.comparison,
        "threshold": str(rule.threshold),
        "threshold_currency": rule.threshold_currency,
        "date_from": date_from,
        "date_to": date_to,
        "effective_start_date": rule.start_date,
        "effective_end_date": rule.end_date,
        "location_traits": list(rule.location_traits),
        "execution_order": rule.execution_order,
        "stop_processing": rule.stop_processing,
        "balance_level": rule.balance_level,
        "evaluated": evaluated,
        "would_breach": sum(sample["would_breach"] for sample in samples)
        if evaluated <= 50
        else await _count_rule_breaches(db, grouped, rule),
        "sample_limit": 50,
        "samples": samples,
    }


async def _count_rule_breaches(db, grouped, rule) -> int:
    predicate = (
        func.abs(grouped.c.observed) > rule.threshold
        if rule.comparison == "ABS_GT"
        else _comparison_predicate(grouped.c.observed, rule.threshold, rule.comparison)
    )
    return await db.scalar(select(func.count()).select_from(grouped).where(predicate)) or 0


def _comparison_predicate(observed, threshold, comparison):
    return {
        "GT": observed > threshold,
        "GTE": observed >= threshold,
        "LT": observed < threshold,
        "LTE": observed <= threshold,
        "EQ": observed == threshold,
        "NE": observed != threshold,
    }[comparison]


@router.post("")
async def create_rule(_: dict = Depends(require_role("finance", "it", "admin"))):
    raise read_only()


@router.put("/{rule_id}")
async def update_rule(rule_id: str, _: dict = Depends(require_role("finance", "it", "admin"))):
    raise read_only()


@router.post("/{rule_id}/{action}")
async def change_rule_state(
    rule_id: str, action: str, _: dict = Depends(require_role("finance", "it", "admin"))
):
    """Submit, approve, reject and disable all happen in Ontology Studio."""
    raise read_only()
