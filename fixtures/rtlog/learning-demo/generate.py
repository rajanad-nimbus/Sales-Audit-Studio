"""Generate the learning-demo RTLOG files: repeated audit failures at stores 9753-9755.

Run from backend/:  .venv/bin/python ../fixtures/rtlog/learning-demo/generate.py
Item QA-SHIRT and stores 9753-9755 must exist. Each file is one store day with one failing sale (or sale and return).
"""

import os
import pathlib

from apps.ingest.tests.test_rtlog import build
from apps.store_days.tests.test_rtlog_audit_failures import returned, sale

OUT = pathlib.Path(__file__).parent
STORES = ["9753", "9754", "9755"]
# Business dates must be in the past: the audit skips store days that are today or later.
DATES = os.environ.get("DEMO_DATES", "20261201,20261202,20261203,20261204,20261205,20261206,20261207").split(",")
KINDS = set(os.environ.get("DEMO_KINDS", "TRAN_OUT_BAL,TAX_MISMATCH,DISC_REASON_REQ,RETURN_OVER_SOLD").split(","))
ITEM = "QA-SHIRT"


def short(unit, shortage):
    """A small sale (unit x 1.13 with tax) paid `shortage` short. Amounts are x10000, as in RTLOG.

    The case amount is the whole transaction total, so small transactions keep the cases small."""
    tax = round(unit * 0.13)
    return [(sale(1, code=ITEM, unit=str(unit), tax=str(tax), tender=str(unit + tax - shortage)), None)]


SMALL = [(20000, 5000), (30000, 10000), (40000, 5000), (50000, 10000)]


PLAN = (
    [("TRAN_OUT_BAL", f"short{i}", short(*SMALL[i % 4])) for i in range(12)]
    + [("TAX_MISMATCH", "tax", [(sale(1, code=ITEM, tax="5000"), None)])] * 4
    + [("DISC_REASON_REQ", "disc", [(sale(1, code=ITEM, discount="10000", tender="90000", tax=None), None)])] * 3
    + [("RETURN_OVER_SOLD", "overreturn", [(sale(1, code=ITEM), None), (returned(2, 1, qty="20000"), None)])] * 2
)


def day_close(b):
    b.head(type="DCLOSE", sub_type="DCLOSE", transaction_number=0, cashier="QA01")


def main():
    slots = [(s, d) for d in DATES for s in STORES]
    plan = [p for p in PLAN if p[0] in KINDS]
    for (kind, label, txs), (store, date) in zip(plan, slots, strict=False):
        text = build(*txs, (day_close, None))
        lines = text.split("\n")
        lines[0] = lines[0].replace("4241", store, 1)
        text = "\n".join(lines).replace("20140717", date)
        # the generated sales name SHIRT-style codes by argument; QA-SHIRT is passed explicitly
        (OUT / f"RTLOG_{store}_{date}_{kind}_{label}.DAT").write_text(text)
    print(len(plan), "files written to", OUT)


if __name__ == "__main__":
    main()
