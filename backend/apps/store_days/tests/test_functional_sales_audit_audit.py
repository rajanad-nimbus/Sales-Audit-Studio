"""Oracle audit-error scenarios, FT-017 to FT-026 (documents/FUNCTIONAL_TESTS.md).

Each scenario edits one thing in the clean day (store 9753, 6 December 2026) and names the audit error sales audit raises.
"""

from decimal import Decimal

import pytest
from apps.ingest.auto_audit import reconcile_store_scope
from apps.store_days.tests.test_functional_ft002 import DAY, FIXTURES, RTLOG, STORE, setup, totals
from apps.store_days.tests.test_functional_sales_audit_import import (
    blocks,
    edit_sale_two,
    load,
    rtlog,
)
from apps.store_days.tests.test_store_day_agent import run_with_db
from fastapi import HTTPException
from models import CanonicalTransaction, Case
from models import Exception as DBException
from sqlalchemy import select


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


async def errors_for(db, content: str) -> set[str]:
    await setup(db)
    await load(db, content)
    await reconcile_store_scope(db, DAY, {STORE})
    rows = await db.scalars(
        select(DBException.exception_type)
        .join(Case, Case.id == DBException.case_id)
        .where(Case.status != "Closed")
    )
    return set(rows.all())


def without(content: str, prefix: str) -> str:
    """The file with every record of one type removed from sale 2, tails recounted."""
    lines, kept, in_sale_two = content.splitlines(), [], False
    for line in lines:
        if line.startswith("THEAD"):
            in_sale_two = line[34:44] == f"{2:010d}"
        if in_sale_two and line.startswith(prefix):
            continue
        kept.append(line)
    out, count = [], 0
    for n, line in enumerate(kept, 1):
        if line.startswith("TTAIL"):
            line = line[:15] + f"{count:010d}"
            count = 0
        elif line.startswith(("TITEM", "TTEND")):
            count += 1
        out.append(line[:5] + f"{n:010d}" + line[15:])
    out[-1] = out[-1][:5] + f"{len(out):010d}" + f"{len(out) - 2:010d}"
    return "\n".join(out) + "\n"


def clean() -> str:
    return (FIXTURES / RTLOG).read_text()


def test_ft017_clean_day_raises_no_error():
    async def scenario(db):
        assert await errors_for(db, clean()) == set()

    run_with_db(scenario)


def test_ft018_sale_with_no_tender_is_an_error():
    async def scenario(db):
        errors = await errors_for(db, without(clean(), "TTEND"))
        assert "TENDER_MISSING" in errors

    run_with_db(scenario)


def test_ft019_sale_line_sent_as_a_return_is_a_refund_with_no_tender():
    async def scenario(db):
        content = edit_sale_two(lambda line: line.replace("P000000010000", "N000000010000", 1))
        assert await errors_for(db, content) == {"MISSING_REFUND"}

    run_with_db(scenario)


def test_ft020_card_sale_stays_out_of_cash():
    async def scenario(db):
        await setup(db)
        content = edit_sale_two(lambda line: line.replace("CASH  1000", "VISA  3000"))
        await load(db, content)
        result = await totals(db)
        assert result["CASH"] == Decimal("30.00")  # the $50.00 sale was paid by card
        assert result["POS Net"] == Decimal("80.00")

    run_with_db(scenario)


def test_ft021_day_with_no_sales_has_zero_totals_and_no_error():
    async def scenario(db):
        _, transactions, _ = blocks()
        content = rtlog(transactions[3:])  # only the till total and day close
        content = content.replace(f"{800000:020d}", f"{0:020d}")
        assert await errors_for(db, content) == set()
        result = await totals(db)
        assert result["transactions"] == 0
        assert result["CASH"] == Decimal("0.00")

    run_with_db(scenario)


def test_ft022_return_only_day_is_negative_net_sales():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        await load(db, rtlog([transactions[2], *transactions[3:]]))
        result = await totals(db)
        assert result["POS Net"] == Decimal("-10.00")
        assert result["CASH"] == Decimal("-10.00")

    run_with_db(scenario)


def test_ft023_file_with_a_sale_that_has_no_items_is_refused():
    async def scenario(db):
        await setup(db)
        with pytest.raises(HTTPException) as refused:
            await load(db, without(clean(), "TITEM"))
        assert refused.value.status_code == 422
        assert (await db.scalars(select(CanonicalTransaction))).all() == []

    run_with_db(scenario)


def test_ft024_sale_split_across_cash_and_card_counts_each_tender():
    async def scenario(db):
        await setup(db)
        lines = edit_sale_two(lambda line: line).splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("TTEND") and "500000" in line)
        cash = lines[at].replace(f"{500000:020d}", f"{200000:020d}")
        card = lines[at].replace("CASH  1000", "VISA  3000").replace(f"{500000:020d}", f"{300000:020d}")
        lines[at : at + 1] = [cash, card]
        lines = [line for line in lines]
        lines = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(lines, 1)]
        lines = [
            line[:15] + f"{3:010d}" if line.startswith("TTAIL") and i == at + 2 else line
            for i, line in enumerate(lines)
        ]
        lines[-1] = lines[-1][:5] + f"{len(lines):010d}" + f"{len(lines) - 2:010d}"
        # The till holds $30.00 + $20.00 of cash.
        await load(db, "\n".join(lines).replace(f"{800000:020d}", f"{500000:020d}") + "\n")
        result = await totals(db)
        assert result["CASH"] == Decimal("50.00")
        assert result["POS Net"] == Decimal("80.00")
        assert result["CASHO"] == Decimal("0.00")

    run_with_db(scenario)


def test_ft025_refund_paid_back_on_card_leaves_cash_untouched():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        refund = [line.replace("CASH  1000", "VISA  3000") for line in transactions[2]]
        await load(db, rtlog([*transactions[:2], refund, *transactions[3:]]))
        result = await totals(db)
        assert result["POS Net"] == Decimal("80.00")
        assert result["CASH"] == Decimal("90.00")  # $90.00 taken in cash; the $10.00 went back to the card

    run_with_db(scenario)


def test_ft026_late_file_adds_only_the_new_transactions():
    async def scenario(db):
        await setup(db)
        _, transactions, _ = blocks()
        first = await load(db, rtlog([transactions[0], *transactions[3:]]))
        assert first["sales_and_returns"]["canonical_created"] == 1
        second = await load(db, rtlog(transactions), "late")
        assert second["sales_and_returns"]["canonical_created"] == 2
        assert (await totals(db))["transactions"] == 3

    run_with_db(scenario)
