"""FT-013 (documents/FUNCTIONAL_TESTS.md): a post void of a sale already exported must be raised.

Exports drop a post-voided sale, but a copy already sent downstream stays there. Sales Audit holds no
approved reversal layout for it, so the audit raises a case for the correction to be made downstream.
"""

from decimal import Decimal

from apps.agents.models import AgentSetting
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.ingest.auto_audit import reconcile_store_scope
from apps.ingest.contracts import PosLogRequest
from apps.ingest.routes import ingest_pos_log
from apps.store_days.tests.test_functional_ft002 import (  # noqa: F401 - offline is a fixture
    DAY,
    FIXTURES,
    RTLOG,
    STORE,
    offline,
    rtlog_with_post_void,
    setup,
)
from apps.store_days.tests.test_store_day_agent import run_with_db
from models import CanonicalTransaction, Case
from models import Exception as DBException
from sqlalchemy import select


async def load(db, delivery_id, content):
    loaded = await ingest_pos_log(
        PosLogRequest(format="rtlog", delivery_id=delivery_id, content=content),
        db,
        {"user": "it", "role": "it"},
    )
    assert loaded["problems"] == []
    await reconcile_store_scope(db, DAY, {STORE})


async def mark_exported(db, number):
    sale = await db.scalar(
        select(CanonicalTransaction).where(CanonicalTransaction.transaction_number == number)
    )
    db.add(ExportDestination(id="d1", name="RMS", kind="file", format="json", config={}))
    db.add(
        ExportBatch(
            id="b1",
            destination_id="d1",
            dataset="audited_transactions",
            idempotency_key="k1",
            created_by="it",
            record_count=1,
            payload="{}",
            payload_hash="h",
            status="Sent",
        )
    )
    await db.flush()
    db.add(
        ExportItem(
            id="i1",
            batch_id="b1",
            destination_id="d1",
            dataset="audited_transactions",
            object_id=sale.id,
            state="Delivered",
        )
    )
    await db.commit()


def late_post_void() -> str:
    """Only the PVOID of transaction 2, sent after the day's first delivery."""
    lines = rtlog_with_post_void(2).splitlines()
    at = next(i for i, line in enumerate(lines) if "PVOID PVOID" in line)
    first = next(i for i, line in enumerate(lines) if line.startswith("THEAD"))
    body = [*lines[:first], *lines[at : at + 2]]
    body = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(body, 1)]
    ftail = lines[-1][:5] + f"{len(body) + 1:010d}" + f"{len(body) - 1:010d}"
    return "\n".join([*body, ftail]) + "\n"


async def post_void_errors(db):
    return (
        await db.scalars(
            select(DBException).where(DBException.exception_type == "PVOID_AFTER_EXPORT")
        )
    ).all()


def test_ft013_post_void_of_an_exported_sale_raises_a_case():
    async def scenario(db):
        await setup(db)
        # This scenario verifies the post-void export control, not an external model run.
        db.add(AgentSetting(key="auto_investigate", value={"v": False}, updated_by="test"))
        await db.commit()
        await load(db, "ft013a", (FIXTURES / RTLOG).read_text())
        await mark_exported(db, "2")
        assert await post_void_errors(db) == []

        await load(db, "ft013b", late_post_void())
        (error,) = await post_void_errors(db)
        case = await db.get(Case, error.case_id)
        assert (case.store_id, case.business_date) == (STORE, DAY)
        assert error.exception_amount == Decimal("50.00")

    run_with_db(scenario)


def test_ft013_post_void_before_any_export_raises_nothing():
    async def scenario(db):
        await setup(db)
        await load(db, "ft013c", rtlog_with_post_void(2))
        assert await post_void_errors(db) == []

    run_with_db(scenario)
