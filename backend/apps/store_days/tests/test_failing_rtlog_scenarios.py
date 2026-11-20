"""Failing RTLOG fixtures: load, audit-rule failure, then agent behaviour; plus the scenario index."""

import json
from pathlib import Path

import pytest
from apps.cases.workflows import investigate_case
from apps.ingest import reconciliation, scenarios
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.store_days import automation
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditEvent, AuditTotalDefinition, CanonicalTransaction, Case, FoundationReference
from models import Exception as DBException
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
USER = {"user": "it", "role": "it"}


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


async def load(db, store, name):
    db.add_all(
        [
            SourceSetting(source_system="POS", require_day_close=True),
            FoundationReference(
                id="store",
                category="Store",
                code=store,
                name="S",
                active=True,
                attributes={"area": 4500},
            ),
            FoundationReference(
                id="item", category="Item", code="QA-CLEAN-SHIRT", name="Shirt", active=True
            ),
        ]
    )
    db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
    await db.flush()
    request = PosLogRequest(format="rtlog", delivery_id="d1", content=(FIXTURES / name).read_text())
    return await ingest_pos_log(request, db, USER)


def test_unknown_sku_rtlog_fails_the_audit_rule_and_the_agent_investigates():
    async def scenario(db):
        await load(db, "9760", "RTLOG_9760_20261119.DAT")
        await reconciliation.reconcile(db, "2026-11-19")
        await db.commit()
        errors = (await db.execute(select(DBException))).scalars().all()
        assert "SKU_NOT_FOUND" in {e.exception_type for e in errors}, [
            e.exception_type for e in errors
        ]
        cases = (await db.execute(select(Case).where(Case.store_id == "9760"))).scalars().all()
        assert cases, "audit failure should open a case"
        rec = await investigate_case(cases[0].id, db, {"user": "finance", "role": "finance"})
        assert rec is not None
        events = (await db.execute(select(AuditEvent))).scalars().all()
        assert any("INVESTIGATION" in e.event_type for e in events)

    run_with_db(scenario)


def test_identical_repeated_sale_is_collapsed_at_ingest_and_the_day_audits_clean():
    """Identical repeats are replays; DUPLICATE_SALES needs differing payment references (see test_duplicate_resolution)."""

    async def scenario(db):
        loaded = await load(db, "9761", "RTLOG_9761_20261118.DAT")
        assert loaded["sales_and_returns"]["received"] == 2
        assert loaded["sales_and_returns"]["duplicates_skipped"] == 1
        assert loaded["sales_and_returns"]["canonical_created"] == 1
        await reconciliation.reconcile(db, "2026-11-18")
        await db.commit()
        cases = (await db.execute(select(Case).where(Case.store_id == "9761"))).scalars().all()
        assert "DUPLICATE_SALES" not in {c.case_type for c in cases}
        await automation.run_store_day_agent(db, "2026-11-18")
        txns = (
            (
                await db.execute(
                    select(CanonicalTransaction).where(CanonicalTransaction.store_id == "9761")
                )
            )
            .scalars()
            .all()
        )
        assert len(txns) == 1
        assert await day_of(db, "9761", "2026-11-18") is not None

    run_with_db(scenario)


def test_scenario_store_index_matches_the_scenario_generator():
    index = json.loads((FIXTURES / "scenario-store-index.json").read_text())
    expected = {s.name: sorted(s.expect) for s in scenarios.scenarios()}
    foundation = json.loads(
        (Path(__file__).resolve().parents[3] / "apps" / "development" / "demo_foundation.json").read_text()
    )
    indexed_stores = {
        row["store"]: f"Scenario {row['scenario']}"
        for row in index
        if "STORE_NOT_FOUND" not in row["expected_findings"]
    }
    unconfigured_store_scenarios = [
        row for row in index if "STORE_NOT_FOUND" in row["expected_findings"]
    ]
    foundation_stores = {
        row["code"]: row["name"]
        for row in foundation
        if row.get("category") == "Store" and row.get("code", "").startswith("MX")
    }
    unknown = [r["scenario"] for r in index if r["scenario"] not in expected]
    missing = sorted(set(expected) - {r["scenario"] for r in index})
    mismatched = [
        r["scenario"]
        for r in index
        if r["scenario"] in expected and sorted(r["expected_findings"]) != expected[r["scenario"]]
    ]
    assert len(index) == len(expected) and not unknown and not missing and not mismatched, (
        unknown,
        missing,
        mismatched,
    )
    assert indexed_stores == foundation_stores
    assert all(row["store"] not in foundation_stores for row in unconfigured_store_scenarios)
