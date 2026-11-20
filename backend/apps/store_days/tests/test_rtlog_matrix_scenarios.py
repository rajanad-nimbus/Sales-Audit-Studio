"""The full POS scenario matrix, rendered as RTLOG files and loaded through the RTLOG route.

Each scenario's expected audit errors are compared with what the RTLOG load raises; every failure then gets an agent
investigation.
"""

import uuid
from decimal import Decimal

import pytest
from apps.cases.workflows import investigate_case
from apps.ingest import reconciliation, scenarios
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.tests.test_rtlog import Builder, render
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditEvent, AuditTotalDefinition, FoundationReference
from models import Exception as DBException
from sqlalchemy import select

USER = {"user": "it", "role": "it"}
STORE = "4241"
GROUPS = {
    "Cash": ("CASH", "1000"),
    "Card": ("CCARD", "3000"),
    "Voucher": ("VOUCH", "4000"),
    "GiftCard": ("GCERT", "4040"),
    "StoreCredit": ("SCRED", "4040"),
    "Other": ("OTHERS", "9011"),
}


def units(value) -> str:
    return str(int((Decimal(str(value)) * 10000).to_integral_value())).rjust(1, "0")


def rtlog_for(scenario) -> str:
    lines = [
        render(
            "FHEAD",
            line_id=1,
            file_type="RTLG",
            created_at="20261001230000",
            business_date="20261001",
            location=(
                scenario.pos[0].get("store_id", STORE)
                if scenario.pos and "STORE_NOT_FOUND" in scenario.expect
                else STORE
            ),
            reference="V.14.0",
            origin_system="POS",
        )
    ]
    line_id = 1
    for n, record in enumerate(scenario.pos, start=1):
        b = Builder()
        is_return = record["record_type"] == "Return"
        sign = "N" if is_return else "P"
        original = next(
            (
                i
                for i, r in enumerate(scenario.pos, 1)
                if r["payment_reference"] == record.get("original_reference")
            ),
            None,
        )
        b.head(
            transaction_number=n,
            register=record.get("register_id", "001"),
            cashier=record.get("cashier_id", "C1"),
            type="RETURN" if is_return else "SALE",
            event_time="20261001" + record["event_time"][11:13] + "0000",
            payment_reference=record["payment_reference"][-16:],
            **(
                {
                    "original_transaction_number": original,
                    "original_register": record.get("register_id", "001"),
                }
                if original
                else {}
            ),
        )
        for index, ln in enumerate(record["lines"], start=1):
            b.item(
                ln["item_code"] or "",
                qty=units(ln["quantity"]),
                unit=units(ln["unit_price"]),
                sign=sign,
            )
            if Decimal(ln["tax_rate"]) and ln["tax_code"]:
                b.add(
                    "IGTAX",
                    item_sequence=index,
                    tax_code=ln["tax_code"][:6],
                    rate=units(Decimal(ln["tax_rate"]) * 100),
                    amount_sign=sign,
                    amount=units(ln["tax_amount"]),
                )
        for d in record["discounts"]:
            b.add(
                "IDISC",
                promotion=(d["code"] or "")[:6],
                discount_type=(d["description"] or "")[:6],
                quantity_sign=sign,
                quantity="10000",
                unit_discount=units(d["amount"]),
            )
        for t in record["tenders"]:
            group, type_id = GROUPS[t["tender_type"]]
            b.add("TTEND", group=group, type_id=type_id, sign=sign, amount=units(t["amount"]))
        count = len(b.lines) - 1
        for kind, values in b.lines:
            line_id += 1
            lines.append(render(kind, line_id=line_id, **values))
        line_id += 1
        lines.append(render("TTAIL", line_id=line_id, record_count=count))
    lines.append(render("FTAIL", line_id=line_id + 1, record_count=len(lines) - 1))
    return "\n".join(lines)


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


# The standard RTLOG importer rejects a merchandise header with no usable item records before
# creating canonical transactions. Exercise that header-only audit case through the transaction
# service matrix instead of pretending the file importer can materialize it.
ALL = [scenario for scenario in scenarios.scenarios() if scenario.name != "error transaction has no item detail"]


@pytest.mark.parametrize("scenario", ALL, ids=[s.name for s in ALL])
def test_matrix_scenario_loaded_as_rtlog_matches_the_audit_rules_and_agent_investigates(scenario):
    expected = set(scenario.expect)

    async def go(db):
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
                    id="register-r1",
                    category="Register",
                    code="R1",
                    name="Register 1",
                    active=True,
                ),
                FoundationReference(
                    id="cashier-c1",
                    category="Cashier",
                    code="C1",
                    name="Cashier 1",
                    active=True,
                ),
            ]
        )
        for code in scenario.catalog or ():
            db.add(
                FoundationReference(
                    id=str(uuid.uuid4()), category="Item", code=code, name=code, active=True
                )
            )
        db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
        await db.flush()
        loaded = await ingest_pos_log(
            PosLogRequest(format="rtlog", delivery_id="d", content=rtlog_for(scenario)), db, USER
        )
        assert not loaded["problems"], loaded["problems"]
        await reconciliation.reconcile(db, "2026-10-01")
        await db.commit()
        rows = (await db.execute(select(DBException))).scalars().all()
        raised = {r.exception_type for r in rows} & scenarios.AUDIT_ERRORS
        assert raised == expected, (raised, expected)
        for case_id in {r.case_id for r in rows if r.exception_type in expected and r.case_id}:
            rec = await investigate_case(case_id, db, {"user": "finance", "role": "finance"})
            assert rec is not None
        if expected:
            events = {e.event_type for e in (await db.execute(select(AuditEvent))).scalars()}
            assert any("INVESTIGATION" in e for e in events), events

    run_with_db(go)
