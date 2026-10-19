"""Oracle RPM promotion-detail transform for the ReSA promotion reference file."""

from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from apps.request_body import read_limited_body
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/reference-imports/rpm-promotions", tags=["ReSA references"])
MAX_PROMOTION_FILE_BYTES = 25 * 1024 * 1024
SOURCE_FIELDS = 12


@dataclass(frozen=True)
class PromotionTransform:
    output: bytes
    record_count: int
    input_count: int


def transform_rpm_promotions(payload: bytes) -> PromotionTransform:
    """Map RPM prmdtldm rows to unique ReSA Promotion|Component (offer ID) rows.

    RPM's dimension extract is pipe-delimited and headerless. ReSA defines the output
    as Promotion (Number(10)) and Component (Number(10), Pricing offer ID).
    """
    try:
        content = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("RPM promotion extract must be UTF-8 text") from exc
    if "\x00" in content:
        raise ValueError("RPM promotion extract contains a NUL byte")

    seen_source: set[tuple[str, str, str]] = set()
    output_pairs: set[tuple[str, str]] = set()
    input_count = 0
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        if not raw_line.strip():
            continue
        input_count += 1
        fields = raw_line.split("|")
        if len(fields) != SOURCE_FIELDS:
            raise ValueError(f"Line {line_number}: expected 12 fields in RPM prmdtldm extract")
        fields = [field.strip() for field in fields]
        detail_id, promotion_id, event_id = fields[:3]
        if not _numeric_identifier(detail_id) or not _numeric_identifier(promotion_id):
            raise ValueError(f"Line {line_number}: promotion and component IDs must be numeric")
        if not _numeric_identifier(event_id, sentinels={"-1", "-2"}):
            raise ValueError(f"Line {line_number}: event ID must be numeric (use -2 when absent)")
        if not fields[3].isdigit() or len(fields[3]) > 10:
            raise ValueError(f"Line {line_number}: promotion trigger type ID must be a 10-digit number")
        if not fields[4] or len(fields[4]) > 6:
            raise ValueError(
                f"Line {line_number}: promotion source is required and limited to 6 characters"
            )
        if not fields[5] or len(fields[5]) > 10:
            raise ValueError(
                f"Line {line_number}: promotion service type ID is required and limited to 10 characters"
            )
        if not fields[6] or len(fields[6]) > 10:
            raise ValueError(
                f"Line {line_number}: promotion format ID is required and limited to 10 characters"
            )
        try:
            datetime.strptime(fields[7], "%Y%m%d")
        except ValueError as exc:
            raise ValueError(f"Line {line_number}: begin date must use YYYYMMDD") from exc
        for value, maximum, label in (
            (fields[8], 160, "promotion detail description"),
            (fields[9], 120, "service type description"),
            (fields[10], 120, "format description"),
        ):
            if len(value) > maximum:
                raise ValueError(f"Line {line_number}: {label} exceeds {maximum} characters")
        if fields[11]:
            try:
                datetime.strptime(fields[11], "%Y%m%d")
            except ValueError as exc:
                raise ValueError(f"Line {line_number}: end date must use YYYYMMDD") from exc
        triple = (event_id, promotion_id, detail_id)
        if triple in seen_source:
            raise ValueError(f"Line {line_number}: duplicate event/promotion/component combination")
        seen_source.add(triple)
        output_pairs.add((promotion_id, detail_id))

    lines = [f"{promotion}|{component}" for promotion, component in sorted(output_pairs, key=_sort_pair)]
    output = ("\n".join(lines) + ("\n" if lines else "")).encode("ascii")
    return PromotionTransform(output, len(output_pairs), input_count)


def _numeric_identifier(value: str, sentinels: set[str] | None = None) -> bool:
    if value in (sentinels or {"-1"}):
        return True
    return value.isdigit() and len(value) <= 10


def _sort_pair(pair: tuple[str, str]) -> tuple[int, int]:
    return int(pair[0]), int(pair[1])


@router.post("/transform")
async def transform_rpm_promotion_file(
    request: Request,
    _: dict = Depends(require_role("it")),
):
    payload = await read_limited_body(request, MAX_PROMOTION_FILE_BYTES)
    try:
        result = transform_rpm_promotions(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=result.output,
        media_type="text/plain",
        headers={
            "Content-Disposition": 'attachment; filename="resa-promfile.txt"',
            "X-Input-Records": str(result.input_count),
            "X-Output-Records": str(result.record_count),
        },
    )
