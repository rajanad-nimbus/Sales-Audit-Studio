"""RTLOG parsing into the standard POS log, then ingest."""

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from apps.ingest import reconciliation, service
from apps.ingest.pos_formats import rtlog, standard
from models import Base, CanonicalTransaction
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

SAMPLES = sorted((Path(__file__).resolve().parents[4] / "TLOG").glob("RTLOG_*.DAT"))
NUMERIC = {
    "line_id", "transaction_number", "original_transaction_number", "quantity", "unit_retail",
    "original_unit_retail", "unit_discount", "amount", "rate", "record_count", "value", "department",
    "class", "subclass", "reference",
}  # fmt: skip


def num(value, width) -> str:
    return str(value).rjust(width, "0")


def render(kind: str, **values) -> str:
    """One fixed-width record built from the layout table: numbers right-aligned with zeros, text left-aligned."""
    out = []
    for name, width in rtlog.LAYOUTS[kind]:
        value = values.get(name, "")
        if name == "descriptor":
            value = kind
        out.append(
            num(value, width) if name in NUMERIC and value != "" else str(value).ljust(width)
        )
    return "".join(out)


class Builder:
    """Assembles a file with correct line ids and trailer counts, unless told otherwise."""

    def __init__(self):
        self.lines, self.bad_tail = [], {}

    def add(self, kind, **values):
        self.lines.append((kind, values))

    def head(self, **values):
        self.add(
            "THEAD",
            **{
                "register": "001",
                "event_time": "20140717101500",
                "type": "SALE",
                "sub_type": "SALE",
                **values,
            },
        )

    def item(self, code="SKU1", qty="10000", unit="100000", sign="P", status="S", **values):
        self.add(
            "TITEM",
            status=status,
            item_type="ITEM",
            item=code,
            quantity=qty,
            quantity_sign=sign,
            unit_retail=unit,
            taxable="Y",
            **values,
        )

    def tax(self, amount="5250", rate="52500", sign="P"):
        self.add("IGTAX", tax_code="DSTRCT", rate=rate, amount_sign=sign, amount=amount)

    def tender(self, group="CASH", amount="105250", sign="P", **values):
        self.add("TTEND", group=group, type_id="1000", sign=sign, amount=amount, **values)


def build(*transactions) -> str:
    """Each transaction is a function filling a Builder; trailers are added with true counts."""
    lines = [
        render(
            "FHEAD",
            line_id=1,
            file_type="RTLG",
            created_at="20150507064837",
            business_date="20140717",
            location="4241",
            reference="V.14.0",
            origin_system="POS",
        )
    ]
    line_id = 1
    for fill, tail_override in transactions:
        b = Builder()
        fill(b)
        count = len(b.lines) - 1
        for kind, values in b.lines:
            line_id += 1
            lines.append(render(kind, line_id=line_id, **values))
        line_id += 1
        lines.append(
            render(
                "TTAIL",
                line_id=line_id,
                record_count=count if tail_override is None else tail_override,
            )
        )
    lines.append(render("FTAIL", line_id=line_id + 1, record_count=len(lines) - 1))
    return "\n".join(lines)


def sale(b):
    b.head(transaction_number=7, cashier="C9")
    b.item("SHIRT", qty="20000", unit="100000")  # 2 x 10.00
    b.tax(amount="10500", rate="52500")  # 1.05 at 5.25%
    b.tender(amount="210500")  # 21.05


def run(text: str):
    return rtlog.parse_rtlog(text)


def test_a_sale_becomes_a_standard_transaction_with_tax_and_tender():
    log = run(build((sale, None)))
    assert (log.store_id, log.business_date, log.origin_system, log.problems) == (
        "4241",
        "2014-07-17",
        "POS",
        [],
    )
    [tx] = log.transactions
    assert (tx["type"], tx["transaction_number"], tx["register_id"], tx["cashier_id"]) == (
        "sale",
        "7",
        "001",
        "C9",
    )
    [line] = tx["lines"]
    assert (line["item_code"], line["quantity"], line["unit_price"]) == ("SHIRT", "2", "10")
    assert (line["tax_code"], line["tax_rate"], line["tax_amount"]) == ("DSTRCT", "0.0525", "1.05")
    assert tx["tenders"][0]["tender_type"] == "Cash" and tx["tenders"][0]["amount"] == "21.05"
    assert standard.net_amount(tx) == Decimal("21.05")


def test_workstation_prefix_is_preserved_only_when_oracle_option_is_enabled():
    text = build((lambda b: (b.head(transaction_number=1230000042), b.item()), None))
    assert run(text).transactions[0]["transaction_number"] == "1230000042"
    parsed = rtlog.parse_rtlog(text, workstation_transaction_number=True)
    assert parsed.transactions[0]["transaction_number"] == "1230000042"


def test_workstation_prefixed_number_must_use_ten_digit_rtlog_field():
    text = build((lambda b: (b.head(transaction_number="12A0000042"), b.item()), None))
    with pytest.raises(ValueError, match="must contain 10 digits"):
        rtlog.parse_rtlog(text, workstation_transaction_number=True)


@pytest.mark.parametrize(
    "transaction_code",
    (
        "OPEN",
        "CLOSE",
        "COND",
        "DCLOSE",
        "LOAN",
        "METER",
        "NOSALE",
        "PAIDIN",
        "PAIDOU",
        "PULL",
        "PUMPT",
        "PVOID",
        "REFUND",
        "RETURN",
        "SALE",
        "TANKDP",
        "TOTAL",
        "EEXCH",
        "VOID",
    ),
)
def test_every_sales_audit_1501_transaction_type_is_recognized(transaction_code):
    def transaction(builder):
        builder.head(transaction_number=1, type=transaction_code, sub_type=transaction_code)

    log = run(build((transaction, None)))

    assert log.problems == []
    assert log.transactions[0]["rtlog_type"] == transaction_code
    assert log.transactions[0]["type"] == rtlog.TYPES[transaction_code]


def test_the_standard_sale_maps_to_a_pos_ingest_record():
    [tx] = run(build((sale, None))).transactions
    record = standard.ingest_record(tx, "USD")
    assert (record["record_type"], record["amount"], record["store_id"], record["register_id"]) == (
        "Sale",
        "21.05",
        "4241",
        "001",
    )
    assert record["lines"][0]["gross_amount"] == "20" and record["lines"][0]["tax_amount"] == "1.05"
    assert record["tenders"] == [
        {
            "tender_type": "Cash",
            "client_tender_code": "CASH",
            "amount": "21.05",
            "reference": None,
            "authorization": None,
            "source_attributes": {"tender_group": "CASH", "tender_type_id": "1000"},
        }
    ]


def test_rms_merchandise_attributes_survive_standard_record_mapping():
    def classified_sale(builder):
        builder.head(transaction_number=7)
        builder.item(
            "SKU7",
            department="0042",
            **{"class": "0012", "subclass": "0003", "selling_unit": "EA", "drop_ship": "N"},
        )
        builder.tax()
        builder.tender()

    [transaction] = run(build((classified_sale, None))).transactions
    [line] = standard.ingest_record(transaction, "USD")["lines"]

    assert {
        key: line["source_attributes"][key]
        for key in ("department", "class", "subclass", "selling_unit", "drop_ship", "item_type")
    } == {
        "department": "0042",
        "class": "0012",
        "subclass": "0003",
        "selling_unit": "EA",
        "drop_ship": "N",
        "item_type": "ITEM",
    }


def test_change_comes_off_the_tender_that_was_overpaid():
    def paid_with_check(b):
        b.head(transaction_number=1)
        b.item("A", unit="100000")
        b.tax(amount="5250")
        b.tender("CHECK", amount="200000")  # 20.00 handed over
        b.tender("CASH", amount="94750", sign="N")  # 9.475 of change

    [tx] = run(build((paid_with_check, None))).transactions
    record = standard.ingest_record(tx, "USD")
    assert [(t["tender_type"], t["amount"]) for t in record["tenders"]] == [("Other", "10.525")]


def test_a_return_maps_to_positive_amounts_on_a_return_record():
    def returned(b):
        b.head(transaction_number=2, type="RETURN", sub_type="RETURN", reason_code="DEFECT")
        b.item("A", sign="N", status="R", unit="100000")
        b.tax(amount="5250", sign="N")
        b.tender(amount="105250", sign="N")

    [tx] = run(build((returned, None))).transactions
    record = standard.ingest_record(tx, "USD")
    assert (record["record_type"], record["amount"], record["return_reason"]) == (
        "Return",
        "10.525",
        "DEFECT",
    )
    assert record["tenders"][0]["amount"] == "10.525"


def test_a_scanned_then_voided_line_nets_out_of_the_sale():
    def with_void(b):
        b.head(transaction_number=3)
        b.item("A", unit="100000")
        b.tax(amount="5250")
        b.item("B", unit="50000")
        b.tax(amount="2625")
        b.item("B", sign="N", status="V", unit="50000")
        b.tax(amount="2625", sign="N")
        b.tender(amount="105250")

    [tx] = run(build((with_void, None))).transactions
    record = standard.ingest_record(tx, "USD")
    assert [x["item_code"] for x in record["lines"]] == ["A"] and record["amount"] == "10.525"


def test_item_with_status_but_no_product_code_remains_an_explicit_missing_code():
    def status_only_line(b):
        b.head(transaction_number=8)
        b.item("", status="X")
        b.tender(amount="100000")

    [tx] = run(build((status_only_line, None))).transactions
    [line] = tx["lines"]
    record = standard.ingest_record(tx, "USD")

    assert line["item_code"] == ""
    assert line["source_attributes"]["item_status_code"] == "X"
    assert record["lines"][0]["item_code"] == ""
    assert record["lines"][0]["source_attributes"]["item_status_code"] == "X"


def exchange_log(returned_unit, sold_unit, tender_sign, tender_amount):
    """A return of one item that also sells another, paid or refunded by a single cash tender."""

    def exchange(b):
        b.head(transaction_number=4, type="RETURN", sub_type="RETURN")
        b.item("OLD", sign="N", status="R", unit=returned_unit)
        b.item("NEW", unit=sold_unit)
        if tender_amount:
            b.tender(amount=tender_amount, sign=tender_sign)

    return run(build((exchange, None)))


def exchange_summary(log):
    records = standard.ingest_records(log)[0]
    return {
        r["record_type"]: (r["amount"], [(t["tender_type"], t["amount"]) for t in r["tenders"]])
        for r in records
    }


def test_an_even_exchange_is_a_return_and_a_sale_settled_by_store_credit():
    log = exchange_log("100000", "100000", "P", "")
    assert exchange_summary(log) == {
        "Return": ("10", [("StoreCredit", "10")]),
        "Sale": ("10", [("StoreCredit", "10")]),
    }


def test_an_exchange_where_the_customer_pays_more_takes_the_difference_in_cash():
    log = exchange_log("100000", "150000", "P", "50000")  # 10.00 returned, 15.00 bought, 5.00 paid
    assert exchange_summary(log) == {
        "Return": ("10", [("StoreCredit", "10")]),
        "Sale": ("15", [("StoreCredit", "10"), ("Cash", "5")]),
    }


def test_an_exchange_where_the_customer_is_refunded_the_difference_refunds_it_in_cash():
    log = exchange_log(
        "150000", "100000", "N", "50000"
    )  # 15.00 returned, 10.00 bought, 5.00 refunded
    assert exchange_summary(log) == {
        "Return": ("15", [("StoreCredit", "10"), ("Cash", "5")]),
        "Sale": ("10", [("StoreCredit", "10")]),
    }


def test_each_half_of_an_exchange_balances_and_has_its_own_id():
    records = standard.ingest_records(exchange_log("100000", "150000", "P", "50000"))[0]
    assert len({r["source_record_id"] for r in records}) == 2
    assert {r["record_type"] for r in records} == {"Sale", "Return"}
    assert {r["source_transaction_group_id"] for r in records} == {"RTLOG-4241-2014-07-17-001-4"}
    for record in records:
        assert sum(Decimal(t["amount"]) for t in record["tenders"]) == Decimal(record["amount"])


def test_source_transaction_group_survives_canonical_ingest():
    records = standard.ingest_records(exchange_log("100000", "150000", "P", "50000"))[0]
    expected_group = records[0]["source_transaction_group_id"]

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                result = await service.ingest(db, "POS", "exchange", records)
                persisted = (
                    (
                        await db.execute(
                            select(CanonicalTransaction).order_by(
                                CanonicalTransaction.transaction_type
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert result["canonical_created"] == 2
                assert {row.source_transaction_group_id for row in persisted} == {expected_group}
                assert {row.transaction_type for row in persisted} == {"Sale", "Return"}
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_a_transaction_with_no_usable_lines_is_left_unmapped():
    def empty(b):
        b.head(transaction_number=4)
        b.tender(amount="250000")

    log = run(build((empty, None)))
    assert standard.ingest_records(log) == ([], log.transactions)


def test_register_events_are_kept_apart_from_sales():
    def events(b):
        b.head(transaction_number=5, type="NOSALE", sub_type="TCHG")

    def paid_out(b):
        b.head(transaction_number=6, type="PAIDOU", sub_type="MV", reason_code="SUPPLY")
        b.tender(amount="250000")

    def voided(b):
        b.head(
            transaction_number=8,
            type="PVOID",
            original_transaction_number=7,
            original_register="001",
        )

    log = run(build((sale, None), (events, None), (paid_out, None), (voided, None)))
    mapped, rest = standard.ingest_records(log)
    assert len(mapped) == 1
    assert [t["type"] for t in standard.register_events(log)] == [
        "no_sale",
        "paid_out",
        "post_void",
    ]
    assert standard.register_events(log)[2]["original_transaction_number"] == "7"
    assert standard.register_events(log)[1]["reason_code"] == "SUPPLY"
    assert len(rest) == 3


def test_loan_and_pull_rtlog_records_stay_out_of_merchandise_totals():
    def loan(b):
        b.head(transaction_number=9, type="LOAN", sub_type="LOAN")

    def pull(b):
        b.head(transaction_number=10, type="PULL", sub_type="PULL")

    log = run(build((loan, None), (pull, None)))
    mapped, unmapped = standard.ingest_records(log)

    assert mapped == []
    assert [record["type"] for record in standard.register_events(log)] == ["loan", "pull"]
    assert [record["type"] for record in unmapped] == ["loan", "pull"]


def test_counts_that_do_not_add_up_are_reported_not_raised():
    log = run(build((sale, 9)))
    assert any("TTAIL says 9 records, found 3" in p for p in log.problems)
    text = (
        build((sale, None)).rsplit("\n", 1)[0] + "\n" + render("FTAIL", line_id=99, record_count=50)
    )
    assert any("FTAIL says 50" in p for p in run(text).problems)


def test_an_unknown_transaction_type_is_kept_and_reported():
    def odd(b):
        b.head(transaction_number=9, type="WEIRD")

    log = run(build((odd, None)))
    assert log.transactions[0]["type"] == "weird" and any(
        "unknown transaction type" in p for p in log.problems
    )


def test_a_file_without_fhead_is_refused():
    with pytest.raises(ValueError, match="not an RTLOG file"):
        rtlog.parse_rtlog("THEAD0000000001\n")


@pytest.mark.skipif(not SAMPLES, reason="sample RTLOG files are not in TLOG/")
def test_sample_files_parse_cleanly_and_match_their_trailers():
    counts = {}
    for path in SAMPLES:
        log = rtlog.parse_rtlog_file(path)
        assert log.problems == [], (path.name, log.problems)
        counts[path.name[-18:-4]] = len(log.transactions)
    assert sorted(counts.values()) == [17, 52, 146]


@pytest.mark.skipif(not SAMPLES, reason="sample RTLOG files are not in TLOG/")
def test_sample_files_flow_through_ingest_and_the_audit_finds_the_one_real_variance():
    records = []
    for path in SAMPLES:
        mapped, _ = standard.ingest_records(rtlog.parse_rtlog_file(path))
        records += mapped

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                result = await service.ingest(db, "POS", "rtlog", records)
                statuses = (
                    (await db.execute(select(CanonicalTransaction.detail_status))).scalars().all()
                )
                await reconciliation.reconcile(db)
                types = (await db.execute(select(DBException.exception_type))).scalars().all()
                return result, statuses, types
        finally:
            await engine.dispose()

    result, statuses, types = asyncio.run(go())
    # 53 sales and returns, less one sale with no lines, plus the exchange as a return and a sale
    assert (result["received"], result["quarantined"]) == (53, 0)
    assert sorted(set(statuses)) == ["Balanced", "Unbalanced"] and statuses.count("Unbalanced") == 1
    assert types.count("TRAN_OUT_BAL") == 1
