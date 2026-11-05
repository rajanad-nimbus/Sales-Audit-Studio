"""Read-only previews apply the approved total rule to current audited totals."""

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.controls.foundation.models import FoundationReference, StoreLocationTrait
from apps.controls.rules import routes
from apps.store_days.models import AuditTotal, StoreDay
from fastapi import HTTPException
from integrations.ontology.audit_controls import TotalRule
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_total_rule_preview_uses_current_totals_and_reports_breach_count(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                days = [
                    StoreDay(
                        id=f"day-{index}",
                        store_id="S1",
                        business_date=f"2026-11-{index + 1:02d}",
                        status="Closed",
                        audit_version=2,
                        totals_stale=False,
                    )
                    for index in range(3)
                ]
                db.add_all(days)
                db.add_all(
                    [
                        AuditTotal(
                            id=f"total-{index}-{part}",
                            store_day_id=day.id,
                            audit_version=2,
                            total_name="Configured: Net Sales",
                            level="Store",
                            calculated_amount=Decimal(amount),
                            currency="USD",
                        )
                        for index, (day, amounts) in enumerate(
                            zip(days, [("6", "5"), ("12",), ("1",)], strict=True)
                        )
                        for part, amount in enumerate(amounts)
                    ]
                )
                # Old audit versions and stale days are never preview inputs.
                db.add(
                    AuditTotal(
                        id="old-version",
                        store_day_id=days[0].id,
                        audit_version=1,
                        total_name="Configured: Net Sales",
                        level="Store",
                        calculated_amount=Decimal("1000"),
                        currency="USD",
                    )
                )
                stale = StoreDay(
                    id="stale-day",
                    store_id="S1",
                    business_date="2026-11-04",
                    status="Closed",
                    audit_version=1,
                    totals_stale=True,
                )
                db.add(stale)
                db.add(
                    AuditTotal(
                        id="stale-total",
                        store_day_id=stale.id,
                        audit_version=1,
                        total_name="Configured: Net Sales",
                        level="Store",
                        calculated_amount=Decimal("1000"),
                        currency="USD",
                    )
                )
                monkeypatch.setattr(
                    routes,
                    "controls",
                    lambda: SimpleNamespace(
                        release_id=9,
                        total_rules=[
                            TotalRule(
                                id="rule-1",
                                name="Net sales check",
                                total_name="Configured: Net Sales",
                                balance_level="Store",
                                comparison="GT",
                                threshold=Decimal("10"),
                                threshold_currency="USD",
                                severity="High",
                            )
                        ],
                    ),
                )

                result = await routes.preview_rule(
                    "rule-1",
                    date_from="2026-11-01",
                    date_to="2026-11-30",
                    store_id=None,
                    db=db,
                    user={"role": "finance", "user": "finance.user"},
                )

                assert result["evaluated"] == 3
                assert result["would_breach"] == 2
                assert result["samples"][0]["observed"] == "1.00"
                assert result["samples"][1]["observed"] == "12.00"
                assert result["samples"][2]["observed"] == "11.00"
                assert result["samples"][2]["would_breach"] is True
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_total_rule_preview_enforces_effective_window_scope_and_range(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="store-s1",
                            category="Store",
                            code="S1",
                            name="Store 1",
                            active=True,
                            attributes={"location_traits": ["Outlet"]},
                        ),
                        StoreLocationTrait(id="s1-outlet", store_id="S1", location_trait="Outlet"),
                        StoreDay(
                            id="day-s1",
                            store_id="S1",
                            business_date="2026-11-10",
                            status="Closed",
                            audit_version=1,
                            totals_stale=False,
                        ),
                        AuditTotal(
                            id="total-s1",
                            store_day_id="day-s1",
                            audit_version=1,
                            total_name="Configured: Net Sales",
                            level="Store",
                            calculated_amount=Decimal("30"),
                            currency="USD",
                        ),
                    ]
                )
                monkeypatch.setattr(
                    routes,
                    "controls",
                    lambda: SimpleNamespace(
                        release_id=12,
                        total_rules=[
                            TotalRule(
                                id="rule-2",
                                name="Outlet check",
                                total_name="Configured: Net Sales",
                                balance_level="Store",
                                comparison="ABS_GT",
                                threshold=Decimal("20"),
                                threshold_currency="USD",
                                severity="High",
                                start_date="2026-11-01",
                                end_date="2026-11-30",
                                location_traits=("Outlet",),
                            )
                        ],
                    ),
                )

                with pytest.raises(HTTPException) as wrong_scope:
                    await routes.preview_rule(
                        "rule-2",
                        date_from="2026-11-01",
                        date_to="2026-11-30",
                        store_id="S1",
                        db=db,
                        user={
                            "role": "finance",
                            "user": "finance.user",
                            "store_scoped": True,
                            "stores": ["S2"],
                        },
                    )
                assert wrong_scope.value.status_code == 403

                result = await routes.preview_rule(
                    "rule-2",
                    date_from="2026-11-01",
                    date_to="2026-11-30",
                    store_id="S1",
                    db=db,
                    user={"role": "finance", "user": "finance.user"},
                )
                assert result["evaluated"] == 1
                assert result["would_breach"] == 1
                with pytest.raises(HTTPException) as too_wide:
                    await routes.preview_rule(
                        "rule-2",
                        date_from="2025-10-01",
                        date_to="2026-11-30",
                        store_id="S1",
                        db=db,
                        user={"role": "finance", "user": "finance.user"},
                    )
                assert too_wide.value.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())
