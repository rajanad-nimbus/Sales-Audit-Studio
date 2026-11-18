"""Oracle scenarios that need reference data, FT-027 to FT-035 (documents/FUNCTIONAL_TESTS.md).

The base day loads the Store, Register, Cashier and Item references sales audit checks transactions against: store 9753,
register 001, cashier C1 and items SHIRT and COAT. Each scenario then sends one file that breaks one rule.
"""

import uuid

import pytest
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.tests.test_rtlog import Builder, render
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotalDefinition, FoundationReference
from models import Exception as DBException
from sqlalchemy import select

STORE, DAY = "9753", "2026-12-06"
USER = {"user": "it", "role": "it"}


def day_file(*sales, store: str = STORE) -> str:
    """A day of sales; each is a function that fills a Builder. Trailer counts are true."""
    lines = [
        render(
            "FHEAD",
            line_id=1,
            file_type="RTLG",
            created_at="20261206230000",
            business_date="20261206",
            location=store,
            reference="V.14.0",
            origin_system="POS",
        )
    ]
    line_id = 1
    for number, fill in enumerate(sales, 1):
        b = Builder()
        b.head(
            transaction_number=number,
            register="001",
            cashier="C1",
            event_time="20261206101500",
            payment_reference=f"{store}-001-{number}"[-16:],
        )
        fill(b)
        for kind, values in b.lines:
            line_id += 1
            lines.append(render(kind, line_id=line_id, **values))
        line_id += 1
        lines.append(render("TTAIL", line_id=line_id, record_count=len(b.lines) - 1))
    lines.append(render("FTAIL", line_id=line_id + 1, record_count=len(lines) - 1))
    return "\n".join(lines)


def shirt(b, price="1000000", tax="52500", tender="1052500", rate="52500", head=None):
    """A $100.00 sale of one shirt at 5.25% tax, paid in cash."""
    b.item("SHIRT", unit=price)
    b.tax(amount=tax, rate=rate)
    b.tender(amount=tender)


async def errors_for(db, content: str, store: str = STORE) -> set[str]:
    db.add_all(
        [
            SourceSetting(source_system="POS"),
            FoundationReference(
                id="store", category="Store", code=STORE, name="Store", active=True,
                attributes={"area": 4500},
            ),
            FoundationReference(
                id="register", category="Register", code="001", name="Register 1", active=True
            ),
            FoundationReference(
                id="cashier", category="Cashier", code="C1", name="Cashier 1", active=True
            ),
            *(
                FoundationReference(
                    id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                )
                for code in ("SHIRT", "COAT")
            ),
            *(AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS),
        ]
    )
    await db.flush()
    loaded = await ingest_pos_log(
        PosLogRequest(format="rtlog", delivery_id="ref", content=content), db, USER
    )
    assert not loaded["problems"], loaded["problems"]
    await reconciliation.reconcile(db, DAY)
    await db.commit()
    return set((await db.scalars(select(DBException.exception_type))).all())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    async def none(*_args, **_kwargs):
        return None

    async def empty():
        return set()

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")
    monkeypatch.setattr(integration, "refresh", empty)
    monkeypatch.setattr(llm, "narrate", none)


def check(content: str, expected: set[str], store: str = STORE):
    async def scenario(db):
        assert await errors_for(db, content, store) == expected

    run_with_db(scenario)


def test_ft027_base_day_with_full_reference_data_is_clean():
    check(day_file(shirt), set())


def test_ft028_store_missing_from_the_store_reference_is_an_error():
    check(day_file(shirt, store="9999"), {"STORE_NOT_FOUND"}, "9999")


def test_ft029_register_missing_from_the_register_reference_is_an_error():
    content = day_file(shirt).replace("001  ", "002  ", 1)
    check(content, {"REGISTER_NOT_FOUND"})


def test_ft030_cashier_missing_from_the_cashier_reference_is_an_error():
    check(day_file(shirt).replace("C1  ", "C9  ", 1), {"CASHIER_NOT_FOUND"})


def test_ft031_tax_higher_than_the_rate_allows_is_an_error():
    check(day_file(lambda b: shirt(b, tax="200000", tender="1200000")), {"TAX_MISMATCH"})


def test_ft032_tax_lower_than_the_rate_requires_is_an_error():
    check(day_file(lambda b: shirt(b, tax="30000", tender="1030000")), {"TAX_MISMATCH"})


def test_ft033_item_missing_from_the_item_reference_is_an_error():
    check(day_file(lambda b: shirt(b)).replace("SHIRT", "GHOST"), {"SKU_NOT_FOUND"})


def test_ft034_manual_discount_without_a_reason_is_an_error():
    def discounted(b):
        b.item("SHIRT", unit="1000000")
        b.add("IDISC", discount_type="", promotion="", quantity_sign="P", quantity="10000",
              unit_discount="80000")
        b.tax(amount="48300", rate="52500")
        b.tender(amount="968300")

    check(day_file(discounted), {"DISC_REASON_REQ"})


def test_ft035_discount_with_a_reason_is_clean():
    def discounted(b):
        b.item("SHIRT", unit="1000000")
        b.add("IDISC", discount_type="MANUAL", promotion="PROMO1", quantity_sign="P",
              quantity="10000", unit_discount="80000")
        b.tax(amount="48300", rate="52500")
        b.tender(amount="968300")

    check(day_file(discounted), set())
