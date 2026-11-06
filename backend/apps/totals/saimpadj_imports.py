"""Staged intake for Oracle ReSA external total adjustments (IntCon000047)."""

import hashlib
import uuid

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.request_body import read_limited_body
from apps.security.authentication import require_role
from apps.store_days.models import StoreDay
from apps.totals.models import ExternalTotalAdjustment, ExternalTotalAdjustmentImport
from apps.totals.saimpadj import parse_saimpadj

router = APIRouter(
    prefix="/api/total-adjustment-imports/saimpadj", tags=["External total adjustments"]
)
MAX_IMPORT_BYTES = 25 * 1024 * 1024
LOOKUP_CHUNK_SIZE = 400


async def stage_saimpadj_import(db: AsyncSession, payload: bytes, actor: str) -> dict:
    """Persist parseable adjustment rows separately from audited declared totals."""
    try:
        parsed = parse_saimpadj(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    source_sha256 = hashlib.sha256(payload).hexdigest()
    existing_import = await db.scalar(
        select(ExternalTotalAdjustmentImport.id).where(
            ExternalTotalAdjustmentImport.source_sha256 == source_sha256
        )
    )
    if existing_import:
        raise HTTPException(status_code=409, detail="This SAIMPADJ file was already imported")

    rejects = list(parsed.rejects)
    keys = sorted({(row["store_id"], row["business_date"]) for row in parsed.records})
    existing_days: set[tuple[str, str]] = set()
    for offset in range(0, len(keys), LOOKUP_CHUNK_SIZE):
        key_chunk = keys[offset : offset + LOOKUP_CHUNK_SIZE]
        days = (
            (
                await db.execute(
                    select(StoreDay)
                    .where(tuple_(StoreDay.store_id, StoreDay.business_date).in_(key_chunk))
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        existing_days.update((day.store_id, day.business_date) for day in days)

    staged = []
    for row in parsed.records:
        if (row["store_id"], row["business_date"]) not in existing_days:
            rejects.append(
                {
                    "line_id": row["line_id"],
                    "reason": "Store Day not found",
                    "raw_record": row["raw_record"],
                }
            )
            continue
        staged.append(row)

    import_id = str(uuid.uuid4())
    rejected_count = len(rejects)
    status = (
        "Needs Mapping"
        if staged and not rejects
        else "Partially Rejected"
        if staged
        else "Rejected"
    )
    import_row = ExternalTotalAdjustmentImport(
        id=import_id,
        header_timestamp=parsed.header_timestamp,
        source_sha256=source_sha256,
        record_count=len(parsed.records) + len(parsed.rejects),
        staged_count=len(staged),
        rejected_count=rejected_count,
        status=status,
        rejects=rejects,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(import_row)
    for row in staged:
        references = row["references"]
        db.add(
            ExternalTotalAdjustment(
                id=str(uuid.uuid4()),
                import_id=import_id,
                line_id=row["line_id"],
                source_system=row["source"],
                sign=row["sign"],
                amount=row["amount"],
                total_sequence=row["total_sequence"],
                store_id=row["store_id"],
                business_date=row["business_date"],
                total_id=row["total_id"],
                reference_1=references[0],
                reference_2=references[1],
                reference_3=references[2],
                status="Unmapped",
            )
        )
    audit(
        db,
        "SAIMPADJ_IMPORTED",
        None,
        "ExternalTotalAdjustmentImport",
        import_id,
        f"Staged {len(staged)} external total adjustment(s); rejected {rejected_count}; total mapping is pending.",
        actor=actor,
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail="This SAIMPADJ file was already imported"
        ) from exc
    return {
        "import_id": import_id,
        "status": status,
        "record_count": import_row.record_count,
        "staged_count": len(staged),
        "rejected_count": rejected_count,
        "reject_download_url": f"/api/total-adjustment-imports/saimpadj/{import_id}/rejects"
        if rejects
        else None,
        "rejects": [{"line_id": item["line_id"], "reason": item["reason"]} for item in rejects],
        "total_rows_status": "Unmapped",
    }


def render_saimpadj_rejects(header_timestamp: str, rejects: list[dict]) -> bytes:
    """Build a fixed-width reject file of raw rejected details for operator correction."""
    lines = [f"FHEAD{1:010d}IMPA{header_timestamp}"]
    for line_id, row in enumerate(rejects, start=2):
        raw = row["raw_record"]
        lines.append(f"FDETL{line_id:010d}{raw[15:]}")
    lines.append(f"FTAIL{len(lines) + 1:010d}{len(rejects):010d}")
    return ("\n".join(lines) + "\n").encode("ascii")


@router.post("")
async def import_saimpadj(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
):
    payload = await read_limited_body(request, MAX_IMPORT_BYTES)
    return await stage_saimpadj_import(db, payload, user["user"] or "it")


@router.get("/{import_id}/rejects")
async def saimpadj_reject_file(
    import_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it")),
):
    row = await db.get(ExternalTotalAdjustmentImport, import_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SAIMPADJ import not found")
    if not row.rejects:
        raise HTTPException(status_code=404, detail="This SAIMPADJ import has no rejected rows")
    body = render_saimpadj_rejects(row.header_timestamp, row.rejects)
    return Response(
        content=body,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="saimpadj-{import_id}.rej"'},
    )


@router.get("/{import_id}")
async def saimpadj_import_status(
    import_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it", "finance")),
):
    row = await db.get(ExternalTotalAdjustmentImport, import_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SAIMPADJ import not found")
    return {
        "import_id": row.id,
        "header_timestamp": row.header_timestamp,
        "source_sha256": row.source_sha256,
        "record_count": row.record_count,
        "staged_count": row.staged_count,
        "rejected_count": row.rejected_count,
        "status": row.status,
        "unmapped_count": row.staged_count,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(),
    }
