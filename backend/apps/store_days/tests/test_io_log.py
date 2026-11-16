import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from apps.store_days import io_log


class Result:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class Database:
    def __init__(self, control_row):
        self.results = [Result([control_row]), Result([]), Result([])]

    async def execute(self, _statement):
        return self.results.pop(0)


def test_source_control_log_exposes_received_count_from_partial_manifest(monkeypatch):
    payload = {
        "store_id": "S1",
        "business_date": "2026-10-01",
        "declared_count": 100,
        "expected_count": 100,
        "received_count": 10,
        "poll_status": "PARTIAL",
        "declared_total": "10000.00",
        "currency": "USD",
    }
    db = Database(
        (
            "POSControl",
            "source-control-row-1",
            "delivery-1",
            "Processed",
            datetime(2026, 10, 1, 10, tzinfo=UTC),
            json.dumps(payload),
        )
    )
    monkeypatch.setattr(
        io_log, "get_day", AsyncMock(return_value=SimpleNamespace(id="day-1"))
    )
    monkeypatch.setattr(io_log.scope, "require_store", lambda _user, _store: None)

    async def scenario():
        return await io_log.store_day_io_log("S1", "2026-10-01", db, {"role": "analyst"})

    response = asyncio.run(scenario())

    assert response["controls"] == [
        {
            "source_system": "POS",
            "source_record_id": "source-control-row-1",
            "delivery_id": "delivery-1",
            "status": "Processed",
            "received_at": datetime(2026, 10, 1, 10, tzinfo=UTC),
            "record_count": 100,
            "received_count": 10,
            "feed_status": "PARTIAL",
            "amount": "10000.00",
            "currency": "USD",
            "refund_count": None,
            "refund_amount": None,
        }
    ]
