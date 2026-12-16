"""Ten stores, hundreds of transactions each: scale-clean audits clean; scale-failing flags exactly its injected defects."""

import json
import os
from pathlib import Path

import pytest
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.service import ingest
from apps.store_days import automation
from apps.store_days.readiness import readiness
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotalDefinition, Case, FoundationReference
from models import Exception as DBException
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
STORES = [f"98{n:02d}" for n in range(1, 11)]  # physical stores
ONLINE = ["9901", "9902"]  # Shopify stores: separate stores, no POS
REAL_RULES = bool(os.getenv("SCALE_REAL_RULES"))  # audit against Ontology Studio's approved release
DAY = "2026-12-06"
ITEMS = ("QA-SHIRT", "QA-TEE", "QA-JACKET", "QA-JEANS", "QA-CAP")


def audit_ten_stores(monkeypatch, directory, check):
    """Load one fixture directory into an empty database, run the store-day agent, then call check(db)."""
    DIR = FIXTURES / directory
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")

    async def no_release():
        return set()

    async def no_narrative(*_args, **_kwargs):
        return None

    real_rules = bool(
        os.getenv("SCALE_REAL_RULES")
    )  # opt in: audit against Ontology Studio's approved release
    if not real_rules:
        monkeypatch.setattr(integration, "refresh", no_release)
    monkeypatch.setattr(llm, "narrate", no_narrative)

    async def scenario(db):
        if real_rules:
            await integration.refresh()
            assert integration.last_error is None, integration.last_error
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
            ]
        )
        db.add_all(
            FoundationReference(
                id=f"store-{s}",
                category="Store",
                code=s,
                name=f"Store {s}",
                active=True,
                attributes={"area": 4500},
            )
            for s in STORES
        )
        db.add_all(
            FoundationReference(
                id=f"store-{s}",
                category="Store",
                code=s,
                name=f"Online store {s}",
                active=True,
                attributes={"online_store": True, "location_traits": ["online"]},
            )
            for s in ONLINE
        )
        db.add_all(
            FoundationReference(id=i, category="Item", code=i, name=i, active=True) for i in ITEMS
        )
        db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
        await db.flush()
        for store in STORES:
            text = (DIR / f"RTLOG_{store}_20261206.DAT").read_text()
            result = await ingest_pos_log(
                PosLogRequest(format="rtlog", delivery_id=store, content=text),
                db,
                {"user": "it", "role": "it"},
            )
            assert result["problems"] == [], (store, result["problems"][:3])
            feeds = json.loads((DIR / f"{store}-supporting-feeds.json").read_text())
            for system, records in feeds.items():
                await ingest(db, system, f"feed-{store}-{system}", records)
        for store in ONLINE:
            feeds = json.loads((DIR / f"{store}-supporting-feeds.json").read_text())
            for system, records in feeds.items():
                await ingest(db, system, f"feed-{store}-{system}", records)
        await reconciliation.reconcile(db, DAY)
        await db.commit()
        await automation.run_store_day_agent(db, DAY)
        await check(db)

    run_with_db(scenario)


def test_ten_stores_with_hundreds_of_transactions_all_audit_clean(monkeypatch):
    async def check(db):
        found = {}
        rows = await db.execute(
            select(Case.store_id, DBException.exception_type).join(
                DBException, DBException.case_id == Case.id
            )
        )
        for store, kind in rows:
            found.setdefault(store, set()).add(kind)
        for store in STORES + ONLINE:
            day = await day_of(db, store, DAY)
            view = (await readiness(db, [day]))[day.id]
            assert view["audit"]["state"] == "Clean", (store, view["audit"])
            assert view["audit"]["unexplained_variances"] == 0, store
            assert view["audit"]["missing_transactions"] == 0, store
        assert not found, found

    audit_ten_stores(monkeypatch, "scale-clean", check)


INJECTED = {
    # a short-paid sale also leaves the day's tenders off its control total
    "9803": {"TRAN_OUT_BAL", "BALANCING_VARIANCE"},
    "9805": {"TAX_MISMATCH"},
    "9807": {"RETURN_OVER_SOLD"},
    "9809": {"DISC_REASON_REQ"},
}

# DISC_REASON_REQ is configured as non-blocking: its case is raised but the day still reads Clean.
BLOCKING = set(INJECTED) - {"9809"}


def test_injected_defects_are_caught_and_clean_stores_stay_clean(monkeypatch):
    async def check(db):
        found = {}
        rows = await db.execute(
            select(Case.store_id, DBException.exception_type).join(
                DBException, DBException.case_id == Case.id
            )
        )
        for store, kind in rows:
            found.setdefault(store, set()).add(kind)
        assert found == INJECTED, found
        for store in STORES + ONLINE:
            day = await day_of(db, store, DAY)
            state = (await readiness(db, [day]))[day.id]["audit"]["state"]
            if (
                not REAL_RULES
            ):  # with the real release every physical store also carries NO_ORDERS_DAY
                assert (state == "Clean") == (store not in BLOCKING), (store, state)

    audit_ten_stores(monkeypatch, "scale-failing", check)


MIX = {
    "SALE",
    "RETURN",
    "EEXCH",
    "OPEN",
    "NOSALE",
    "LOAN",
    "PULL",
    "PAIDIN",
    "PAIDOU",
    "TOTAL",
    "DCLOSE",
}


def field(kind, name, line):
    """One named field of a fixed-width record, using the parser's own layout table."""
    from apps.ingest.pos_formats.rtlog import LAYOUTS

    start = 0
    for key, width in LAYOUTS[kind]:
        if key == name:
            return line[start : start + width].strip()
        start += width
    raise KeyError(name)


@pytest.mark.parametrize("directory", ["scale-clean", "scale-failing"])
def test_every_store_carries_the_full_register_mix(directory):
    for store in STORES:
        lines = (FIXTURES / directory / f"RTLOG_{store}_20261206.DAT").read_text().split("\n")
        kinds = {field("THEAD", "type", line) for line in lines if line.startswith("THEAD")}
        assert MIX <= kinds, (directory, store, MIX - kinds)
        discounts = [line for line in lines if line.startswith("IDISC")]
        assert discounts, (directory, store)
        if directory == "scale-clean":
            assert all(field("IDISC", "promotion", line) for line in discounts), store
