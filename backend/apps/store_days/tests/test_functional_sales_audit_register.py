"""Oracle register-activity scenarios, FT-014 to FT-016 (documents/FUNCTIONAL_TESTS.md)."""

from decimal import Decimal

import pytest
from apps.ingest.contracts import PosLogRequest
from apps.ingest.routes import ingest_pos_log
from apps.store_days.tests.test_functional_ft002 import FIXTURES, RTLOG, setup, totals
from apps.store_days.tests.test_functional_sales_audit_import import open_case_types
from apps.store_days.tests.test_store_day_agent import run_with_db
from models import RegisterEvent
from sqlalchemy import select


def rtlog_with_register_event(kind: str, dollars: int = 0, reason: str = "MISC  ") -> str:
    """The clean day plus one register event, as transaction 4. A cash amount is sent as a tender."""
    lines = (FIXTURES / RTLOG).read_text().splitlines()
    body, ftail = lines[:-1], lines[-1]
    at = next(i for i, line in enumerate(body) if line[64:70] == "TOTAL ")
    head = next(line for line in body if line.startswith("THEAD"))
    tender = next(line for line in body if line.startswith("TTEND"))
    event = [
        head[:34] + f"{4:010d}" + head[44:64] + f"{kind:<6}{kind:<6}" + " " * 15 + reason + head[97:]
    ]
    if dollars:
        event.append(tender[:27] + "N" + f"{dollars * 10000:020d}" + tender[48:])
    event.append("TTAIL" + " " * 10 + f"{1 if dollars else 0:010d}")
    body[at:at] = event
    body = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(body, 1)]
    ftail = ftail[:5] + f"{len(body) + 1:010d}" + f"{len(body) - 1:010d}"
    return "\n".join([*body, ftail]) + "\n"


async def load(db, content: str):
    loaded = await ingest_pos_log(
        PosLogRequest(format="rtlog", delivery_id="ft-register", content=content),
        db,
        {"user": "it", "role": "it"},
    )
    assert loaded["problems"] == []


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


def test_ft014_paid_out_without_a_reason_is_an_error():
    async def scenario(db):
        await setup(db)
        await load(db, rtlog_with_register_event("PAIDOU", 5, reason="      ").replace(
            f"{800000:020d}", f"{750000:020d}"
        ))
        assert "Missing Paid-In/Out Reason" in await open_case_types(db)

    run_with_db(scenario)


def test_ft015_paid_out_with_a_reason_is_clean():
    async def scenario(db):
        await setup(db)
        await load(db, rtlog_with_register_event("PAIDOU", 5).replace(
            f"{800000:020d}", f"{750000:020d}"
        ))
        assert "Missing Paid-In/Out Reason" not in await open_case_types(db)

    run_with_db(scenario)


@pytest.mark.parametrize("kind", ["PULL", "LOAN"])
def test_ft016_pull_and_loan_do_not_change_cash_sales(kind):
    async def scenario(db):
        await setup(db)
        await load(db, rtlog_with_register_event(kind, 20))
        stored = (await db.scalars(select(RegisterEvent.event_type))).all()
        assert kind.lower() in stored

        result = await totals(db)
        assert result["CASH"] == Decimal("80.00")  # Sales audit leaves loans and pulls out of tender totals
        assert result["CASHO"] == Decimal("0.00")
        assert result["POS Net"] == Decimal("80.00")

    run_with_db(scenario)
