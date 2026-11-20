"""Oracle export behaviour, FT-036 to FT-040 (documents/FUNCTIONAL_TESTS.md).

sales audit exports only audited store days: every error corrected or overridden. What it sends downstream must match
the audited sales, once, and a post-voided sale must not be in it.
"""

import pytest
from apps.exports.models import ExportDestination, ExportItem
from apps.exports.rms_posu import build_rms_posu
from apps.ingest.auto_audit import reconcile_store_scope
from apps.store_days.tests.test_functional_ft002 import (
    DAY,
    FIXTURES,
    RTLOG,
    STORE,
    rtlog_with_post_void,
    setup,
)
from apps.store_days.tests.test_functional_sales_audit_import import edit_sale_two, load
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db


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


async def audited(db, content: str):
    await setup(db)
    destination = ExportDestination(
        id="rms", name="RMS", kind="file", format="flat", config={"target_application": "RMS"}
    )
    db.add(destination)
    await db.commit()
    await load(db, content)
    await reconcile_store_scope(db, DAY, {STORE})
    return destination


def summary(records) -> dict:
    return {
        (r["item"], r["transaction_type"]): (float(r["quantity"]), float(r["sales_value"]))
        for r in records
    }


def test_ft036_audited_day_is_exported_as_item_totals():
    async def scenario(db):
        destination = await audited(db, (FIXTURES / RTLOG).read_text())
        assert (await day_of(db, STORE, DAY)).status == "Closed"
        records, items, _, _ = await build_rms_posu(db, destination)
        assert summary(records) == {
            ("QA-SHIRT", "S"): (1.0, 20.0),
            ("QA-TEE", "S"): (2.0, 20.0),
            ("QA-JACKET", "S"): (1.0, 50.0),
            ("QA-TEE", "R"): (1.0, 10.0),
        }
        assert len(items) == 4

    run_with_db(scenario)


def test_ft037_day_with_an_unresolved_error_is_not_exported():
    async def scenario(db):
        destination = await audited(
            db, edit_sale_two(lambda line: line.replace("QA-JACKET", "QA-NOITEM"))
        )
        records, items, _, _ = await build_rms_posu(db, destination)
        assert (records, items) == ([], [])

    run_with_db(scenario)


def test_ft038_delivered_day_is_not_exported_again():
    async def scenario(db):
        destination = await audited(db, (FIXTURES / RTLOG).read_text())
        _, items, _, _ = await build_rms_posu(db, destination)
        for n, (line_id, version, meta) in enumerate(items):
            db.add(
                ExportItem(
                    id=f"item-{n}",
                    batch_id="b",
                    destination_id=destination.id,
                    dataset="rms_posu",
                    object_id=line_id,
                    object_version=version,
                    state="Delivered",
                    **meta,
                )
            )
        await db.flush()
        records, items, _, _ = await build_rms_posu(db, destination)
        assert (records, items) == ([], [])

    run_with_db(scenario)


def test_ft039_post_voided_sale_is_left_out_of_the_export():
    async def scenario(db):
        destination = await audited(db, rtlog_with_post_void(2))
        records, _, _, _ = await build_rms_posu(db, destination)
        assert ("QA-JACKET", "S") not in summary(records)
        assert summary(records)[("QA-SHIRT", "S")] == (1.0, 20.0)

    run_with_db(scenario)


def test_ft040_late_transaction_makes_an_audited_day_need_retotalling():
    from apps.store_days.closures import (
        ClosureRequestBody,
        ReopenRequest,
        close_store_day,
        reopen_store_day,
        request_store_day_closure,
    )
    from apps.store_days.readiness import readiness
    from apps.store_days.routes import retotal_store_day
    from apps.store_days.tests.test_functional_sales_audit_import import blocks, numbered, rtlog

    async def scenario(db):
        destination = await audited(db, (FIXTURES / RTLOG).read_text())
        _, t, _ = blocks()
        late = numbered(t[1], 4)  # a second $50.00 jacket sale, found after the day was audited
        await load(db, rtlog([*t[:3], late, *t[3:]]), "late")
        day = await day_of(db, STORE, DAY)
        view = (await readiness(db, [day]))[day.id]
        assert day.totals_stale is True
        assert view["audit"]["audit_status"] == "Re-Totalling/Auditing Required"
        assert view["audit"]["audited"] is False
        # Sales audit exports only audited days, so nothing goes out until the day is re-totaled.
        assert await build_rms_posu(db, destination) == ([], [], None, None)

        # Finance reopens the day, re-totals it, and a second person approves the close.
        finance = {"user": "finance", "role": "finance"}
        await reopen_store_day(
            STORE, DAY, ReopenRequest(rationale="Late sale found"), db=db, user=finance
        )
        await retotal_store_day(STORE, DAY, db=db, user=finance)
        await reconcile_store_scope(db, DAY, {STORE})
        await request_store_day_closure(
            STORE, DAY, ClosureRequestBody(evidence_basis="Late sale included"), db,
            {"user": "it", "role": "it"},
        )
        await close_store_day(STORE, DAY, db, finance)
        await reconcile_store_scope(db, DAY, {STORE})  # source reconciliation follows the close
        records, _, _, _ = await build_rms_posu(db, destination)
        assert summary(records)[("QA-JACKET", "S")] == (2.0, 100.0)

    run_with_db(scenario)
