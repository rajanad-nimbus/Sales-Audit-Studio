"""Oracle SAVO fixed-width file contract cases."""

import pytest

from apps.vouchers.savo import FDETL_LENGTH, parse_savo


def detail(line_id=2, **overrides):
    values = {
        "sequence": ("00000000000000000001", 20),
        "voucher_number": ("GIFT-100", 16),
        "tender_type_id": ("000042", 6),
        "issued_on": ("20261001", 8),
        "issued_store": ("0000000001", 10),
        "issued_amount": ("00000000000000250000", 20),
        "redeemed_amount": ("00000000000000000000", 20),
        "status": ("I", 1),
    }
    values.update(overrides)
    fields = []
    for name, width in (
        ("sequence", 20),
        ("voucher_number", 16),
        ("tender_type_id", 6),
        ("assigned_on", 8),
        ("assigned_store", 10),
        ("issued_on", 8),
        ("issued_store", 10),
        ("issued_register", 5),
        ("issued_cashier", 10),
        ("issued_transaction", 20),
        ("issued_item", 4),
        ("issued_tender", 4),
        ("issued_amount", 20),
        ("customer_name", 120),
        ("customer_addr1", 240),
        ("customer_addr2", 240),
        ("customer_city", 120),
        ("customer_state", 3),
        ("customer_postal", 30),
        ("customer_country", 3),
        ("recipient_name", 120),
        ("recipient_state", 3),
        ("recipient_country", 3),
        ("redeemed_on", 8),
        ("redeemed_store", 10),
        ("redeemed_register", 5),
        ("redeemed_cashier", 10),
        ("redeemed_transaction", 20),
        ("redeemed_tender", 4),
        ("redeemed_amount", 20),
        ("expires_on", 8),
        ("status", 1),
        ("comments", 2000),
    ):
        raw, actual_width = values.get(name, ("", width))
        assert actual_width == width
        fields.append(raw.ljust(width))
    row = f"FDETL{line_id:010d}" + "".join(fields)
    assert len(row) == FDETL_LENGTH
    return row


def file(*details, timestamp="20261001091530", business_date="20261001"):
    lines = [f"FHEAD{1:010d}{'SAVO':<5}{timestamp}{business_date}"]
    lines.extend(detail(i + 2, **row) for i, row in enumerate(details))
    lines.append(f"FTAIL{len(lines) + 1:010d}{len(details):010d}")
    return ("\n".join(lines) + "\n").encode("ascii")


def test_savo_parses_issue_amount_and_preserves_full_details():
    parsed = parse_savo(file({"customer_name": ("Alex Retail", 120), "comments": ("issued", 2000)}))
    assert parsed.header_timestamp == "20261001091530"
    assert parsed.business_date == "2026-10-01"
    assert parsed.rejects == []
    row = parsed.records[0]
    assert row["sequence"] == "1"
    assert row["voucher_number"] == "GIFT-100"
    assert row["issued_amount"] == 25
    assert row["issued_customer"]["name"] == "Alex Retail"
    assert row["comments"] == "issued"


def test_savo_accepts_redeemed_record_and_validates_dates_and_values_by_row():
    parsed = parse_savo(
        file(
            {
                "status": ("R", 1),
                "redeemed_on": ("20261002", 8),
                "redeemed_store": ("0000000002", 10),
                "redeemed_amount": ("00000000000000012500", 20),
            },
            {"issued_on": ("20260230", 8)},
        )
    )
    assert len(parsed.records) == 1
    assert parsed.records[0]["status"] == "R"
    assert parsed.records[0]["redeemed_amount"] == pytest.approx(1.25)
    assert parsed.rejects[0]["line_id"] == 3
    assert "Issuing date" in parsed.rejects[0]["reason"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lines: lines.__setitem__(0, lines[0].replace("SAVO ", "WRONG")),
        lambda lines: lines.__setitem__(-1, lines[-1][:-10] + "0000000002"),
        lambda lines: lines.__setitem__(1, lines[1][:-1]),
    ],
)
def test_savo_rejects_bad_translator_count_or_detail_framing(mutate):
    lines = file({}).decode("ascii").splitlines()
    mutate(lines)
    with pytest.raises(ValueError):
        parse_savo(("\n".join(lines) + "\n").encode("ascii"))
