"""Oracle SAIMPADJ interface framing and numeric field handling."""

from decimal import Decimal

import pytest

from apps.totals.saimpadj import parse_saimpadj


def fhead(line_id="1", timestamp="20261130091530"):
    return f"FHEAD{line_id.zfill(10)}IMPA{timestamp}"


def fdetl(
    line_id="2",
    *,
    source="ERP",
    sign="+",
    value="00000000000001234567",
    sequence="123",
    store="42",
    business_date="20261129",
    total_id="SALES",
    refs=("REG1", "", ""),
):
    return (
        f"FDETL{line_id.zfill(10)}{source.ljust(6)}{sign}{value.zfill(20)}"
        f"{sequence.zfill(20)}{store.zfill(10)}{business_date}{total_id.ljust(10)}"
        f"{''.join(value.ljust(30) for value in refs)}"
    )


def file(*details):
    lines = [fhead(), *details, f"FTAIL{str(len(details) + 2).zfill(10)}{len(details):010d}"]
    return ("\n".join(lines) + "\n").encode("ascii")


def test_parses_oracle_fixed_width_adjustment_with_four_implied_decimals():
    parsed = parse_saimpadj(file(fdetl()))

    assert parsed.header_timestamp == "20261130091530"
    assert parsed.records == [
        {
            "line_id": 2,
            "source": "ERP",
            "sign": "+",
            "amount": Decimal("123.4567"),
            "total_sequence": "123",
            "store_id": "42",
            "business_date": "2026-11-29",
            "total_id": "SALES",
            "references": ["REG1", "", ""],
            "raw_record": fdetl(),
        }
    ]
    assert parsed.rejects == []


def test_preserves_negative_and_zero_values_without_inventing_business_rejection_rules():
    parsed = parse_saimpadj(
        file(
            fdetl("2", sign="-", value="00000000000000000001"),
            fdetl("3", value="00000000000000000000"),
        )
    )

    assert [row["amount"] for row in parsed.records] == [Decimal("-0.0001"), Decimal("0.0000")]


def test_quarantines_invalid_detail_rows_and_keeps_other_well_formed_rows():
    invalid = fdetl("2", sign="?")
    valid = fdetl("3", sequence="124")

    parsed = parse_saimpadj(file(invalid, valid))

    assert [row["total_sequence"] for row in parsed.records] == ["124"]
    assert parsed.rejects == [{"line_id": 2, "reason": "Invalid sign", "raw_record": invalid}]


@pytest.mark.parametrize(
    "payload",
    [
        file(fdetl())[:-5],
        file(fdetl()).replace(b"FTAIL0000000003", b"FTAIL0000000004"),
        file(fdetl()).replace(b"FTAIL00000000030000000001", b"FTAIL00000000030000000002"),
        file(fdetl()).replace(b"FTAIL00000000030000000001", b"FTAIL0000000003000000000X"),
        file(fdetl()).replace(b"FHEAD0000000001IMPA", b"FHEAD0000000002IMPA"),
        file(fdetl()).replace(b"FDETL", b"FJUNK", 1),
    ],
)
def test_rejects_invalid_file_envelope(payload):
    with pytest.raises(ValueError):
        parse_saimpadj(payload)
