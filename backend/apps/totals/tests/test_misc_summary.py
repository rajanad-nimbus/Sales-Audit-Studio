"""Miscellaneous total drill-down preserves the cashier/register summary dimension."""

import asyncio

import pytest
from fastapi import HTTPException
from models import AuditTotal, AuditTotalDefinition, Base, StoreDay
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.totals.misc_summary import miscellaneous_totals

FINANCE = {"user": "finance", "role": "finance"}


def test_miscellaneous_totals_can_be_filtered_to_one_register_or_cashier():
    async def run():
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
                        status="Auditing",
                        audit_version=1,
                    )
                )
                for id_, name, level, dimension in (
                    ("r1", "Register donation R1", "Register", "R1"),
                    ("r2", "Register donation R2", "Register", "R2"),
                    ("cashier", "Cashier return count", "Cashier", "alice"),
                ):
                    db.add(
                        AuditTotalDefinition(
                            id=f"definition-{id_}",
                            name=name,
                            category="Miscellaneous",
                            reporting_category="Sales" if id_ != "cashier" else "Transaction Type",
                            level=level,
                            active=True,
                        )
                    )
                    db.add(
                        AuditTotal(
                            id=id_,
                            store_day_id="day",
                            audit_version=1,
                            total_name=name,
                            definition_id=f"definition-{id_}",
                            definition_revision=1,
                            level=level,
                            dimension_key=dimension,
                            calculated_amount=0,
                            currency="USD",
                        )
                    )
                await db.commit()

                all_rows = await miscellaneous_totals("S1", None, None, None, "json", 1, 50, db, FINANCE)
                assert all_rows["total"] == 3
                assert {row["reporting_category"] for row in all_rows["items"]} == {
                    "Sales", "Transaction Type"
                }
                category_search = await miscellaneous_totals(
                    "S1", None, None, "transaction type", "json", 1, 50, db, FINANCE
                )
                assert [row["reporting_category"] for row in category_search["items"]] == [
                    "Transaction Type"
                ]
                register = await miscellaneous_totals(
                    "S1", None, None, None, "json", 1, 50, db, FINANCE,
                    level="Register", dimension="R1",
                )
                assert [(row["level"], row["dimension"]) for row in register["items"]] == [
                    ("Register", "R1")
                ]
                cashier = await miscellaneous_totals(
                    "S1", None, None, None, "json", 1, 50, db, FINANCE,
                    level="Cashier", dimension="alice",
                )
                assert [(row["level"], row["dimension"]) for row in cashier["items"]] == [
                    ("Cashier", "alice")
                ]
                with pytest.raises(HTTPException, match="level and dimension must be provided together"):
                    await miscellaneous_totals(
                        "S1", None, None, None, "json", 1, 50, db, FINANCE, level="Register"
                    )
        finally:
            await engine.dispose()

    asyncio.run(run())
