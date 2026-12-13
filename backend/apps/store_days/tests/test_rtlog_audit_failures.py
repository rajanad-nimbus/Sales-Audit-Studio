"""Each failing audit rule, driven by an RTLOG load, then the agent's investigation of the case it opens."""

import pytest
from apps.cases.workflows import investigate_case
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.tests.test_rtlog import build
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditEvent, AuditTotalDefinition, Case, FoundationReference
from models import Exception as DBException
from sqlalchemy import select

STORE, DAY = "4241", "2014-07-17"
USER = {"user": "it", "role": "it"}


def sale(
    number,
    code="SHIRT",
    qty="10000",
    unit="100000",
    tender="110000",
    tax="13000",
    discount=None,
    **item,
):
    def fill(b):
        b.head(transaction_number=number, cashier="C1")
        b.item(code, qty=qty, unit=unit, **item)
        if discount:
            b.add(
                "IDISC",
                promotion="",
                discount_type="",
                quantity_sign="P",
                quantity="10000",
                unit_discount=discount,
            )
        if tax:
            b.tax(amount=tax, rate="130000")
        b.tender(amount=tender)

    return fill


def returned(number, original, qty="10000", tender="110000", tax="13000"):
    def fill(b):
        b.head(
            transaction_number=number,
            cashier="C1",
            type="RETURN",
            original_transaction_number=original,
            original_register="001",
        )
        b.item("SHIRT", qty=qty, unit="100000", sign="N")
        if tax:
            b.tax(amount=tax, rate="130000", sign="N")
        b.tender(amount=tender, sign="N")

    return fill


SCENARIOS = {
    "SKU_NOT_FOUND": [(sale(1, code="GHOST"), None)],
    "TRAN_OUT_BAL": [(sale(1, tender="90000"), None)],
    "TAX_MISMATCH": [(sale(1, tax="5000"), None)],
    "DISC_REASON_REQ": [(sale(1, discount="10000", tender="90000", tax=None), None)],
    "RETURN_OVER_SOLD": [(sale(1), None), (returned(2, 1, qty="20000"), None)],
    "RETURN_LINK_UNRESOLVED": [(returned(2, 99, tender="100000", tax=None), None)],
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    async def none(*_a, **_k):
        return None

    async def empty():
        return set()

    monkeypatch.setattr(integration, "refresh", empty)
    monkeypatch.setattr(llm, "narrate", none)


@pytest.mark.parametrize("expected", list(SCENARIOS))
def test_rtlog_audit_failure_opens_a_case_and_the_agent_investigates(expected):
    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS"),
                FoundationReference(
                    id="s",
                    category="Store",
                    code=STORE,
                    name="S",
                    active=True,
                    attributes={"area": 4500},
                ),
                FoundationReference(
                    id="i", category="Item", code="SHIRT", name="Shirt", active=True
                ),
            ]
        )
        db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
        await db.flush()
        request = PosLogRequest(
            format="rtlog", delivery_id="d", content=build(*SCENARIOS[expected])
        )
        loaded = await ingest_pos_log(request, db, USER)
        await reconciliation.reconcile(db, DAY)
        await db.commit()
        raised = {e.exception_type for e in (await db.execute(select(DBException))).scalars()}
        assert expected in raised, (loaded, raised)
        cases = (await db.execute(select(Case))).scalars().all()
        assert cases, "an audit failure must open a case"
        rec = await investigate_case(cases[0].id, db, {"user": "finance", "role": "finance"})
        assert rec is not None
        events = {e.event_type for e in (await db.execute(select(AuditEvent))).scalars()}
        assert any("INVESTIGATION" in e for e in events), events

    run_with_db(scenario)


def test_duplicate_sale_with_different_payment_references_is_resolved_by_the_store_day_agent():
    from apps.store_days import automation
    from models import CanonicalTransaction

    def twin(reference):
        def fill(b):
            b.head(transaction_number=5, cashier="C1", payment_reference=reference)
            b.item("SHIRT", qty="10000", unit="100000")
            b.tax(amount="13000", rate="130000")
            b.tender(amount="113000")

        return fill

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS"),
                FoundationReference(
                    id="s",
                    category="Store",
                    code=STORE,
                    name="S",
                    active=True,
                    attributes={"area": 4500},
                ),
                FoundationReference(
                    id="i", category="Item", code="SHIRT", name="Shirt", active=True
                ),
            ]
        )
        db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
        await db.flush()
        request = PosLogRequest(
            format="rtlog",
            delivery_id="d",
            content=build((twin("PAYREF-A"), None), (twin("PAYREF-B"), None)),
        )
        loaded = await ingest_pos_log(request, db, USER)
        assert loaded["sales_and_returns"]["canonical_created"] == 2, loaded
        replayed = await ingest_pos_log(
            PosLogRequest(format="rtlog", delivery_id="d-replay", content=request.content),
            db,
            USER,
        )
        assert replayed["sales_and_returns"]["canonical_created"] == 0, replayed
        assert replayed["sales_and_returns"]["duplicates_skipped"] == 2, replayed
        await reconciliation.reconcile(db, DAY)
        await db.commit()
        raised = {e.exception_type for e in (await db.execute(select(DBException))).scalars()}
        assert "DUPLICATE_SALES" in raised, raised
        cases = (await db.execute(select(Case))).scalars().all()
        assert any(
            c.case_type == "Duplicate Sales" or "DUPLICATE" in c.case_type.upper() for c in cases
        ), [c.case_type for c in cases]
        await automation.run_store_day_agent(db, DAY)
        statuses = {
            t.disposition for t in (await db.execute(select(CanonicalTransaction))).scalars()
        }
        assert "Duplicate" in statuses, statuses

    run_with_db(scenario)


def test_return_waits_when_its_rtlog_original_number_matches_two_sales():
    from apps.ingest.service import link_returns
    from models import CanonicalTransaction

    def sale_with_reference(reference):
        def fill(builder):
            builder.head(transaction_number=5, cashier="C1", payment_reference=reference)
            builder.item("SHIRT", qty="10000", unit="100000")
            builder.tax(amount="13000", rate="130000")
            builder.tender(amount="113000")

        return fill

    def return_sale(builder):
        builder.head(
            transaction_number=6,
            cashier="C1",
            type="RETURN",
            original_transaction_number=5,
            original_register="001",
        )
        builder.item("SHIRT", qty="10000", unit="100000", sign="N")
        builder.tax(amount="13000", rate="130000", sign="N")
        builder.tender(amount="113000", sign="N")

    async def scenario(db):
        db.add_all([SourceSetting(source_system="POS")])
        await db.flush()
        request = PosLogRequest(
            format="rtlog",
            delivery_id="ambiguous-return",
            content=build(
                (sale_with_reference("PAYREF-A"), None),
                (sale_with_reference("PAYREF-B"), None),
                (return_sale, None),
            ),
        )
        loaded = await ingest_pos_log(request, db, USER)
        assert loaded["sales_and_returns"]["canonical_created"] == 3, loaded
        rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
        returned = next(row for row in rows if row.transaction_type == "Return")
        assert returned.original_reference == f"RTLOG-{STORE}-{DAY}-001-5"
        assert returned.original_transaction_id is None
        assert await link_returns(db, {(STORE, returned.original_reference, DAY)}) == 0
        assert returned.original_transaction_id is None

    run_with_db(scenario)


def test_return_links_to_the_sale_half_of_an_rtlog_exchange_when_unambiguous():
    from models import CanonicalTransaction

    def exchange(builder):
        builder.head(transaction_number=5, cashier="C1", type="RETURN", sub_type="RETURN")
        builder.item("OLD", qty="10000", unit="100000", sign="N")
        builder.item("NEW", qty="10000", unit="100000")

    def return_exchange_sale(builder):
        builder.head(
            transaction_number=6,
            cashier="C1",
            type="RETURN",
            original_transaction_number=5,
            original_register="001",
        )
        builder.item("NEW", qty="10000", unit="100000", sign="N")
        builder.tender(amount="100000", sign="N")

    async def scenario(db):
        db.add(SourceSetting(source_system="POS"))
        await db.flush()
        loaded = await ingest_pos_log(
            PosLogRequest(
                format="rtlog",
                delivery_id="exchange-return-link",
                content=build((exchange, None), (return_exchange_sale, None)),
            ),
            db,
            USER,
        )
        assert loaded["sales_and_returns"]["canonical_created"] == 3, loaded
        rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
        returned = next(row for row in rows if row.transaction_number == "6")
        exchange_sale = next(
            row
            for row in rows
            if row.transaction_type == "Sale" and row.transaction_number == "5"
        )
        assert returned.original_reference == f"RTLOG-{STORE}-{DAY}-001-5"
        assert returned.original_transaction_id == exchange_sale.id

    run_with_db(scenario)


STANDARD_ONLY = [
    s
    for s in __import__("apps.ingest.scenarios", fromlist=["x"]).scenarios()
    if s.expect & {"DISC_REASON_REQ", "RETURN_OVER_SOLD"}
]


@pytest.mark.parametrize("scenario", STANDARD_ONLY, ids=[s.name for s in STANDARD_ONLY])
def test_rules_rtlog_cannot_express_still_raise_a_case_the_agent_investigates(scenario):
    """The same rules through the standard feed, where they do fire: the agent's behaviour is what RTLOG cannot reach."""
    import uuid

    from apps.ingest import service

    async def go(db):
        for code in scenario.catalog or ():
            db.add(
                FoundationReference(
                    id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                )
            )
        await service.ingest(db, "POS", "pos", scenario.pos)
        await reconciliation.reconcile(db)
        await db.commit()
        rows = [
            r
            for r in (await db.execute(select(DBException))).scalars()
            if r.exception_type in scenario.expect and r.case_id
        ]
        assert {r.exception_type for r in rows} == scenario.expect
        for case_id in {r.case_id for r in rows}:
            assert (
                await investigate_case(case_id, db, {"user": "finance", "role": "finance"})
                is not None
            )

    run_with_db(go)
