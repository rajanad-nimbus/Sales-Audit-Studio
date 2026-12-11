"""HTTP endpoints for production operations and retention controls."""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from integrations.ontology.nimbus import audit
from model_base import utcnow
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.csv_export import csv_row
from apps.database_errors import violates_unique_constraint
from apps.operations.models import RetentionPolicy, RetentionRun
from apps.operations.month_retention import DATASET as MONTH_DATASET
from apps.operations.month_retention import dangling_references
from apps.operations.retention import (
    DATASETS,
    archive_retention_candidates,
    audit_retention_run,
    ensure_retention_records_are_unreferenced,
    lock_retention_policy,
    purge_retention_candidates,
    retention_candidates,
    retention_preview_candidates,
    retention_preview_token,
)
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/operations", tags=["Production operations"])
logger = logging.getLogger(__name__)
RETENTION_RUN_EXPORT_LIMIT = 50_000


class RetentionBody(BaseModel):
    retain_days: int
    archive_before_purge: bool = True


def view(row: RetentionPolicy) -> dict:
    return {
        "id": row.id,
        "dataset": row.dataset,
        "retain_days": row.retain_days,
        "archive_before_purge": row.archive_before_purge,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


@router.get("/retention")
async def list_retention(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it", "finance")),
) -> list[dict]:
    rows = (
        (await db.execute(select(RetentionPolicy).order_by(RetentionPolicy.dataset)))
        .scalars()
        .all()
    )
    return [view(row) for row in rows]


@router.put("/retention/{dataset}")
async def set_retention(
    dataset: str,
    body: RetentionBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
) -> dict:
    if (dataset not in DATASETS and dataset != MONTH_DATASET) or body.retain_days < 30:
        raise HTTPException(
            status_code=422,
            detail="Use a supported dataset and retain at least 30 days",
        )
    if dataset == "audit_events":
        raise HTTPException(
            status_code=409,
            detail="Audit events are append-only and hash-chained; retention policies cannot be changed.",
        )
    row = await lock_retention_policy(db, dataset)
    previous_settings = (
        {
            "retain_days": row.retain_days,
            "archive_before_purge": row.archive_before_purge,
        }
        if row is not None
        else None
    )
    if row is None:
        row = RetentionPolicy(
            id=str(uuid.uuid4()),
            dataset=dataset,
            retain_days=body.retain_days,
            archive_before_purge=body.archive_before_purge,
        )
        db.add(row)
    row.retain_days = body.retain_days
    row.archive_before_purge = body.archive_before_purge
    row.updated_by = user["user"] or "ontology.user"
    audit(
        db,
        "RETENTION_POLICY_UPDATED" if previous_settings is not None else "RETENTION_POLICY_CREATED",
        None,
        "RetentionPolicy",
        row.id,
        f"Retention policy for {dataset}: keep {body.retain_days} days",
        actor=row.updated_by,
        after={
            "previous_settings": previous_settings,
            "retain_days": row.retain_days,
            "archive_before_purge": row.archive_before_purge,
        },
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if previous_settings is None and violates_unique_constraint(
            exc,
            constraint_names={"retention_policies_dataset_key"},
            sqlite_messages={"UNIQUE constraint failed: retention_policies.dataset"},
        ):
            raise HTTPException(
                status_code=409,
                detail="Retention policy was created concurrently; retry the update",
            ) from exc
        raise
    await db.refresh(row)
    return view(row)


@router.get("/retention-dangling-references")
async def retention_dangling_references(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it")),
) -> dict:
    """References (exception links, adjustments, return links) whose transaction month was dropped."""
    return await dangling_references(db)


@router.get("/retention/{dataset}/preview")
async def preview_retention(
    dataset: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it")),
) -> dict:
    if dataset == MONTH_DATASET:
        raise HTTPException(
            status_code=409,
            detail="Transaction months are dropped whole by the daily retention job; there is no preview.",
        )
    if dataset not in DATASETS:
        raise HTTPException(status_code=404, detail="Unknown retention dataset")
    policy = (
        await db.execute(select(RetentionPolicy).where(RetentionPolicy.dataset == dataset))
    ).scalar_one_or_none()
    if policy is None:
        raise HTTPException(status_code=404, detail="Configure retention policy first")
    model, timestamp = DATASETS[dataset]
    cutoff = utcnow() - timedelta(days=policy.retain_days)
    record_ids, count, more_eligible = await retention_preview_candidates(
        db, model, timestamp, cutoff, dataset
    )
    return {
        "dataset": dataset,
        "cutoff": cutoff,
        "eligible_records": count,
        "batch_records": len(record_ids),
        "more_eligible": more_eligible,
        "preview_token": retention_preview_token(
            dataset,
            policy.retain_days,
            policy.archive_before_purge,
            cutoff,
            record_ids,
        ),
        "archive_before_purge": policy.archive_before_purge,
        "mode": "preview-only",
        "retention_supported": dataset != "audit_events",
    }


class RetentionRunBody(BaseModel):
    confirm_purge: bool = False
    preview_token: str | None = None
    preview_cutoff: datetime | None = None


@router.get("/retention/runs")
async def retention_runs(
    q: Annotated[str | None, Query(max_length=255)] = None,
    dataset: Annotated[str | None, Query(max_length=50)] = None,
    status: Annotated[str | None, Query(max_length=24)] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    format: Literal["json", "csv"] = "json",
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it")),
):
    filters = []
    if dataset:
        filters.append(RetentionRun.dataset == dataset)
    if status:
        filters.append(RetentionRun.status == status)
    normalized_query = (q or "").strip().lower()
    if normalized_query:
        filters.append(
            func.lower(RetentionRun.dataset).contains(normalized_query, autoescape=True)
            | func.lower(RetentionRun.id).contains(normalized_query, autoescape=True)
            | func.lower(RetentionRun.archive_location).contains(normalized_query, autoescape=True)
            | func.lower(RetentionRun.archive_hash).contains(normalized_query, autoescape=True)
            | func.lower(RetentionRun.error).contains(normalized_query, autoescape=True)
            | func.lower(RetentionRun.performed_by).contains(normalized_query, autoescape=True)
        )
    total = await db.scalar(select(func.count()).select_from(RetentionRun).where(*filters))
    ordered = (
        select(RetentionRun)
        .where(*filters)
        .order_by(RetentionRun.created_at.desc(), RetentionRun.id.desc())
    )
    if format == "csv":

        async def generate():
            yield csv_row(
                (
                    "run_id",
                    "dataset",
                    "retain_days",
                    "eligible_records",
                    "archived_records",
                    "purged_records",
                    "status",
                    "archive_location",
                    "archive_hash",
                    "error",
                    "performed_by",
                    "created_at",
                )
            )
            result = await db.stream(
                ordered.limit(RETENTION_RUN_EXPORT_LIMIT).execution_options(yield_per=1000)
            )
            try:
                async for (row,) in result:
                    yield csv_row(
                        (
                            row.id,
                            row.dataset,
                            row.retain_days,
                            row.eligible_records,
                            row.archived_records,
                            row.purged_records,
                            row.status,
                            row.archive_location,
                            row.archive_hash,
                            row.error,
                            row.performed_by,
                            row.created_at.isoformat(),
                        )
                    )
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="retention-runs.csv"',
                "X-Retention-Runs-Truncated": str(total > RETENTION_RUN_EXPORT_LIMIT).lower(),
            },
        )

    rows = (
        (await db.execute(ordered.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "dataset": row.dataset,
                "retain_days": row.retain_days,
                "eligible_records": row.eligible_records,
                "archived_records": row.archived_records,
                "purged_records": row.purged_records,
                "archive_location": row.archive_location,
                "archive_hash": row.archive_hash,
                "status": row.status,
                "error": row.error,
                "performed_by": row.performed_by,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
    }


@router.post("/retention/{dataset}/run")
async def execute_retention(
    dataset: str,
    body: RetentionRunBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
) -> dict:
    """Archive eligible records, then purge only when explicitly confirmed."""
    if dataset == MONTH_DATASET:
        raise HTTPException(
            status_code=409,
            detail="Transaction months are dropped whole by the daily retention job; there is no manual run.",
        )
    if dataset not in DATASETS:
        raise HTTPException(status_code=404, detail="Unknown retention dataset")
    if dataset == "audit_events":
        raise HTTPException(
            status_code=409,
            detail="Audit events are append-only and hash-chained; retention runs are disabled. Use the audit export to create a copy.",
        )
    policy = await lock_retention_policy(db, dataset, shared=True)
    if policy is None:
        raise HTTPException(status_code=409, detail="Configure retention policy before running it")
    model, timestamp = DATASETS[dataset]
    if (body.preview_token is None) != (body.preview_cutoff is None):
        raise HTTPException(
            status_code=422, detail="A retention preview token and cutoff are required together"
        )
    cutoff = body.preview_cutoff or utcnow() - timedelta(days=policy.retain_days)
    candidate_ids, _, eligible_count, has_more = await retention_candidates(
        db, model, timestamp, cutoff, dataset
    )
    if body.preview_token is not None:
        current_token = retention_preview_token(
            dataset,
            policy.retain_days,
            policy.archive_before_purge,
            cutoff,
            candidate_ids,
        )
        if current_token != body.preview_token:
            raise HTTPException(
                status_code=409,
                detail="Retention candidates or policy changed after preview. Preview again before continuing.",
            )
    run = RetentionRun(
        id=str(uuid.uuid4()),
        dataset=dataset,
        retain_days=policy.retain_days,
        eligible_records=eligible_count,
        archived_records=0,
        purged_records=0,
        status="Succeeded",
        performed_by=user["user"] or "ontology.user",
    )
    if not candidate_ids:
        db.add(run)
        audit_retention_run(db, run, dataset)
        await db.commit()
        return {"run_id": run.id, "eligible_records": 0, "message": "No records eligible"}
    archive_path = None
    archive_hash = None
    commit_started = False
    run_id = run.id
    try:
        if policy.archive_before_purge:
            (
                archive_path,
                archive_hash,
                record_ids,
                archive_has_more,
            ) = await archive_retention_candidates(db, dataset, model, timestamp, candidate_ids)
            eligible_count = len(record_ids)
            has_more = has_more or archive_has_more
        else:
            record_ids = candidate_ids
        run.eligible_records = eligible_count
        if body.confirm_purge:
            await ensure_retention_records_are_unreferenced(db, dataset, record_ids)
        if archive_path is not None:
            run.archived_records = eligible_count
            run.archive_location = str(archive_path)
            run.archive_hash = archive_hash
        if body.confirm_purge:
            run.purged_records = await purge_retention_candidates(db, model, record_ids, dataset)
        db.add(run)
        audit_retention_run(db, run, dataset)
        await db.flush()
        commit_started = True
        await db.commit()
    except BaseException:
        if archive_path is not None:
            if commit_started:
                logger.warning(
                    "Retention commit outcome is unknown for run %s; archive retained at %s",
                    run_id,
                    archive_path,
                    exc_info=True,
                )
            else:
                archive_path.unlink(missing_ok=True)
        raise
    return {
        "run_id": run.id,
        "eligible_records": eligible_count,
        "archived_records": run.archived_records,
        "purged_records": run.purged_records,
        "archive_location": run.archive_location,
        "archive_hash": run.archive_hash,
        "purge_confirmed": body.confirm_purge,
        "more_eligible": has_more,
    }
