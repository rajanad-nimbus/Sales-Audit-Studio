"""One store day with many RTLOG scenarios that still audits clean."""

import json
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
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
CASES = [
    (
        "9754",
        "2026-11-20",
        "RTLOG_9754_20261120.DAT",
        "multi-scenario-supporting-feeds.json",
        ("QA-SHIRT", "QA-RETURN", "QA-OLD", "QA-NEW", "QA-SPLIT", "QA-MULTI-A", "QA-MULTI-B"),
    ),
    (
        "9755",
        "2026-11-21",
        "RTLOG_9755_20261121.DAT",
        "card-and-cash-supporting-feeds.json",
        (
            "QA-SHIRT",
            "QA-TEE",
            "QA-RETURN",
            "QA-OLD",
            "QA-NEW",
            "QA-JACKET",
            "QA-MULTI-A",
            "QA-MULTI-B",
        ),
    ),
]


@pytest.mark.parametrize("store,day_date,rtlog,feeds,items", CASES)
def test_multi_scenario_rtlog_store_day_audits_clean(
    monkeypatch, store, day_date, rtlog, feeds, items
):
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")

    async def refresh_synthetic_release():
        return set()

    async def no_model_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)
    monkeypatch.setattr(llm, "narrate", no_model_narrative)

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
                FoundationReference(
                    id="store",
                    category="Store",
                    code=store,
                    name="Store",
                    active=True,
                    attributes={"area": 4500},
                ),
            ]
        )
        db.add_all(
            FoundationReference(id=code, category="Item", code=code, name=code, active=True)
            for code in items
        )
        db.add_all(AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS)
        await db.flush()
        request = PosLogRequest(
            format="rtlog",
            delivery_id="multi",
            content=(FIXTURES / rtlog).read_text(),
        )
        first = await ingest_pos_log(request, db, {"user": "it", "role": "it"})
        assert first["problems"] == []
        assert first["sales_and_returns"]["canonical_created"] == 6
        assert first["register_events"]["created"] == 9
        for system, records in json.loads((FIXTURES / feeds).read_text()).items():
            await ingest(db, system, f"feed-{system}", records)
        await reconciliation.reconcile(db, day_date)
        await db.commit()
        result = await automation.run_store_day_agent(db, day_date)
        day = await day_of(db, store, day_date)
        view = (await readiness(db, [day]))[day.id]
        cases = (await db.execute(select(Case).where(Case.store_id == store))).scalars().all()
        assert result["closed"] == 1, (result, view)
        assert view["ingest"]["day_close"]["state"] == "Received"
        assert view["audit"]["state"] == "Clean", view["audit"]
        assert view["audit"]["unexplained_variances"] == 0
        assert view["audit"]["missing_transactions"] == 0
        assert not [case for case in cases if case.status != "Closed"]
        view = (await readiness(db, [day]))[day.id]
        assert view["audit"]["audited"] is True
        assert view["audit"]["overall_status"] == "Sales Audit Complete"

    run_with_db(scenario)
