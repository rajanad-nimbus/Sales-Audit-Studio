"""Flat and XML payloads: delimiters and markup in the data cannot break the file."""

from xml.etree import ElementTree

from models import ExportDestination

from apps.exports.delivery import render
from apps.exports.formats import (
    element_name,
    extension,
    flat_value,
    media_type,
    render_poslog,
    render_posu,
)

RECORDS = [
    {"journal_id": "J1", "amount": "10.00", "memo": "pipe | and\nnewline", "ref": None},
    {"journal_id": "J2", "amount": "5.50", "memo": "a < b & c", "ref": "R2"},
]


def destination(fmt: str) -> ExportDestination:
    return ExportDestination(id="d", name="ERP", kind="file", config={}, format=fmt)


def test_flat_file_has_a_header_numbered_details_and_a_count_trailer():
    body = render(destination("flat"), "adjustments", RECORDS, None, "key-1").decode()
    lines = body.splitlines()
    assert lines[0].startswith("FHEAD|adjustments|key-1|")
    assert lines[1] == "FCOLS|journal_id|amount|memo|ref"
    assert lines[2] == "FDETL|1|J1|10.00|pipe and newline|"
    assert lines[3] == "FDETL|2|J2|5.50|a < b & c|R2"
    assert lines[-1] == "FTAIL|2"
    assert all(line.count("|") == lines[2].count("|") for line in lines[2:4])


def test_an_empty_flat_file_still_has_header_and_trailer_so_a_short_file_is_detectable():
    lines = render(destination("flat"), "audit", [], None, "key-2").decode().splitlines()
    assert [line.split("|")[0] for line in lines] == ["FHEAD", "FTAIL"]
    assert lines[-1] == "FTAIL|0"


def test_xml_is_well_formed_and_escapes_markup():
    body = render(destination("xml"), "adjustments", RECORDS, None, "key-3")
    root = ElementTree.fromstring(body)
    assert root.tag == "export" and root.attrib["count"] == "2"
    first, second = root.findall("record")
    assert first.find("journal_id").text == "J1" and first.find("ref").text is None
    assert second.find("memo").text == "a < b & c"


def test_format_helpers():
    assert (media_type("flat"), extension("flat")) == ("text/plain", "dat")
    assert (media_type("xml"), extension("xml")) == ("application/xml", "xml")
    assert (media_type("csv"), extension("csv")) == ("text/csv", "csv")
    assert flat_value(None) == "" and flat_value("a|b\r\nc") == "a b c"
    assert element_name("Total name") == "Total_name" and element_name("1st") == "_1st"


def test_uar_destination_requires_csv_file_and_a_supported_usage_type():
    import pytest
    from pydantic import ValidationError

    from apps.exports.schemas import DestIn

    destination = DestIn(
        name="UAR Credit Card",
        kind="file",
        format="csv",
        target_application="UAR",
        uar_usage_type="Credit Card",
    )
    assert destination.uar_usage_type == "Credit Card"
    with pytest.raises(ValidationError, match="UAR destinations require CSV file delivery"):
        DestIn(
            name="Bad UAR",
            kind="file",
            format="json",
            target_application="UAR",
            uar_usage_type="Credit Card",
        )


def test_rms_posu_renderer_writes_oracle_record_sequence_and_scaled_amounts():
    body = (
        render_posu(
            [
                {
                    "store_id": "42",
                    "currency": "USD",
                    "business_date": "2026-11-01",
                    "transaction_date": "2026-11-01T09:30:00+00:00",
                    "item_type": "ITM",
                    "item": "SKU-1",
                    "department": "0042",
                    "class": "0012",
                    "subclass": "0003",
                    "transaction_type": "S",
                    "sales_type": "R",
                    "quantity": "1.25",
                    "selling_uom": "EA",
                    "sales_sign": "P",
                    "sales_value": "12.00",
                    "taxes": [{"tax_code": "VAT", "rate": "0.05", "amount": "0.60"}],
                    "discounts": [],
                }
            ]
        )
        .decode()
        .splitlines()
    )

    assert [line[:5] for line in body] == ["FHEAD", "THEAD", "TTAX ", "TTAIL", "FTAIL"]
    assert [len(line) for line in body] == [52, 199, 61, 21, 25]
    assert body[0][15:19] == "POSU" and body[0][33:43] == "0000000042"
    assert body[1][29:32] == "ITM" and body[1][32:57] == "SKU-1".ljust(25)
    assert body[1][57:61] == "0042" and body[1][61:65] == "0012"
    assert body[1][65:69] == "0003"
    assert body[1][92:104] == "000000012500"
    assert body[1][104:108] == "EA  " and body[1][108:109] == "P"
    assert body[1][109:129] == "00000000000000120000"
    assert body[2][15:21] == "VAT   " and body[2][21:41] == "00000000000500000000"
    assert body[-1][-10:] == "0000000003"


def test_rms_posu_promotion_detail_is_tdetl_and_ttail_counts_only_promotion_rows():
    lines = (
        render_posu(
            [
                {
                    "store_id": "42",
                    "currency": "USD",
                    "transaction_date": "2026-11-01T09:30:00+00:00",
                    "item_type": "ITM",
                    "item": "SKU-1",
                    "department": "0042",
                    "class": "0012",
                    "subclass": "0003",
                    "transaction_type": "S",
                    "quantity": "1.25",
                    "sales_value": "12.00",
                    "discounts": [
                        {
                            "promo_tran_type": "PROMO",
                            "promotion_number": "123",
                            "sales_quantity": "1.25",
                            "sales_value": "12.00",
                            "discount_value": "1.00",
                            "promotion_component": "2",
                        }
                    ],
                }
            ]
        )
        .decode()
        .splitlines()
    )

    assert [line[:5].strip() for line in lines] == ["FHEAD", "THEAD", "TDETL", "TTAIL", "FTAIL"]
    assert len(lines[1]) == 199
    assert len(lines[2]) == 93
    assert lines[3][-6:] == "000001"
    assert lines[-1][-10:] == "0000000003"


def test_oracle_poslog_renderer_maps_published_fields_and_escapes_text():
    root = ElementTree.fromstring(
        render_poslog(
            [
                {
                    "transaction_id": "tx-1",
                    "store_id": "42",
                    "register_id": "3",
                    "transaction_number": "1001",
                    "business_date": "2026-11-01",
                    "currency": "USD",
                    "transaction_type": "Sale",
                    "event_timestamp": "2026-11-01T09:30:00+00:00",
                    "line_no": 1,
                    "item": "SKU<&1",
                    "description": "Snack & drink",
                    "quantity": "2",
                    "unit_price": "4.50",
                    "gross_amount": "9.00",
                    "tax_amount": "0.50",
                    "tax_included": False,
                    "regular_unit_price": "5.00",
                }
            ]
        )
    )
    assert root.tag == "POSLog"
    transaction = root.find("Transaction")
    assert transaction is not None
    assert transaction.findtext("RetailStoreID") == "42"
    assert transaction.findtext("WorkstationID") == ""
    assert transaction.findtext("TillID") == "3"
    assert transaction.findtext("SequenceNumber") == "1001"
    line = transaction.find("RetailTransaction/LineItem")
    assert line is not None
    assert line.findtext("Item/ItemID") == "SKU<&1"
    assert line.findtext("Item/Description") == "Snack & drink"
    assert line.findtext("RegularSalesUnitPrice") == "5.00"
    assert line.findtext("ActualSalesUnitPrice") == "4.50"
    assert line.findtext("ExtendedAmount") == "9.00"
    assert line.findtext("Tax/TaxIncludedInPrice") == "false"


def test_destinations_accept_only_known_formats():
    import asyncio

    import pytest
    from fastapi import HTTPException
    from models import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from apps.exports.destinations import create_destination
    from apps.exports.schemas import DestIn

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                user = {"user": "it", "role": "it"}
                for fmt in ("flat", "xml"):
                    made = await create_destination(
                        DestIn(
                            name=f"GL-{fmt}", kind="file", format=fmt, target_application="ReIM"
                        ),
                        db,
                        user,
                    )
                    assert made["format"] == fmt
                    assert made["target_application"] == "ReIM"
                uar = await create_destination(
                    DestIn(
                        name="UAR credit card",
                        kind="file",
                        format="csv",
                        target_application="UAR",
                        uar_usage_type="Credit Card",
                    ),
                    db,
                    user,
                )
                assert uar["target_application"] == "UAR"
                assert uar["uar_usage_type"] == "Credit Card"
                with pytest.raises(HTTPException) as refused:
                    await create_destination(
                        DestIn(name="Bad", kind="file", format="pdf"), db, user
                    )
                assert refused.value.status_code == 400 and "flat" in refused.value.detail
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_flat_and_xml_files_are_delivered_with_their_own_extension(tmp_path, monkeypatch):
    import asyncio
    import hashlib
    from pathlib import Path

    from models import ExportBatch

    from apps.exports import routes

    monkeypatch.setattr(routes, "EXPORT_DIR", tmp_path)

    async def run():
        for fmt, suffix in (("flat", ".dat"), ("xml", ".xml")):
            dest = destination(fmt)
            dest.id, dest.name = f"d-{fmt}", f"GL {fmt}"
            body = render(dest, "adjustments", RECORDS, None, "key").decode()
            batch = ExportBatch(
                id=f"batch-{fmt}",
                dataset="adjustments",
                destination_id=dest.id,
                idempotency_key=f"key-{fmt}",
                created_by="it",
                payload=body,
                payload_hash=hashlib.sha256(body.encode()).hexdigest(),
            )
            await routes.deliver(dest, batch)
            path = Path(batch.response_ref)
            assert batch.status == "Sent" and path.suffix == suffix
            assert path.read_text() == body

    asyncio.run(run())
