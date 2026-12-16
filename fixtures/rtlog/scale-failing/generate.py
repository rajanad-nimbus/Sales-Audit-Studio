"""Generate scale-failing: the scale-clean stores, but four of them carry one injected defect each.

Run from backend/:  PYTHONPATH=. .venv/bin/python ../fixtures/rtlog/scale-failing/generate.py
9803 TRAN_OUT_BAL, 9805 TAX_MISMATCH, 9807 RETURN_OVER_SOLD, 9809 DISC_REASON_REQ. The other six stay clean.
"""

import importlib.util
import pathlib

OUT = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("clean", OUT.parent / "scale-clean" / "generate.py")
clean = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clean)

ITEM = "QA-SHIRT"
UNIT = clean.ITEMS[ITEM]
TAX = clean.tax_of(UNIT)
GOOD = UNIT + TAX  # one shirt (the clean stores are tax-exempt)


def cash_sale(number, tender, tax=TAX, discount=None, qty=1, sign="P"):
    def fill(b, number=number):
        b.head(transaction_number=number, cashier="QA01")
        b.item(ITEM, qty=str(qty * 10000), unit=str(UNIT))
        if discount:
            b.add(
                "IDISC",
                promotion="",
                discount_type="",
                quantity_sign="P",
                quantity="10000",
                unit_discount=str(discount),
            )
        if tax:
            b.tax(amount=str(tax), rate="130000")
        b.add("TTEND", group="CASH", type_id="1000", sign="P", amount=str(tender))

    return fill


def short_tender(first):
    return [cash_sale(first, GOOD - 10000)], GOOD - 10000  # tender 1.00 short of the total


def wrong_tax(first):
    return [cash_sale(first, UNIT + 5000, tax=5000)], UNIT + 5000  # tax far below 13%


def discount_no_reason(first):
    return [
        cash_sale(first, GOOD - 10000, discount=10000)
    ], GOOD - 10000  # discount with no reason code


def over_return(first):
    def refund(b):
        b.head(
            transaction_number=first + 1,
            cashier="QA01",
            type="RETURN",
            original_transaction_number=first,
            original_register="001",
        )
        b.item(ITEM, qty="20000", unit=str(UNIT), sign="N")
        if TAX:
            b.tax(amount=str(TAX * 2), rate="130000", sign="N")
        b.add("TTEND", group="CASH", type_id="1000", sign="N", amount=str(GOOD * 2))

    return [cash_sale(first, GOOD), refund], GOOD - GOOD * 2  # sold one, returned two


DEFECTS = {"9803": short_tender, "9805": wrong_tax, "9807": over_return, "9809": discount_no_reason}

if __name__ == "__main__":
    clean.main(OUT, DEFECTS)
