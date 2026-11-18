"""Workbook RTLOG fixtures: load each file, replay it, retotal, and compare the documented checkpoints."""

from decimal import Decimal
from pathlib import Path

import pytest
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.routes import ingest_pos_log
from apps.store_days import automation
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotal, AuditTotalDefinition, FoundationReference
from sqlalchemy import select

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "rtlog"
# store, date, file, area, canonical transactions, register events, checkpoints (README "Expected checkpoints")
CASES = [
    (
        "9751",
        "2026-11-17",
        "RTLOG_9751_20261117.DAT",
        2500,
        8,
        11,
        {
            "CASHTOTAL": "23",
            "CASHTOTALP": "26",
            "CASHTOTALO": "-3",
            "VISAO": "-1",
            "SLSCLBSI": "11",
            "SLSTAXACC": "1",
            "SLSTXAMZN": "1",
            "SLSTXEBAY": "1",
        },
    ),
    (
        "9751",
        "2026-11-18",
        "RTLOG_9751_20261118.DAT",
        2500,
        18,
        57,
        {
            "CASH": "22",
            "CHECK": "24",
            "CASHTOTAL": "46",
            "CASHTOTALP": "16",
            "CASHTOTALO": "30",
            "VISA": "15",
            "GIFTCRDU": "9",
        },
    ),
    (
        "9751",
        "2026-11-19",
        "RTLOG_9751_20261119.DAT",
        2500,
        40,
        0,
        {
            "SLSCLBSI": "19",
            "REMSLSBSI": "12",
            "GFTCRDSL": "23",
            "VIRTGCSL": "13",
            "MCRISSUE": "-4",
            "GIFTCRDU": "-4",
            "GCSLTTL": "27",
            "MCRCASHED": "23",
            "CRTSYSTPRE": "1",
        },
    ),
    (
        "9752",
        "2026-11-19",
        "RTLOG_9752_20261119.DAT",
        3500,
        35,
        0,
        {"SLSCLOUT": "17", "REMSLSOUT": "12", "POSTAGEXP": "1"},
    ),
]


@pytest.mark.parametrize("store,day_date,name,area,txns,events,checkpoints", CASES)
def test_workbook_rtlog_loads_replays_and_meets_checkpoints(
    store, day_date, name, area, txns, events, checkpoints
):
    async def scenario(db):
        db.add(
            FoundationReference(
                id="store",
                category="Store",
                code=store,
                name="Store",
                active=True,
                attributes={"area": area},
            )
        )
        db.add_all(AuditTotalDefinition(**d, revision=1) for d in CLIENT_TOTALS)
        await db.flush()
        request = PosLogRequest(
            format="rtlog", delivery_id="first", content=(FIXTURES / name).read_text()
        )
        user = {"user": "it", "role": "it"}
        first = await ingest_pos_log(request, db, user)
        replay = await ingest_pos_log(
            request.model_copy(update={"delivery_id": "replay"}), db, user
        )
        assert first["sales_and_returns"]["canonical_created"] == txns
        assert first["register_events"]["created"] == events
        assert replay["sales_and_returns"]["canonical_created"] == 0
        assert replay["register_events"]["created"] == 0
        await reconciliation.reconcile(db, day_date)
        await db.commit()
        await automation.run_store_day_agent(db, day_date)
        day = await day_of(db, store, day_date)
        rows = (
            (
                await db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                        AuditTotal.level == "Store",
                    )
                )
            )
            .scalars()
            .all()
        )
        actual = {r.total_name.removeprefix("Configured: "): r.calculated_amount for r in rows}
        wrong = {
            k: (str(actual.get(k)), v)
            for k, v in checkpoints.items()
            if actual.get(k) is None or actual[k] != Decimal(v)
        }
        assert not wrong, f"(actual, expected): {wrong}"

    run_with_db(scenario)
