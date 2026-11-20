"""FT-003 (documents/FUNCTIONAL_TESTS.md): cash paid out and paid in move the expected till cash.

The sales audit CASH total counts every cash tender except loans and pulls, so a paid out lowers the cash the
store is accountable for and a paid in raises it. A correct till must not show as short.
"""

from decimal import Decimal

import pytest
from apps.ingest.contracts import PosLogRequest
from apps.ingest.routes import ingest_pos_log
from apps.store_days.tests.test_functional_ft002 import FIXTURES, RTLOG, setup, totals
from apps.store_days.tests.test_store_day_agent import run_with_db


def rtlog_with_cash_movements(paid_out: int, paid_in: int) -> str:
    """The clean day ($80.00 of cash sales) plus a paid out and a paid in, in whole dollars."""
    lines = (FIXTURES / RTLOG).read_text().splitlines()
    body, ftail = lines[:-1], lines[-1]
    at = next(i for i, line in enumerate(body) if line[64:70] == "TOTAL ")
    head = next(line for line in body if line.startswith("THEAD"))
    tender = next(line for line in body if line.startswith("TTEND"))
    movements = []
    for number, kind, sign, dollars in ((4, "PAIDOU", "N", paid_out), (5, "PAIDIN", "P", paid_in)):
        movements += [
            head[:34]
            + f"{number:010d}"
            + head[44:64]
            + f"{kind}{kind}"
            + " " * 15
            + "MISC  "
            + head[97:],
            tender[:27] + sign + f"{dollars * 10000:020d}" + tender[48:],
            "TTAIL" + " " * 10 + f"{1:010d}",
        ]
    body[at:at] = movements
    till = 80 - paid_out + paid_in
    body = [line.replace(f"{800000:020d}", f"{till * 10000:020d}") for line in body]
    body = [line[:5] + f"{n:010d}" + line[15:] for n, line in enumerate(body, 1)]
    ftail = ftail[:5] + f"{len(body) + 1:010d}" + f"{len(body) - 1:010d}"
    return "\n".join([*body, ftail]) + "\n"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from integrations.ontology.ontology_integration import integration

    async def refresh_synthetic_release():
        return set()

    monkeypatch.setattr(integration, "refresh", refresh_synthetic_release)


def test_ft003_paid_out_and_paid_in_move_accountable_cash():
    async def scenario(db):
        await setup(db)
        loaded = await ingest_pos_log(
            PosLogRequest(
                format="rtlog", delivery_id="ft003", content=rtlog_with_cash_movements(15, 5)
            ),
            db,
            {"user": "it", "role": "it"},
        )
        assert loaded["problems"] == []

        result = await totals(db)
        assert result["CASH"] == Decimal("70.00")  # 80 - 15 paid out + 5 paid in
        assert result["CASHP"] == Decimal("70.00")
        assert result["CASHO"] == Decimal("0.00")
        # Sales are unchanged: a till movement is not a sale or a return.
        assert result["POS Net"] == Decimal("80.00")
        assert result["transactions"] == 3

    run_with_db(scenario)
