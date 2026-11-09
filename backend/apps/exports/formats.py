"""Payload formats for export destinations.

json and csv are generic. flat and xml suit systems that read files rather than APIs:
flat is the pipe-delimited layout used by retail interfaces (a header record, one detail
record per row, and a trailer carrying the row count so the reader can detect a short file),
and xml wraps the same rows in elements.
"""

import csv
import io
import json
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.sax.saxutils import escape

FORMATS = {
    "json": ("application/json", "json"),
    "csv": ("text/csv", "csv"),
    "flat": ("text/plain", "dat"),
    "xml": ("application/xml", "xml"),
}
DELIMITER = "|"


def _orin_field(value: object, width: int, *, numeric: bool = False) -> str:
    """Format one fixed-width field from Oracle's ORIN operations-guide layout."""
    text = "" if value is None else str(value)
    if len(text) > width:
        raise ValueError("ORIN field exceeds its documented width")
    return text.rjust(width, "0") if numeric and text else text.ljust(width)


def render_orin(records: list[dict]) -> bytes:
    """Render one store/day in Oracle ReSA ORIN fixed-width record layout."""
    if not records:
        return b""
    store_id = records[0]["store_id"]
    lines = [
        "".join(
            (
                "FHEAD",
                "0000000001",
                "ORIN",
                datetime.now(UTC).strftime("%Y%m%d%H%M%S"),
                _orin_field(store_id, 10, numeric=True),
            )
        )
    ]
    file_line_id = 1
    data_record_count = 0
    ordered = sorted(
        records,
        key=lambda row: (
            row["event_timestamp"],
            row["transaction_id"],
            row.get("line_no", 0),
        ),
    )
    for _, transaction_rows in groupby(ordered, key=lambda row: row["transaction_id"]):
        transaction_rows = list(transaction_rows)
        header = transaction_rows[0]
        file_line_id += 1
        timestamp = datetime.fromisoformat(header["event_timestamp"].replace("Z", "+00:00"))
        lines.append(
            "".join(
                (
                    "THEAD",
                    _orin_field(file_line_id, 10, numeric=True),
                    timestamp.strftime("%Y%m%d%H%M%S"),
                    _orin_field(header["transaction_type"], 6),
                )
            )
        )
        data_record_count += 1
        for row in transaction_rows:
            file_line_id += 1
            scaled_quantity = int((Decimal(row["quantity"]) * 10000).to_integral_value())
            lines.append(
                "".join(
                    (
                        "TDETL",
                        _orin_field(file_line_id, 10, numeric=True),
                        _orin_field(row["item_type"], 3),
                        _orin_field(row["item"], 25),
                        _orin_field(row["item_status"], 6),
                        _orin_field(row.get("department"), 4, numeric=True),
                        _orin_field(row.get("class"), 4, numeric=True),
                        _orin_field(row.get("subclass"), 4, numeric=True),
                        _orin_field(row.get("pack_indicator"), 1),
                        _orin_field(row["quantity_sign"], 1),
                        _orin_field(scaled_quantity, 12, numeric=True),
                        _orin_field(row.get("selling_uom"), 4),
                        _orin_field(row.get("catchweight"), 1),
                        _orin_field(row.get("customer_order_number"), 48),
                    )
                )
            )
            data_record_count += 1
        file_line_id += 1
        lines.append(
            "".join(
                (
                    "TTAIL",
                    _orin_field(file_line_id, 10, numeric=True),
                    _orin_field(len(transaction_rows), 6, numeric=True),
                )
            )
        )
        data_record_count += 1
    file_line_id += 1
    lines.append(
        "".join(
            (
                "FTAIL",
                _orin_field(file_line_id, 10, numeric=True),
                _orin_field(data_record_count, 10, numeric=True),
            )
        )
    )
    return ("\n".join(lines) + "\n").encode()


def render_sagetref_tenders(records: list[dict]) -> bytes:
    """Render Oracle IntCon000123's one-field, six-character tender mapping rows."""
    lines = []
    for record in records:
        code = str(record.get("non_merch_code") or "")
        if not code or len(code) > 6 or any(ord(char) < 32 or ord(char) > 126 for char in code):
            raise ValueError(
                "SAGETREF tender non-merchant code must be printable and 1–6 characters"
            )
        lines.append(code.ljust(6))
    return (("\n".join(lines) + "\n") if lines else "").encode("ascii")


def render_sagetref_reference(records: list[dict], dataset: str) -> bytes:
    """Render Oracle's fixed-width partner, supplier, warehouse, or status reference rows."""
    from apps.exports.sagetref import REFERENCE_FILES

    if dataset not in REFERENCE_FILES:
        raise ValueError("Unsupported SAGETREF reference dataset")
    _category, _file_name, fields = REFERENCE_FILES[dataset]
    lines = []
    for record in records:
        values = []
        for field_name, _attribute, width, numeric in fields:
            value = str(record.get(field_name) or "")
            if (
                not value
                or len(value) > width
                or any(ord(char) < 32 or ord(char) > 126 for char in value)
            ):
                raise ValueError(
                    "SAGETREF reference field is missing or exceeds its documented width"
                )
            if numeric and not value.isdigit():
                raise ValueError("SAGETREF numeric reference fields must contain digits only")
            values.append(value.rjust(width, "0") if numeric else value.ljust(width))
        lines.append("".join(values))
    return (("\n".join(lines) + "\n") if lines else "").encode("ascii")


def render_sagetref_store_days(records: list[dict]) -> bytes:
    """Render Oracle IntCon000118's fixed-width valid Store/Day records."""
    from apps.exports.sagetref import STORE_DAY_FIELDS

    lines = []
    for record in records:
        values = []
        for field_name, _category, _attribute, width, numeric in STORE_DAY_FIELDS:
            value = str(record.get(field_name) or "")
            if (
                not value
                or len(value) > width
                or any(ord(char) < 32 or ord(char) > 126 for char in value)
            ):
                raise ValueError(
                    "SAGETREF Store/Day field is missing or exceeds its documented width"
                )
            if numeric and not value.isdigit():
                raise ValueError("SAGETREF Store/Day numeric fields must contain digits only")
            values.append(value.rjust(width, "0") if numeric else value.ljust(width))
        lines.append("".join(values))
    return (("\n".join(lines) + "\n") if lines else "").encode("ascii")


def render_sagetref_store_pos(records: list[dict]) -> bytes:
    """Render Oracle IntCon000122's numeric Store and six-character POS fields."""
    lines = []
    for record in records:
        store = str(record.get("store") or "")
        pos_type = str(record.get("pos_type") or "")
        start_number = str(record.get("start_transaction_number") or "")
        end_number = str(record.get("end_transaction_number") or "")
        if not store or len(store) > 10 or not store.isdigit():
            raise ValueError("SAGETREF Store/POS store must contain up to 10 digits")
        if (
            not pos_type
            or len(pos_type) > 6
            or any(ord(char) < 32 or ord(char) > 126 for char in pos_type)
        ):
            raise ValueError("SAGETREF POS type must be printable and 1–6 characters")
        if any(
            not value or len(value) > 10 or not value.isdigit()
            for value in (start_number, end_number)
        ):
            raise ValueError("SAGETREF Store/POS transaction bounds must contain up to 10 digits")
        if int(start_number) > int(end_number):
            raise ValueError("SAGETREF Store/POS start transaction number exceeds its end number")
        lines.append(
            store.rjust(10, "0")
            + pos_type.ljust(6)
            + start_number.rjust(10, "0")
            + end_number.rjust(10, "0")
        )
    return (("\n".join(lines) + "\n") if lines else "").encode("ascii")


def render_sagetref_store_banners(records: list[dict]) -> bytes:
    """Render Oracle IntCon000128's numeric Store and banner fields."""
    lines = []
    for record in records:
        store = str(record.get("store") or "")
        banner_id = str(record.get("banner_id") or "")
        if not store or len(store) > 10 or not store.isdigit():
            raise ValueError("SAGETREF Store/Banner store must contain up to 10 digits")
        if not banner_id or len(banner_id) > 4 or not banner_id.isdigit():
            raise ValueError("SAGETREF banner ID must contain up to 4 digits")
        lines.append(store.rjust(10, "0") + banner_id.rjust(4, "0"))
    return (("\n".join(lines) + "\n") if lines else "").encode("ascii")


def _posu_text(value: object, width: int, *, numeric: bool = False) -> str:
    text = "" if value is None else str(value)
    if len(text) > width:
        raise ValueError("POSU field exceeds its documented width")
    return text.rjust(width, "0") if numeric and text else text.ljust(width)


def _posu_amount(value: object, width: int, *, implied_decimals: int = 4) -> str:
    scaled = (Decimal(str(value or 0)) * (Decimal(10) ** implied_decimals)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return _posu_text(int(scaled), width, numeric=True)


def _posu_time(value: object) -> str:
    raw = str(value)
    timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return timestamp.strftime("%Y%m%d%H%M%S")


def render_posu(records: list[dict]) -> bytes:
    """Render Oracle ReSA POSU records for one store/day in the documented fixed-width layout."""
    if not records:
        return b""
    first = records[0]
    store_id = str(first["store_id"])
    if not store_id.isdigit() or len(store_id) > 10:
        raise ValueError("POSU store must be a numeric ID of at most 10 digits")
    currency = str(first.get("currency") or "")
    now = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    lines = [
        "".join(
            (
                "FHEAD",
                _posu_text(1, 10, numeric=True),
                "POSU",
                now,
                _posu_text(store_id, 10, numeric=True),
                _posu_text(first.get("vat_include_indicator"), 1),
                _posu_text(first.get("vat_region"), 4, numeric=True),
                _posu_text(currency, 3),
                _posu_text(first.get("currency_retail_decimals"), 1, numeric=True),
            )
        )
    ]
    file_record_count = 0
    line_id = 1
    for row in records:
        line_id += 1
        lines.append(
            "".join(
                (
                    "THEAD",
                    _posu_text(line_id, 10, numeric=True),
                    _posu_time(row["transaction_date"]),
                    _posu_text(row.get("item_type") or "ITM", 3),
                    _posu_text(row.get("item"), 25),
                    _posu_text(row.get("department"), 4, numeric=True),
                    _posu_text(row.get("class"), 4, numeric=True),
                    _posu_text(row.get("subclass"), 4, numeric=True),
                    _posu_text(row.get("pack_indicator"), 1),
                    _posu_text(row.get("item_level"), 1, numeric=True),
                    _posu_text(row.get("transaction_level"), 1, numeric=True),
                    _posu_text(row.get("wastage_type"), 6),
                    _posu_amount(row.get("wastage_percentage"), 12),
                    _posu_text(row.get("transaction_type"), 1),
                    _posu_text(row.get("drop_shipment"), 1),
                    _posu_amount(row.get("quantity"), 12),
                    _posu_text(row.get("selling_uom"), 4),
                    _posu_text(row.get("sales_sign"), 1),
                    _posu_amount(row.get("sales_value"), 20),
                    _posu_time(row.get("last_modified") or row["transaction_date"]),
                    _posu_text(row.get("catchweight_indicator"), 1),
                    _posu_amount(row.get("total_weight"), 12),
                    _posu_text(row.get("sub_transaction_type"), 1),
                    _posu_amount(row.get("total_igtax_value"), 20),
                    _posu_text(row.get("sales_type"), 1),
                    _posu_text(row.get("no_inventory_return"), 1),
                    _posu_text(row.get("return_disposition"), 10),
                    _posu_text(row.get("return_warehouse"), 10),
                )
            )
        )
        file_record_count += 1
        for tax in row.get("taxes", []):
            line_id += 1
            lines.append(
                "".join(
                    (
                        _posu_text("TTAX", 5),
                        _posu_text(line_id, 10, numeric=True),
                        _posu_text(tax.get("tax_code"), 6),
                        _posu_amount(tax.get("rate"), 20, implied_decimals=10),
                        _posu_amount(tax.get("amount"), 20),
                    )
                )
            )
            file_record_count += 1
        discounts = row.get("discounts", [])
        for discount in discounts:
            line_id += 1
            lines.append(
                "".join(
                    (
                        "TDETL",
                        _posu_text(line_id, 10, numeric=True),
                        _posu_text(discount.get("promo_tran_type"), 6),
                        _posu_text(discount.get("promotion_number"), 10, numeric=True),
                        _posu_amount(discount.get("sales_quantity"), 12),
                        _posu_amount(discount.get("sales_value"), 20),
                        _posu_amount(discount.get("discount_value"), 20),
                        _posu_text(discount.get("promotion_component"), 10, numeric=True),
                    )
                )
            )
            file_record_count += 1
        line_id += 1
        lines.append(
            "".join(
                (
                    "TTAIL",
                    _posu_text(line_id, 10, numeric=True),
                    _posu_text(len(discounts), 6, numeric=True),
                )
            )
        )
        file_record_count += 1
    line_id += 1
    lines.append(
        "".join(
            (
                "FTAIL",
                _posu_text(line_id, 10, numeric=True),
                _posu_text(file_record_count, 10, numeric=True),
            )
        )
    )
    return ("\n".join(lines) + "\n").encode()


def render_poslog(records: list[dict]) -> bytes:
    """Render Oracle ReSA POSLog XML using the fields published for ang_saplgen."""
    root = Element("POSLog")
    ordered = sorted(records, key=lambda row: (row["transaction_id"], row["line_no"]))
    for _, transaction_rows in groupby(ordered, key=lambda row: row["transaction_id"]):
        transaction_rows = list(transaction_rows)
        row = transaction_rows[0]
        tx = SubElement(root, "Transaction")
        for tag, key in (
            ("RetailStoreID", "store_id"),
            ("WorkstationID", "workstation_id"),
            ("TillID", "register_id"),
            ("SequenceNumber", "transaction_number"),
            ("BeginDate", "event_timestamp"),
            ("EndDate", "event_timestamp"),
            ("CurrencyCode", "currency"),
        ):
            SubElement(tx, tag).text = str(row.get(key) or "")
        SubElement(tx, "VoidFlag").text = "false"
        SubElement(tx, "TransactionType").text = str(row.get("transaction_type") or "")
        retail = SubElement(tx, "RetailTransaction")
        for row in transaction_rows:
            line = SubElement(retail, "LineItem")
            item = SubElement(line, "Item")
            SubElement(item, "ItemID").text = str(row.get("item") or "")
            SubElement(item, "Description").text = str(row.get("description") or "")
            SubElement(item, "Item_Status").text = str(row.get("item_status") or "")
            SubElement(item, "MerchandisingHierarchy").text = str(row.get("department") or "")
            SubElement(line, "Quantity").text = str(row.get("quantity") or "")
            SubElement(line, "RegularSalesUnitPrice").text = str(
                row.get("regular_unit_price") or ""
            )
            SubElement(line, "ActualSalesUnitPrice").text = str(row.get("unit_price") or "")
            SubElement(line, "ExtendedAmount").text = str(row.get("gross_amount") or "")
            tax = SubElement(line, "Tax")
            SubElement(tax, "TaxIncludedInPrice").text = (
                "true" if row.get("tax_included") else "false"
            )
            SubElement(line, "TaxAmount").text = str(row.get("tax_amount") or "")
    return tostring(root, encoding="utf-8", xml_declaration=True)


def render_uar(records: list[dict]) -> bytes:
    """Render Oracle ReSA IntCon000046 UAR rows as quoted 17-column CSV."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL, lineterminator="\n")
    for row in records:
        amount = Decimal(str(row["amount"]))
        cents = int((abs(amount) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        writer.writerow(
            (
                "1",
                row["store_id"],
                cents,
                str(row["business_date"]).replace("-", ""),
                row["total_code"],
                row.get("reference_1") or "",
                row["total_sequence"],
                row.get("reference_2") or "",
                row.get("reference_3") or "",
                "",
                "",
                "",
                "",
                "",
                "",
                row.get("state") or "",
                row["account"],
            )
        )
    return output.getvalue().encode()


def media_type(fmt: str) -> str:
    return FORMATS.get(fmt, FORMATS["json"])[0]


def extension(fmt: str) -> str:
    return FORMATS.get(fmt, FORMATS["json"])[1]


def flat_value(value: object) -> str:
    """One field of a flat record: no delimiter or line break can split it."""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return (
            json.dumps(value, separators=(",", ":"), default=str)
            .replace("%", "%25")
            .replace("|", "%7C")
            .replace("\r", "%0D")
            .replace("\n", "%0A")
        )
    return re.sub(r"[\s|]+", " ", str(value)).strip()


def xml_value(value: object) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), default=str)
    return "" if value is None else str(value)


def render_flat(
    dataset: str, idempotency_key: str, generated_at: str, records: list[dict]
) -> bytes:
    columns = list(records[0]) if records else []
    lines = [
        DELIMITER.join(("FHEAD", flat_value(dataset), flat_value(idempotency_key), generated_at))
    ]
    if columns:
        lines.append(DELIMITER.join(("FCOLS", *map(flat_value, columns))))
    for number, record in enumerate(records, 1):
        lines.append(
            DELIMITER.join(("FDETL", str(number), *(flat_value(record.get(c)) for c in columns)))
        )
    lines.append(DELIMITER.join(("FTAIL", str(len(records)))))
    return ("\n".join(lines) + "\n").encode()


def element_name(column: str) -> str:
    """A column name as a valid XML element name."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", column)
    return name if re.match(r"[A-Za-z_]", name) else f"_{name}"


def render_xml(dataset: str, idempotency_key: str, generated_at: str, records: list[dict]) -> bytes:
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<export dataset="{escape(dataset)}" idempotencyKey="{escape(idempotency_key)}" '
        f'generatedAt="{escape(generated_at)}" count="{len(records)}">',
    ]
    for record in records:
        out.append("  <record>")
        for column, value in record.items():
            tag = element_name(column)
            out.append(f"    <{tag}>{escape(xml_value(value))}</{tag}>")
        out.append("  </record>")
    out.append("</export>")
    return ("\n".join(out) + "\n").encode()
