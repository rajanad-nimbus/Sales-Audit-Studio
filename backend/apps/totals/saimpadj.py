"""Parser for Oracle ReSA IntCon000047 fixed-width adjustment files."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

FHEAD_LENGTH = 33
FDETL_LENGTH = 180
FTAIL_LENGTH = 25


@dataclass(frozen=True)
class ParsedSaimpadj:
    header_timestamp: str
    records: list[dict]
    rejects: list[dict]


def parse_saimpadj(payload: bytes) -> ParsedSaimpadj:
    """Parse fixed-width FHEAD/FDETL/FTAIL records and row-scope supported rejects."""
    try:
        lines = payload.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("File must contain ASCII records") from exc
    if len(lines) < 2 or not lines[0].startswith("FHEAD") or not lines[-1].startswith("FTAIL"):
        raise ValueError("File must begin with FHEAD and end with FTAIL")
    header, trailer = lines[0], lines[-1]
    if len(header) != FHEAD_LENGTH or header[15:19] != "IMPA":
        raise ValueError("Invalid FHEAD record")
    if len(trailer) != FTAIL_LENGTH:
        raise ValueError("Invalid FTAIL record")
    expected_line_ids = list(range(1, len(lines) + 1))
    header_id, trailer_id = _line_id(header), _line_id(trailer)
    if header_id != expected_line_ids[0] or trailer_id != expected_line_ids[-1]:
        raise ValueError("File line identifiers must be sequential")
    record_count = trailer[15:25]
    if not record_count.isdigit():
        raise ValueError("FTAIL record counter must be a 10-digit number")
    if int(record_count) != len(lines) - 2:
        raise ValueError("FTAIL record counter does not match detail rows")
    timestamp = header[19:33]
    try:
        datetime.strptime(timestamp, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError("Invalid FHEAD timestamp") from exc

    records, rejects = [], []
    for expected_id, line in zip(expected_line_ids[1:-1], lines[1:-1], strict=True):
        if not line.startswith("FDETL") or len(line) != FDETL_LENGTH:
            raise ValueError(f"Invalid FDETL framing at line {expected_id}")
        if _line_id(line) != expected_id:
            raise ValueError("File line identifiers must be sequential")
        record, error = _parse_detail(line, expected_id)
        if error:
            rejects.append({"line_id": expected_id, "reason": error, "raw_record": line})
        else:
            records.append(record)
    return ParsedSaimpadj(timestamp, records, rejects)


def _line_id(line: str) -> int:
    digits = line[5:15]
    if len(digits) != 10 or not digits.isdigit():
        raise ValueError("File line identifier must be a 10-digit number")
    return int(digits)


def _parse_detail(line: str, line_id: int) -> tuple[dict | None, str | None]:
    source = line[15:21].strip()
    sign = line[21:22]
    amount_text = line[22:42]
    total_sequence = line[42:62].strip()
    store_id = line[62:72].strip()
    business_date = line[72:80]
    total_id = line[80:90].strip()
    references = [line[offset : offset + 30].strip() for offset in (90, 120, 150)]
    if not source:
        return None, "Missing source"
    if sign not in {"+", "-"}:
        return None, "Invalid sign"
    if not amount_text.isdigit():
        return None, "Amount must be a 20-digit implied-decimal number"
    if not total_sequence.isdigit():
        return None, "Total sequence must be numeric"
    if not store_id.isdigit():
        return None, "Store must be numeric"
    if not total_id:
        return None, "Missing total ID"
    if not business_date.isdigit():
        return None, "Business date must be YYYYMMDD"
    try:
        datetime.strptime(business_date, "%Y%m%d")
    except ValueError:
        return None, "Business date must be YYYYMMDD"
    amount = Decimal(amount_text).scaleb(-4)
    if sign == "-":
        amount = -amount
    return (
        {
            "line_id": line_id,
            "source": source,
            "sign": sign,
            "amount": amount,
            "total_sequence": str(int(total_sequence)),
            "store_id": str(int(store_id)),
            "business_date": f"{business_date[:4]}-{business_date[4:6]}-{business_date[6:]}",
            "total_id": total_id,
            "references": references,
            "raw_record": line,
        },
        None,
    )
