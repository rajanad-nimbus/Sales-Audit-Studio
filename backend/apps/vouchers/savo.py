"""Parser for Oracle ReSA SAVO voucher files (IntCon000160)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

FHEAD_LENGTH = 42
FDETL_LENGTH = 3124
FTAIL_LENGTH = 25


@dataclass(frozen=True)
class ParsedSavo:
    header_timestamp: str
    business_date: str
    records: list[dict]
    rejects: list[dict]


def parse_savo(payload: bytes) -> ParsedSavo:
    """Parse SAVO framing strictly and retain detail-scoped validation rejects."""
    try:
        lines = payload.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("SAVO file must contain ASCII records") from exc
    if len(lines) < 2 or not lines[0].startswith("FHEAD") or not lines[-1].startswith("FTAIL"):
        raise ValueError("SAVO file must begin with FHEAD and end with FTAIL")

    header, trailer = lines[0], lines[-1]
    if len(header) != FHEAD_LENGTH or header[15:20].strip() != "SAVO":
        raise ValueError("Invalid SAVO FHEAD record")
    if len(trailer) != FTAIL_LENGTH:
        raise ValueError("Invalid SAVO FTAIL record")
    line_ids = [_line_id(line) for line in lines]
    if line_ids != list(range(1, len(lines) + 1)):
        raise ValueError("SAVO file line identifiers must be sequential")
    timestamp = header[20:34]
    business_date = _date(header[34:42], "SAVO header business date", required=True)
    _parse_timestamp(timestamp)
    try:
        trailer_count = int(trailer[15:25])
    except ValueError as exc:
        raise ValueError("Invalid SAVO FTAIL record count") from exc
    if trailer_count != len(lines) - 2:
        raise ValueError("SAVO FTAIL record count does not match detail rows")

    records, rejects = [], []
    for expected_id, line in enumerate(lines[1:-1], start=2):
        if not line.startswith("FDETL") or len(line) != FDETL_LENGTH:
            raise ValueError(f"Invalid SAVO FDETL framing at line {expected_id}")
        record, error = _parse_detail(line, expected_id)
        if error:
            rejects.append({"line_id": expected_id, "reason": error, "raw_record": line})
        else:
            records.append(record)
    return ParsedSavo(timestamp, business_date, records, rejects)


def _line_id(line: str) -> int:
    digits = line[5:15]
    if len(digits) != 10 or not digits.isdigit():
        raise ValueError("SAVO file line identifier must be a 10-digit number")
    return int(digits)


def _parse_timestamp(value: str) -> None:
    try:
        datetime.strptime(value, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError("Invalid SAVO FHEAD timestamp") from exc


def _date(value: str, label: str, *, required: bool = False) -> str | None:
    text = value.strip()
    if not text:
        if required:
            raise ValueError(f"{label} is required")
        return None
    if len(text) != 8 or not text.isdigit():
        raise ValueError(f"{label} must be YYYYMMDD")
    try:
        parsed = datetime.strptime(text, "%Y%m%d")
    except ValueError as exc:
        raise ValueError(f"{label} must be YYYYMMDD") from exc
    return parsed.date().isoformat()


def _number(value: str, label: str, *, required: bool = False) -> str | None:
    text = value.strip()
    if not text:
        if required:
            raise ValueError(f"{label} is required")
        return None
    if not text.isdigit():
        raise ValueError(f"{label} must be numeric")
    return str(int(text))


def _amount(value: str, label: str) -> Decimal | None:
    text = value.strip()
    if not text:
        return None
    if len(text) != 20 or not text.isdigit():
        raise ValueError(f"{label} must be a 20-digit implied-decimal amount")
    return Decimal(text).scaleb(-4)


def _parse_detail(line: str, line_id: int) -> tuple[dict | None, str | None]:
    # Contract fields following FDETL are kept in one explicit ordered table so width changes are visible.
    widths = (10, 20, 16, 6, 8, 10, 8, 10, 5, 10, 20, 4, 4, 20, 120, 240, 240, 120, 3, 30, 3, 120, 3, 3, 8, 10, 5, 10, 20, 4, 20, 8, 1, 2000)
    fields = []
    offset = 5
    for width in widths:
        fields.append(line[offset : offset + width])
        offset += width
    if offset != FDETL_LENGTH:
        return None, "Invalid SAVO FDETL field layout"

    (
        _file_line_id,
        sequence,
        voucher_number,
        tender_type_id,
        assigned_on,
        assigned_store,
        issued_on,
        issued_store,
        issued_register,
        issued_cashier,
        issued_transaction_number,
        issued_item_sequence,
        issued_tender_sequence,
        issued_amount,
        issued_customer_name,
        issued_customer_address_1,
        issued_customer_address_2,
        issued_customer_city,
        issued_customer_state,
        issued_customer_postal_code,
        issued_customer_country,
        recipient_name,
        recipient_state,
        recipient_country,
        redeemed_on,
        redeemed_store,
        redeemed_register,
        redeemed_cashier,
        redeemed_transaction_number,
        redeemed_tender_sequence,
        redeemed_amount,
        expires_on,
        status,
        comments,
    ) = fields
    try:
        if int(_file_line_id) != line_id:
            return None, "File line identifier must be sequential"
        sequence = _number(sequence, "Voucher sequence", required=True)
        voucher_number = voucher_number.strip()
        if not voucher_number:
            return None, "Voucher number is required"
        tender_type_id = _number(tender_type_id, "Tender type ID", required=True)
        status = status.strip()
        if status not in {"I", "R"}:
            return None, "Voucher status must be I (issued) or R (redeemed)"
        issued_amount = _amount(issued_amount, "Issued amount")
        redeemed_amount = _amount(redeemed_amount, "Redemption amount")
        if issued_amount is not None and issued_amount < 0:
            return None, "Issued amount cannot be negative"
        if redeemed_amount is not None and redeemed_amount < 0:
            return None, "Redemption amount cannot be negative"
        issued_on = _date(issued_on, "Issuing date")
        redeemed_on = _date(redeemed_on, "Redemption date")
        assigned_on = _date(assigned_on, "Assigned date")
        expires_on = _date(expires_on, "Expiry date")
        assigned_store = _number(assigned_store, "Assigned store")
        issued_store = _number(issued_store, "Issuing store")
        redeemed_store = _number(redeemed_store, "Redemption store")
        issued_transaction_number = _number(issued_transaction_number, "Issued transaction number")
        redeemed_transaction_number = _number(
            redeemed_transaction_number, "Redemption transaction number"
        )
        issued_item_sequence = _number(issued_item_sequence, "Issued item sequence")
        issued_tender_sequence = _number(issued_tender_sequence, "Issued tender sequence")
        redeemed_tender_sequence = _number(redeemed_tender_sequence, "Redemption tender sequence")
    except ValueError as exc:
        return None, str(exc)

    return (
        {
            "line_id": line_id,
            "sequence": sequence,
            "voucher_number": voucher_number,
            "tender_type_id": tender_type_id,
            "assigned_on": assigned_on,
            "assigned_store": assigned_store,
            "issued_on": issued_on,
            "issued_store": issued_store,
            "issued_register": issued_register.strip() or None,
            "issued_cashier": issued_cashier.strip() or None,
            "issued_transaction_number": issued_transaction_number,
            "issued_item_sequence": issued_item_sequence,
            "issued_tender_sequence": issued_tender_sequence,
            "issued_amount": issued_amount,
            "issued_customer": {
                "name": issued_customer_name.strip() or None,
                "address_1": issued_customer_address_1.strip() or None,
                "address_2": issued_customer_address_2.strip() or None,
                "city": issued_customer_city.strip() or None,
                "state": issued_customer_state.strip() or None,
                "postal_code": issued_customer_postal_code.strip() or None,
                "country": issued_customer_country.strip() or None,
            },
            "recipient": {
                "name": recipient_name.strip() or None,
                "state": recipient_state.strip() or None,
                "country": recipient_country.strip() or None,
            },
            "redeemed_on": redeemed_on,
            "redeemed_store": redeemed_store,
            "redeemed_register": redeemed_register.strip() or None,
            "redeemed_cashier": redeemed_cashier.strip() or None,
            "redeemed_transaction_number": redeemed_transaction_number,
            "redeemed_tender_sequence": redeemed_tender_sequence,
            "redeemed_amount": redeemed_amount,
            "expires_on": expires_on,
            "status": status,
            "comments": comments.strip() or None,
            "raw_record": line,
        },
        None,
    )
