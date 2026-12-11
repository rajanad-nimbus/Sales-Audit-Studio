"""Migration 0188 on Postgres: partitions by business date, verified copy, abort and downgrade."""

import asyncio
import importlib.util
import json
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from apps.cases.models import Case, ExceptionTransaction
from apps.cases.models import Exception as DBException
from apps.corrections.models import TransactionAdjustment
from apps.ingest.models import RegisterEvent
from apps.transactions.models import CanonicalTransaction, TransactionLine, TransactionTender
from models import Base
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

POSTGRES_URL = os.getenv("ZETSA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="ZETSA_TEST_POSTGRES_URL not configured")

PATH = Path(__file__).parents[3] / "alembic/versions/0188_partition_by_business_date.py"
NOW = datetime(2026, 10, 5, tzinfo=UTC)
TRIGGER_FUNCTIONS = """
CREATE FUNCTION require_business_date_digits() RETURNS trigger AS $$
BEGIN RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE FUNCTION forbid_business_date_change() RETURNS trigger AS $$
BEGIN RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE FUNCTION forbid_transaction_business_date_change() RETURNS trigger AS $$
BEGIN RETURN NEW; END $$ LANGUAGE plpgsql;
"""


def migration():
    spec = importlib.util.spec_from_file_location("m0188", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.context = SimpleNamespace(is_offline_mode=lambda: False)
    return module


def transaction(row_id, day, kind="Sale", **extra):
    return CanonicalTransaction(
        id=row_id,
        business_date=day,
        transaction_date=NOW,
        event_timestamp=NOW,
        processing_timestamp=NOW,
        settlement_date=day,
        transaction_type=kind,
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10"),
        store_id="S1",
        channel_id="store",
        reconciliation_status="Open",
        disposition="Open",
        **extra,
    )


async def seed(sessions):
    async with sessions() as db:
        db.add_all(
            [
                transaction("t1", "2026-09-30"),
                transaction("t2", "2026-10-05"),
                transaction("t3", "2026-10-06"),
                transaction("r1", "2026-10-06", "Return", original_transaction_id="t1"),
            ]
        )
        await db.flush()
        db.add_all(
            [
                TransactionLine(
                    id="l1",
                    transaction_id="t2",
                    line_no=1,
                    item_code="I",
                    quantity=1,
                    unit_price=1,
                    gross_amount=1,
                ),
                TransactionTender(id="n1", transaction_id="t2", tender_type="Cash", amount=1),
                TransactionAdjustment(
                    id="a1",
                    transaction_id="t2",
                    adjustment_type="X",
                    proposed_values={},
                    rationale="r",
                    proposed_by="p",
                ),
                Case(
                    id="c1",
                    case_number="C-1",
                    case_type="T",
                    business_date="2026-10-05",
                    store_id="S1",
                    currency="USD",
                ),
                RegisterEvent(
                    id="ev1",
                    source_record_id="src-ev1",
                    source_format="rtlog",
                    store_id="S1",
                    business_date="2026-10-05",
                    register_id="R1",
                    event_type="no_sale",
                    event_time=NOW,
                    transaction_number="1",
                ),
            ]
        )
        await db.flush()
        db.add(
            DBException(
                id="e1",
                case_id="c1",
                exception_type="X",
                exception_family="F",
                source_system="POS",
                detection_origin="R",
                detection_rule_id="X",
                exception_amount=Decimal("1"),
                estimated_exposure=Decimal("1"),
                severity="Low",
                confidence="High",
                close_impact="No",
            )
        )
        await db.flush()
        db.add(ExceptionTransaction(exception_id="e1", transaction_id="t2"))
        await db.commit()


def scenario(check):
    async def run():
        schema = "zetsa_test_" + uuid.uuid4().hex
        admin = create_async_engine(POSTGRES_URL)
        engine = None
        try:
            async with admin.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            engine = create_async_engine(
                POSTGRES_URL, connect_args={"server_settings": {"search_path": schema}}
            )
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
                for statement in TRIGGER_FUNCTIONS.split(";\n"):
                    if statement.strip():
                        await connection.execute(text(statement))
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            await seed(sessions)
            await check(engine, sessions)
        finally:
            if engine is not None:
                await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin.dispose()

    asyncio.run(run())


def run_migration(module, direction):
    def apply(sync_connection):
        with Operations.context(MigrationContext.configure(sync_connection)):
            getattr(module, direction)()

    return apply


async def kinds(engine):
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT relname, relkind FROM pg_class WHERE relnamespace = current_schema()::regnamespace "
                "AND relname IN ('canonical_transactions', 'canonical_transactions_old', "
                "'transaction_lines', 'register_events')"
            )
        )
        return {
            name: (kind.decode() if isinstance(kind, bytes) else kind) for name, kind in rows.all()
        }


def test_upgrade_partitions_by_month_keeps_every_row_and_downgrade_swaps_back():
    async def check(engine, sessions):
        module = migration()
        async with engine.begin() as connection:
            await connection.run_sync(run_migration(module, "upgrade"))
        assert (await kinds(engine))["canonical_transactions"] == "p"
        assert (await kinds(engine))["canonical_transactions_old"] == "r"
        async with sessions() as db:
            counts = {
                table: await db.scalar(text(f"SELECT count(*) FROM {table}"))
                for table in (
                    "canonical_transactions",
                    "transaction_lines",
                    "transaction_tenders",
                    "register_events",
                    "exception_transactions",
                )
            }
            assert counts == {
                "canonical_transactions": 4,
                "transaction_lines": 1,
                "transaction_tenders": 1,
                "register_events": 1,
                "exception_transactions": 1,
            }
            assert await db.scalar(text("SELECT count(*) FROM canonical_transactions_default")) == 0
            # A query for one business date reads one month's partition only.
            plan = json.dumps(
                (
                    await db.execute(
                        text(
                            "EXPLAIN (FORMAT JSON) SELECT * FROM canonical_transactions "
                            "WHERE business_date = '2026-10-05' AND store_id = 'S1'"
                        )
                    )
                ).scalar()
            )
            assert "canonical_transactions_2026_10" in plan
            assert "canonical_transactions_2026_09" not in plan
            assert "canonical_transactions_2026_11" not in plan
            # The return link and the exception link keep their dates and have no foreign key.
            assert (
                await db.scalar(
                    text("SELECT original_business_date FROM canonical_transactions WHERE id='r1'")
                )
                == "2026-09-30"
            )
            await db.execute(
                text(
                    "INSERT INTO exception_transactions (exception_id, transaction_id, business_date)"
                    " VALUES ('e1', 'nowhere', '2026-10-05')"
                )
            )
            await db.rollback()
        # A child must match a transaction and its date.
        for sql in (
            "INSERT INTO transaction_tenders (id, transaction_id, business_date, tender_type, amount) "
            "VALUES ('x1', 'nowhere', '2026-10-05', 'Cash', 1)",
            "INSERT INTO transaction_tenders (id, transaction_id, business_date, tender_type, amount) "
            "VALUES ('x2', 't2', '2026-10-06', 'Cash', 1)",
        ):
            async with sessions() as db:
                with pytest.raises(IntegrityError):
                    await db.execute(text(sql))
                await db.rollback()
        # A row written after the swap survives the downgrade.
        async with sessions() as db:
            db.add(transaction("late", "2026-10-07"))
            await db.commit()
        async with engine.begin() as connection:
            await connection.run_sync(run_migration(module, "downgrade"))
        kind = await kinds(engine)
        assert kind["canonical_transactions"] == "r" and "canonical_transactions_old" not in kind
        async with sessions() as db:
            assert await db.scalar(text("SELECT count(*) FROM canonical_transactions")) == 5
            assert (
                await db.scalar(text("SELECT count(*) FROM canonical_transactions WHERE id='late'"))
                == 1
            )

    scenario(check)


def test_a_copy_that_does_not_match_aborts_and_changes_nothing(monkeypatch):
    async def check(engine, sessions):
        module = migration()
        real = module.copy_rows

        def lossy(bind, table):
            real(bind, table)
            if table == "canonical_transactions":
                bind.execute(text("DELETE FROM canonical_transactions WHERE id = 't3'"))

        monkeypatch.setattr(module, "copy_rows", lossy)
        with pytest.raises((module.PartitionCopyMismatch, DBAPIError)) as failure:
            async with engine.begin() as connection:
                await connection.run_sync(run_migration(module, "upgrade"))
        assert "canonical_transactions" in str(failure.value)
        kind = await kinds(engine)
        assert kind["canonical_transactions"] == "r"
        assert "canonical_transactions_old" not in kind
        async with sessions() as db:
            assert await db.scalar(text("SELECT count(*) FROM canonical_transactions")) == 4

    scenario(check)
