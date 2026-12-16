"""A transaction rule can be dry-run for one business date without writing anything."""

import asyncio

import pytest
from apps.controls.rules.transaction_routes import preview_transaction_rule
from fastapi import HTTPException
from integrations.ontology.audit_controls import TransactionRule
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

USER = {"role": "finance"}


def run(rule_id):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                return await preview_transaction_rule(
                    rule_id, business_date="2026-11-01", store_id=None, db=db, _=USER
                )
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_dry_run_reports_what_the_rule_would_raise(install_controls):
    install_controls(
        transaction_rules=[
            TransactionRule(
                id="R1",
                name="Sales",
                error_code="X",
                conditions=({"field": "transaction_type", "operator": "eq", "value": "Sale"},),
                record_type="Sale",
            )
        ]
    )
    result = run("R1")
    assert result["would_raise"] == 0
    assert result["transactions_checked"] == 0


def test_dry_run_of_unknown_rule_is_404(install_controls):
    install_controls(transaction_rules=[])
    with pytest.raises(HTTPException) as caught:
        run("nope")
    assert caught.value.status_code == 404
