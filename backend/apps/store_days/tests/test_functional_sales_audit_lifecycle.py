"""Oracle error lifecycle, FT-043 onward (documents/FUNCTIONAL_TESTS.md)."""

import pytest
from apps.ingest.auto_audit import reconcile_store_scope
from apps.store_days.tests.test_functional_ft002 import DAY, FIXTURES, RTLOG, STORE, setup
from apps.store_days.tests.test_functional_sales_audit_import import blocks, load, rtlog
from apps.store_days.tests.test_store_day_agent import run_with_db
from models import Case, TransactionLine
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


async def open_cases(db):
    await reconcile_store_scope(db, DAY, {STORE})
    cases = (await db.scalars(select(Case))).all()
    return [(c.case_type, c.status) for c in cases]


def return_of(number: int):
    _, t, _ = blocks()
    refund = t[2]
    head = refund[0]
    return [t[0], t[1], [head[:76] + f"{number:010d}" + head[86:], *refund[1:]], *t[3:]]


def test_ft043_missing_transaction_that_arrives_later_clears_the_gap():
    from apps.ingest.sequence import find_gaps

    async def scenario(db):
        await setup(db)
        _, t, _ = blocks()
        await load(db, rtlog([t[0], t[2], *t[3:]]), "gap")
        assert ("Missing Transaction Number", "In Review") in await open_cases(db)
        assert await find_gaps(db, DAY, store_id=STORE) != {}
        await load(db, (FIXTURES / RTLOG).read_text(), "full")
        await reconcile_store_scope(db, DAY, {STORE})
        assert not any((await find_gaps(db, DAY, store_id=STORE)).values())
        # Difference from sales audit, which clears the error on re-audit: here the case stays open until a
        # reviewer validates it against the fresh transaction.
        assert ("Missing Transaction Number", "In Review") in await open_cases(db)

    run_with_db(scenario)


def test_ft044_changed_resend_of_a_stored_transaction_is_quarantined_not_applied():
    async def scenario(db):
        await setup(db)
        _, t, _ = blocks()
        await load(db, rtlog(t), "one")
        changed = [line.replace("QA-JACKET", "QA-SHIRT") for line in t[1]]
        again = await load(db, rtlog([t[0], changed, t[2], *t[3:]]), "two")
        assert again["sales_and_returns"]["quarantined"] == 1
        assert again["sales_and_returns"]["canonical_created"] == 0
        items = (await db.scalars(select(TransactionLine.item_code))).all()
        assert sorted(items) == ["QA-JACKET", "QA-SHIRT", "QA-TEE", "QA-TEE"]

    run_with_db(scenario)


def test_ft045_return_naming_its_original_sale_is_linked():
    async def scenario(db):
        await setup(db)
        loaded = await load(db, rtlog(return_of(1)), "linked")
        assert loaded["sales_and_returns"]["returns_linked"] == 1
        assert await open_cases(db) == []

    run_with_db(scenario)


def test_ft046_return_naming_a_sale_not_on_file_is_an_error():
    async def scenario(db):
        await setup(db)
        loaded = await load(db, rtlog(return_of(99)), "unlinked")
        assert loaded["sales_and_returns"]["returns_linked"] == 0
        assert await open_cases(db) == [("Return sale link unresolved", "In Review")]

    run_with_db(scenario)


def test_ft047_return_of_more_than_was_sold_is_an_error():
    async def scenario(db):
        await setup(db)
        _, t, _ = blocks()
        # Sale 1 sold 2 tees; this return takes back 3 against sale 1.
        refund = [
            line.replace("N000000010000", "N000000030000").replace(
                f"N{100000:020d}", f"N{300000:020d}"
            )
            for line in return_of(1)[2]
        ]
        await load(db, rtlog([t[0], t[1], refund, *t[3:]]), "over")
        assert ("Return Exceeds Original Sale", "In Review") in await open_cases(db)

    run_with_db(scenario)
