"""FT-001 (documents/FUNCTIONAL_TESTS.md): POS control arrives before the POS sales file.

The store day must wait for POS Day Close, raise no missing-data case while waiting, and audit clean once the POS
file arrives. Before the fix, the Shopify cutoff alone closed the day and raised Incomplete Feed.
"""

import json
from pathlib import Path

from apps.ingest import auto_audit
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.service import ingest
from apps.store_days.readiness import readiness
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotalDefinition, Case, FoundationReference, StoreDay
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
STORE, DAY = "9753", "2026-12-06"
RTLOG = "RTLOG_9753_20261206.DAT"
FEEDS = "simple-9753-20261206-supporting-feeds.json"


def test_ft001_store_day_waits_for_pos_then_audits_clean(monkeypatch):
    from apps.agents import llm
    from integrations.ontology.ontology_integration import integration

    monkeypatch.setenv("NIMBUS_AGENT_INVESTIGATOR", "0")

    async def refresh_synthetic_release():
        return set()

    async def no_model_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)
    monkeypatch.setattr(llm, "narrate", no_model_narrative)
    feeds = json.loads((FIXTURES / FEEDS).read_text())

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                # A daily Shopify cutoff that passed long ago: on its own it would end the day.
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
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

        async def state():
            day = await day_of(db, STORE, DAY)
            view = (await readiness(db, [day]))[day.id]
            cases = (
                (
                    await db.execute(
                        select(Case).where(Case.store_id == STORE, Case.business_date == DAY)
                    )
                )
                .scalars()
                .all()
            )
            return day, view, [case for case in cases if case.status != "Closed"]

        # Steps 2 and 3: the POS control total arrives first. The day opens and waits for POS.
        await ingest(db, "POSControl", "ft001-control", feeds["POSControl"])
        await db.commit()
        await auto_audit.reconcile_store_scope(db, DAY, {STORE})
        day, view, open_cases = await state()
        assert day.status != "Closed"
        assert view["source_boundary"]["ready"] is False
        assert "Day Close" in view["source_boundary"]["detail"]
        assert open_cases == []

        # Step 4: ERP and Shopify arrive. The Shopify cutoff has passed, but the day still waits for POS.
        for system in ("ERP", "Shopify"):
            await ingest(db, system, f"ft001-{system}", feeds[system])
            await db.commit()
            await auto_audit.reconcile_store_scope(db, DAY, {STORE})
        day, view, open_cases = await state()
        assert day.status != "Closed"
        assert "Day Close" in view["source_boundary"]["detail"]
        assert open_cases == []

        # The POS file arrives with Day Close: the day closes and audits clean.
        loaded = await ingest_pos_log(
            PosLogRequest(
                format="rtlog", delivery_id="ft001-rtlog", content=(FIXTURES / RTLOG).read_text()
            ),
            db,
            {"user": "it", "role": "it"},
        )
        assert loaded["problems"] == []
        assert loaded["sales_and_returns"]["canonical_created"] == 3
        await auto_audit.reconcile_store_scope(db, DAY, {STORE})
        day, view, open_cases = await state()
        assert day.status == "Closed"
        assert view["ingest"]["state"] == "Complete", view["ingest"]
        assert view["ingest"]["day_close"]["state"] == "Received"
        assert view["audit"]["state"] == "Clean", view["audit"]
        assert view["audit"]["audited"] is True
        assert view["audit"]["overall_status"] == "Sales Audit Complete"
        assert open_cases == []

        # Step 5: store days stay independent. The next day was not opened from this past day's data.
        next_day = await db.scalar(
            select(StoreDay).where(
                StoreDay.store_id == STORE, StoreDay.business_date == "2026-12-07"
            )
        )
        assert next_day is None or next_day.status != "Closed"

    run_with_db(scenario)
