"""Oracle ReSA import and audit scenarios, FT-004 to FT-008 (documents/FUNCTIONAL_TESTS.md)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.ingest.auto_audit import reconcile_store_scope
from apps.ingest.contracts import PosLogRequest
from apps.ingest.routes import ingest_pos_log
from apps.store_days.tests.test_functional_ft002 import (
    DAY,
    FIXTURES,
    RTLOG,
    STORE,
    setup,
    totals,
)
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.system.models import SystemOption
from apps.system.options import BACKDATED_TRANSACTION_DAYS_KEY
from fastapi import HTTPException
from models import CanonicalTransaction, Case, RegisterEvent
from sqlalchemy import select


def blocks() -> tuple[str, list[list[str]], str]:
    """The clean day's file head, its transactions (each a list of records), and its file tail."""
    lines = (FIXTURES / RTLOG).read_text().splitlines()
    transactions: list[list[str]] = []
    for line in lines[1:-1]:
        if line.startswith("THEAD"):
            transactions.append([])
        transactions[-1].append(line)
    return lines[0], transactions, lines[-1]


def rtlog(transactions: list[list[str]]) -> str:
    fhead, _, ftail = blocks()
    body = [fhead, *(line for transaction in transactions for line in transaction)]
    body = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(body, 1)]
    ftail = ftail[:5] + f"{len(body) + 1:010d}" + f"{len(body) - 1:010d}"
    return "\n".join([*body, ftail]) + "\n"


def numbered(transaction: list[str], number: int, kind: str | None = None) -> list[str]:
    head = transaction[0]
    head = head[:34] + f"{number:010d}" + head[44:]
    if kind:
        head = head[:64] + f"{kind:<6}{kind:<6}" + head[76:]
    return [head, *transaction[1:]]


async def load(db, content: str, delivery: str = "ft-import"):
    return await ingest_pos_log(
        PosLogRequest(format="rtlog", delivery_id=delivery, content=content),
        db,
        {"user": "it", "role": "it"},
    )


async def open_case_types(db) -> set[str]:
    await reconcile_store_scope(db, DAY, {STORE})
    return set((await db.scalars(select(Case.case_type).where(Case.status != "Closed"))).all())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    async def refresh_synthetic_release():
        return set()

    async def no_model_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")
    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)
    monkeypatch.setattr(llm, "narrate", no_model_narrative)


def test_ft004_aborted_void_is_not_a_sale():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        aborted = numbered(transactions[1], 4, "VOID")
        await load(db, rtlog([*transactions[:3], aborted, *transactions[3:]]))

        result = await totals(db)
        assert result["transactions"] == 3
        assert result["POS Net"] == Decimal("80.00")
        assert result["CASH"] == Decimal("80.00")
        assert (await db.scalars(select(RegisterEvent.event_type))).all().count("void") == 1

    run_with_db(scenario)


def test_ft005_even_exchange_nets_to_zero():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        sale = transactions[1]  # one $50 jacket
        # Return a jacket and take another of the same value: no money changes hands.
        sold = sale[1]
        returned = sold[:15] + "R" + sold[16:]
        returned = returned.replace("P000000010000", "N000000010000")
        head = numbered(sale, 4, "EEXCH")[0]
        exchange = [head, sold, returned, "TTAIL" + " " * 10 + f"{2:010d}"]
        loaded = await load(db, rtlog([*transactions[:3], exchange, *transactions[3:]]))
        assert loaded["not_mapped"] == []

        result = await totals(db)
        assert result["transactions"] == 5  # the exchange is stored as one return and one sale
        assert result["POS Net"] == Decimal("80.00")
        assert result["CASH"] == Decimal("80.00")

    run_with_db(scenario)


def test_ft006_redelivered_file_is_not_counted_twice():
    async def scenario(db):
        await setup(db)
        content = (FIXTURES / RTLOG).read_text()
        await load(db, content, "first")
        again = await load(db, content, "second")
        assert again["sales_and_returns"]["canonical_created"] == 0

        result = await totals(db)
        assert result["transactions"] == 3
        assert result["CASH"] == Decimal("80.00")
        assert result["CASHP"] == Decimal("80.00")

    run_with_db(scenario)


def test_ft007_gap_in_transaction_numbers_is_a_missing_transaction():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        await load(db, rtlog([transactions[0], transactions[2], *transactions[3:]]))  # 1, 3
        assert "Missing Transaction Number" in await open_case_types(db)

    run_with_db(scenario)


def test_ft008_transaction_older_than_the_backdating_limit_is_refused():
    async def scenario(db):
        await setup(db)
        db.add(
            SystemOption(
                key=BACKDATED_TRANSACTION_DAYS_KEY,
                value="0",
                updated_by="it",
                updated_at=datetime.now(UTC),
            )
        )
        await db.commit()
        try:
            loaded = await load(db, (FIXTURES / RTLOG).read_text())
        except HTTPException as error:
            assert error.status_code == 422
        else:
            assert loaded["sales_and_returns"]["canonical_created"] == 0
        assert (await db.scalars(select(CanonicalTransaction))).all() == []

    run_with_db(scenario)


def edit_sale_two(change) -> str:
    _, transactions, _ = blocks()
    transactions[1] = [change(line) for line in transactions[1]]
    return rtlog(transactions)


def test_ft009_tender_that_does_not_cover_the_sale_is_out_of_balance():
    async def scenario(db):
        await setup(db)

        # Sale 2 is $50.00 but only $45.00 was tendered.
        def short_tender(line: str) -> str:
            if not line.startswith("TTEND"):
                return line
            return line.replace(f"{500000:020d}", f"{450000:020d}")

        await load(db, edit_sale_two(short_tender))
        assert "Transaction Out of Balance" in await open_case_types(db)

    run_with_db(scenario)


def test_ft010_item_missing_from_item_master_is_an_error():
    async def scenario(db):
        await setup(db)
        await load(db, edit_sale_two(lambda line: line.replace("QA-JACKET", "QA-NOITEM")))
        assert "Product not found" in await open_case_types(db)

    run_with_db(scenario)


def test_ft011_post_void_of_a_transaction_not_on_file_is_an_error():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        head = numbered(transactions[1], 4, "PVOID")[0]
        void = [head[:76] + f"{99:010d}" + head[86:], "TTAIL" + " " * 10 + "0" * 10]
        await load(db, rtlog([*transactions[:3], void, *transactions[3:]]))
        assert "Void Without Original Transaction" in await open_case_types(db)
        assert (await totals(db))["CASH"] == Decimal("80.00")  # nothing was cancelled

    run_with_db(scenario)


def test_ft012_short_till_shows_as_a_cash_shortage():
    async def scenario(db):
        await setup(db)
        content = (FIXTURES / RTLOG).read_text()
        # The till declares $70.00 against $80.00 of net cash sales.
        await load(db, content.replace(f"{800000:020d}", f"{700000:020d}"))
        result = await totals(db)
        assert result["CASH"] == Decimal("80.00")
        assert result["CASHP"] == Decimal("70.00")
        assert result["CASHO"] == Decimal("10.00")  # calculated less declared: short

    run_with_db(scenario)
