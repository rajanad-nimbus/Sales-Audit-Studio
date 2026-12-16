"""Generate the scale-clean fixtures: 10 stores, hundreds of balanced transactions each, zero audit findings.

Run from backend/:  .venv/bin/python ../fixtures/rtlog/scale-clean/generate.py
Writes RTLOG_<store>_<date>.DAT and <store>-supporting-feeds.json beside this file (deterministic: same output every run).

Why it audits clean: every sale is tax-correct (the stores are tax-exempt, so no tax lines) and tendered to the cent; every return names a real
earlier sale and never returns more than was sold; no discounts (so no reason codes are needed); every card tender has a
matching processor capture; the POS control and ERP posting agree with the log's net total. Physical stores have no
Shopify feed; the online stores (9901, 9902) are separate stores with Shopify orders only and no POS.
"""

import json
import os
import pathlib
import random
from decimal import Decimal

from apps.ingest.tests.test_rtlog import build

OUT = pathlib.Path(__file__).parent
STORES = [f"98{n:02d}" for n in range(1, 11)]  # physical stores: POS only
ONLINE_STORES = {"9901": 40, "9902": 65}  # Shopify stores, with their order count
DATE = os.environ.get(
    "SCALE_DATE", "20261206"
)  # a past business date: the audit skips today and later
DAY = f"{DATE[:4]}-{DATE[4:6]}-{DATE[6:]}"
ITEMS = {
    "QA-SHIRT": 100000,
    "QA-TEE": 60000,
    "QA-JACKET": 250000,
    "QA-JEANS": 90000,
    "QA-CAP": 25000,
}
# Tax-exempt stores. With tax, the installed totals cannot all balance: SLSTAXACCP is an "Accounted For" Over/Short
# total, so declaring tax unbalances Over/Short, while not declaring it trips NSA-TOTAL-OVERSHORT-SLSTAXACCO.
TENDER_MIX = ["cash", "cash", "card", "card", "split"]  # scenarios change how customers pay
RETURN_RATE = 0.15  # and how often a sale comes back
TAX = Decimal("0")
SALES_PER_STORE = {s: 300 + 40 * i for i, s in enumerate(STORES)}  # 300 .. 660 sales, plus returns


def tax_of(amount):
    """Tax in x10000 units, rounded to a whole cent (the parser rejects fractions of a cent)."""
    return int((Decimal(amount) * TAX / 100).quantize(Decimal("1"))) * 100


def sale(number, lines, tenders):
    def fill(b):
        b.head(transaction_number=number, cashier="QA01")
        for code, qty in lines:
            b.item(code, qty=str(qty * 10000), unit=str(ITEMS[code]))
            if TAX:  # IGTAX belongs to the item before it
                b.tax(amount=str(tax_of(ITEMS[code] * qty)), rate="130000")
        for group, type_id, amount in tenders:
            b.add("TTEND", group=group, type_id=type_id, sign="P", amount=str(amount))

    return fill


def returned(number, original, code, qty, group, type_id):
    def fill(b):
        b.head(
            transaction_number=number,
            cashier="QA01",
            type="RETURN",
            original_transaction_number=original,
            original_register="001",
        )
        b.item(code, qty=str(qty * 10000), unit=str(ITEMS[code]), sign="N")
        if TAX:
            b.tax(amount=str(tax_of(ITEMS[code] * qty)), rate="130000", sign="N")
        b.add(
            "TTEND",
            group=group,
            type_id=type_id,
            sign="N",
            amount=str(ITEMS[code] * qty + tax_of(ITEMS[code] * qty)),
        )

    return fill


def till_total(code, amount):
    """The cashier's declared count for one tender (CASHP, VISAP): what the till says it holds."""

    def fill(b):
        b.head(
            type="TOTAL",
            sub_type="CTILLT",
            transaction_number=0,
            cashier="QA01",
            reference_1=code,
            value_sign="P",
            value=str(amount),
        )

    return fill


def discounted(number, code, off):
    """A cash sale of one item with a promotion discount (the promotion code is the required reason)."""

    def fill(b):
        b.head(transaction_number=number, cashier="QA01")
        b.item(code, qty="10000", unit=str(ITEMS[code]))
        b.add(
            "IDISC",
            promotion="PROM1",
            discount_type="",
            quantity_sign="P",
            quantity="10000",
            unit_discount=str(off),
        )
        b.add("TTEND", group="CASH", type_id="1000", sign="P", amount=str(ITEMS[code] - off))

    return fill


def voided(number, keep, drop):
    """A cash sale where a second item was scanned and then voided, so only the first is paid for."""

    def fill(b):
        b.head(transaction_number=number, cashier="QA01")
        b.item(keep, qty="10000", unit=str(ITEMS[keep]))
        b.item(drop, qty="10000", unit=str(ITEMS[drop]))
        b.item(drop, qty="10000", unit=str(ITEMS[drop]), sign="N", status="V")
        b.add("TTEND", group="CASH", type_id="1000", sign="P", amount=str(ITEMS[keep]))

    return fill


def exchange(number, old, new):
    """An item brought back and another taken; the customer pays the difference in cash (two audited halves)."""

    def fill(b):
        b.head(transaction_number=number, cashier="QA01", type="EEXCH", sub_type="EEXCH")
        b.item(old, qty="10000", unit=str(ITEMS[old]), sign="N", status="R")
        b.item(new, qty="10000", unit=str(ITEMS[new]))
        b.add("TTEND", group="CASH", type_id="1000", sign="P", amount=str(ITEMS[new] - ITEMS[old]))

    return fill


def register_event(number, kind, amount=None, reason=""):
    """Till activity that is not a sale: OPEN, NOSALE, LOAN, PULL, PAIDIN, PAIDOU."""

    def fill(b):
        b.head(
            transaction_number=number, cashier="QA01", type=kind, sub_type=kind, reason_code=reason
        )
        if amount:
            b.add("TTEND", group="CASH", type_id="1000", sign="P", amount=str(amount))

    return fill


def day_close(b):
    b.head(type="DCLOSE", sub_type="DCLOSE", transaction_number=0, cashier="QA01")


def money(x10000):
    return str((Decimal(x10000) / 10000).quantize(Decimal("0.01")))


def make_store(store, rng, defect=None):
    """`defect(first_number)` may return ([fills], net_cash_effect): extra cash transactions that break one rule.

    `n` numbers every till transaction; `count` is what the POS control declares (sales, returns and the two
    halves of an exchange; register activity is not counted)."""
    txs, net, cards, n, count, returnable, tax_net, cash_moved = [], 0, [], 0, 0, [], 0, 0
    ref = lambda number: f"RTLOG-{store}-{DAY}-001-{number}"  # noqa: E731
    for _ in range(SALES_PER_STORE[store]):
        n += 1
        count += 1
        lines = [(rng.choice(list(ITEMS)), rng.randint(1, 3)) for _ in range(rng.randint(1, 3))]
        lines = list(
            {c: (c, q) for c, q in lines}.values()
        )  # one line per item keeps returns unambiguous
        total = sum(ITEMS[c] * q + tax_of(ITEMS[c] * q) for c, q in lines)
        kind = rng.choice(TENDER_MIX)
        if kind == "cash":
            tenders = [("CASH", "1000", total)]
        elif kind == "card":
            tenders = [("CCARD", "3000", total)]
        else:  # split: a round cash part, the rest on card
            part = min(total // 2 // 10000 * 10000, total - 1) or total // 2
            tenders = [("CASH", "1000", part), ("CCARD", "3000", total - part)]
        for group, _, amount in tenders:
            if group == "CCARD":
                cards.append((ref(n), amount, "Capture"))
        txs.append((sale(n, lines, tenders), None))
        net += total
        tax_net += sum(tax_of(ITEMS[c] * q) for c, q in lines)
        if kind != "split" and rng.random() < RETURN_RATE:
            returnable.append((n, lines[0], tenders[0][0], tenders[0][1]))
    for original, (code, _), group, type_id in returnable[: len(returnable) // 2]:
        n += 1
        count += 1
        txs.append((returned(n, original, code, 1, group, type_id), None))
        refund = ITEMS[code] + tax_of(ITEMS[code])
        net -= refund
        tax_net -= tax_of(ITEMS[code])
        if group == "CCARD":
            cards.append((ref(n), refund, "Refund"))
    items = list(ITEMS)
    volume = SALES_PER_STORE[store]
    for _ in range(volume // 20):  # promotion discounts
        n, count = n + 1, count + 1
        code, off = rng.choice(items), rng.choice([5000, 10000, 20000])
        txs.append((discounted(n, code, off), None))
        net += ITEMS[code] - off
    for _ in range(volume // 30):  # scanned then voided
        n, count = n + 1, count + 1
        keep, drop = rng.sample(items, 2)
        txs.append((voided(n, keep, drop), None))
        net += ITEMS[keep]
    for _ in range(volume // 30):  # exchanges: two audited halves, paid up in cash
        n, count = n + 1, count + 2
        old, new = sorted(rng.sample(items, 2), key=ITEMS.get)
        txs.append((exchange(n, old, new), None))
        net += ITEMS[new] - ITEMS[old]
    txs.append((register_event(n := n + 1, "OPEN"), None))
    for _ in range(4):
        txs.append((register_event(n := n + 1, "NOSALE"), None))
    for kind in ("LOAN", "LOAN", "PULL", "PULL"):  # cash moved to or from the safe: not till cash
        txs.append((register_event(n := n + 1, kind, rng.choice([500000, 1000000])), None))
    for _ in range(3):
        amount = rng.choice([200000, 300000])
        txs.append((register_event(n := n + 1, "PAIDIN", amount, "FLOAT"), None))
        cash_moved += amount
    for _ in range(3):
        amount = rng.choice([100000, 150000])
        txs.append((register_event(n := n + 1, "PAIDOU", amount, "SUPPLY"), None))
        cash_moved -= amount
    if defect:
        fills, tendered = defect(n + 1)  # transactions numbered from n + 1
        txs += [(fill, None) for fill in fills]
        n += len(fills)
        count += len(fills)
        net += tendered
    card_net = sum(a if kind == "Capture" else -a for _, a, kind in cards)
    declared = {
        "CASHP": net
        - card_net
        + cash_moved,  # paid-ins and paid-outs change cash; loans and pulls do not
        "VISAP": card_net,
    }  # the till declares exactly what it took
    txs += [(till_total(code, amount), None) for code, amount in declared.items()]
    txs.append((day_close, None))
    text = build(*txs)
    lines = text.split("\n")
    lines[0] = lines[0].replace("4241", store, 1)
    text = "\n".join(lines).replace("20140717", DATE)
    return text, net, count, cards


def online_feeds(store, orders, rng):
    """A Shopify store's day: card orders with matching processor captures, and its day total."""
    day = DAY
    records, captures, total = [], [], 0
    for n in range(1, orders + 1):
        lines = list(
            {c: (c, rng.randint(1, 2)) for c in rng.sample(list(ITEMS), rng.randint(1, 3))}.values()
        )
        amount = sum(ITEMS[c] * q for c, q in lines)
        reference = f"SCALE-{store}-{day}-ORDER-{n}"
        records.append(
            {
                "source_record_id": f"scale-{store}-{day}-order-{n}",
                "record_type": "Order",
                "event_time": f"{day}T{9 + n % 12:02d}:{n % 60:02d}:00Z",
                "store_id": store,
                "business_date": day,
                "amount": money(amount),
                "currency": "USD",
                "payment_reference": reference,
                "financial_status": "paid",
                "transaction_number": f"SC{store}-{n}",
                "tender_type": "Card",
                "lines": [
                    {"item_code": c, "quantity": str(q), "unit_price": money(ITEMS[c])}
                    for c, q in lines
                ],
                "tenders": [
                    {"tender_type": "Card", "amount": money(amount), "reference": reference}
                ],
            }
        )
        captures.append((reference, amount))
        total += amount
    from datetime import date

    from apps.ingest.shopify.day_totals import day_total_record

    # The connector's own day total (id prefix SHOPEOD), which is what opens and closes an online store's day
    records.append(
        day_total_record(store, date.fromisoformat(day), "USD", orders, Decimal(money(total)))
    )
    return {
        "Shopify": records,
        # Shopify owns its own payments: a processor capture here would have no POS sale to match
    }, total


def main(out=OUT, defects=None):
    for store in STORES:
        rng = random.Random(int(store))
        text, net, count, cards = make_store(store, rng, (defects or {}).get(store))
        (out / f"RTLOG_{store}_{DATE}.DAT").write_text(text)
        day = DAY
        feeds = {
            "POSControl": [
                {
                    "source_record_id": f"scale-{store}-{day}-pos-control",
                    "store_id": store,
                    "business_date": day,
                    "declared_count": count,
                    "declared_total": money(net),
                    "currency": "USD",
                }
            ],
            "ERP": [
                {
                    "source_record_id": f"scale-{store}-{day}-gl",
                    "record_type": "Posting",
                    "event_time": f"{day}T23:00:00Z",
                    "business_date": day,
                    "store_id": store,
                    "amount": money(net),
                    "currency": "USD",
                }
            ],
            "Processor": [
                {
                    "source_record_id": f"scale-{store}-{day}-capture-{i}",
                    "record_type": kind,
                    "event_time": f"{day}T10:15:00Z",
                    "store_id": store,
                    "business_date": day,
                    "payment_reference": ref,
                    "amount": money(amount),
                    "currency": "USD",
                }
                for i, (ref, amount, kind) in enumerate(cards)
            ],
        }
        (out / f"{store}-supporting-feeds.json").write_text(json.dumps(feeds, indent=1))
        print(store, "transactions", count, "net", money(net), "card tenders", len(cards))
    for store, orders in ONLINE_STORES.items():
        feeds, total = online_feeds(store, orders, random.Random(int(store)))
        (out / f"{store}-supporting-feeds.json").write_text(json.dumps(feeds, indent=1))
        print(store, "online orders", orders, "total", money(total))


if __name__ == "__main__":
    main()
