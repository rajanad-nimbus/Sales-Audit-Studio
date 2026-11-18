"""FT-002 (documents/FUNCTIONAL_TESTS.md): a post-voided sale must not count.

Oracle ReSA cancels the original of a PVOID: the voided sale stays on file as evidence but drops out of
sales, tender and cash totals. The POS declares the cash actually in the till, without the voided sale.
"""

from decimal import Decimal
from pathlib import Path

import pytest
from apps.ingest.auto_audit import reconcile_store_scope
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.store_days.tests.test_store_day_agent import run_with_db
from apps.totals.calculation import calculate_store_day, effective_definitions
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotalDefinition, CanonicalTransaction, Case, FoundationReference
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
STORE, DAY = "9753", "2026-12-06"
RTLOG = "RTLOG_9753_20261206.DAT"


def rtlog_with_post_void(original_number: int) -> str:
    """The clean three-transaction day, plus a PVOID of one of its transactions."""
    lines = (FIXTURES / RTLOG).read_text().splitlines()
    body, ftail = lines[:-1], lines[-1]
    at = next(i for i, line in enumerate(body) if " TOTAL " in f" {line[64:70]} ")
    head = next(line for line in body if line.startswith("THEAD"))
    void_head = (
        head[:34]
        + f"{4:010d}"
        + head[44:64]
        + "PVOID PVOID "
        + f"{original_number:010d}"
        + head[86:]
    )
    body[at:at] = [void_head, "TTAIL" + " " * 10 + "0" * 10]
    # The till holds $80.00 less the voided $50.00.
    body = [line.replace(f"{800000:020d}", f"{300000:020d}") for line in body]
    body = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(body, 1)]
    ftail = ftail[:5] + f"{len(body) + 1:010d}" + f"{len(body) - 1:010d}"
    return "\n".join([*body, ftail]) + "\n"


async def setup(db):
    db.add_all(
        [
            SourceSetting(source_system="POS", require_day_close=True),
            FoundationReference(
                id="store",
                category="Store",
                code=STORE,
                name="Store",
                active=True,
                attributes={"area": 4500},
            ),
            *(
                FoundationReference(id=code, category="Item", code=code, name=code, active=True)
                for code in ("QA-SHIRT", "QA-TEE", "QA-JACKET")
            ),
            *(AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS),
        ]
    )
    await db.commit()


async def totals(db) -> dict[str, Decimal]:
    definitions = await effective_definitions(db, DAY, STORE)
    result = await calculate_store_day(db, STORE, DAY, definitions)
    named = {
        definition.name: sum(result.configured_totals.get(definition.id, {}).values(), Decimal(0))
        for definition in definitions
    }
    named["POS Net"] = result.source_totals[("POS Net", "Store", None)]
    named["transactions"] = Decimal(result.transaction_count)
    return named


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    async def refresh_synthetic_release():
        return set()

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)


def test_ft002_post_voided_sale_drops_out_of_totals():
    async def scenario(db):
        await setup(db)
        loaded = await ingest_pos_log(
            PosLogRequest(format="rtlog", delivery_id="ft002", content=rtlog_with_post_void(2)),
            db,
            {"user": "it", "role": "it"},
        )
        assert loaded["problems"] == []
        # The voided sale stays on file as evidence.
        assert len((await db.scalars(select(CanonicalTransaction))).all()) == 3

        result = await totals(db)
        assert result["transactions"] == 2
        assert result["POS Net"] == Decimal("30.00")  # 40 sale - 10 return
        assert result["CASH"] == Decimal("30.00")
        assert result["CASHP"] == Decimal("30.00")

        await reconcile_store_scope(db, DAY, {STORE})
        cases = (await db.scalars(select(Case).where(Case.status != "Closed"))).all()
        assert "VOID_NO_ORIG" not in {case.case_type for case in cases}
        voided = await db.scalar(
            select(CanonicalTransaction).where(CanonicalTransaction.transaction_number == "2")
        )
        assert voided.reconciliation_status == "Unmatched"  # on file, never audited

    run_with_db(scenario)
