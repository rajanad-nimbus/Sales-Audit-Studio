"""Downstream export: destinations, incremental idempotent batches, signed delivery, acknowledgment tracking."""

import hashlib
import logging
import os
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import httpx
from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.csv_export import csv_table
from apps.database_errors import violates_unique_constraint
from apps.exports.batch_state import batch_view as batch_view
from apps.exports.batch_state import mark_delivered as mark_delivered
from apps.exports.catalog import DATASETS as DATASETS
from apps.exports.delivery import (
    deliver as perform_delivery,
)
from apps.exports.delivery import (
    render as render,
)
from apps.exports.delivery import (
    sign as sign,
)
from apps.exports.delivery import (
    sign_envelope as sign_envelope,
)
from apps.exports.delivery import (
    valid_signature as valid_signature,
)
from apps.exports.destinations import (
    _is_duplicate_destination_name as _is_duplicate_destination_name,
)
from apps.exports.destinations import (
    dest_view as dest_view,
)
from apps.exports.destinations import (
    ensure_defaults as ensure_destination_defaults,
)
from apps.exports.destinations import (
    router as destinations_router,
)
from apps.exports.destinations import (
    webhook_origin as webhook_origin,
)
from apps.exports.formats import extension, media_type
from apps.exports.inventory_reservations import build_inventory_reservations
from apps.exports.models import ExportBatch, ExportDestination, TestSinkReceipt
from apps.exports.poslog import build_poslog
from apps.exports.reservations import (
    _is_export_reservation_conflict as _is_export_reservation_conflict,
)
from apps.exports.reservations import (
    reserve_export_batch as reserve_export_batch,
)
from apps.exports.resolution_routes import (
    cancel_batch as cancel_batch,
)
from apps.exports.resolution_routes import (
    reconcile_failed_batch as reconcile_failed_batch,
)
from apps.exports.resolution_routes import (
    recover_interrupted_batch as recover_interrupted_batch,
)
from apps.exports.resolution_routes import (
    resolve_failed_export as resolve_failed_export,
)
from apps.exports.resolution_routes import (
    router as resolution_router,
)
from apps.exports.rms_posu import build_rms_posu
from apps.exports.schemas import (
    AckIn,
    RunIn,
)
from apps.exports.schemas import (
    FailedExportResolution as FailedExportResolution,
)
from apps.exports.schemas import (
    InterruptedExportRecovery as InterruptedExportRecovery,
)
from apps.exports.selection import (
    MAX_BATCH,
    SCOPES,
    build,
    summarize,
)
from apps.exports.selection import (
    classify_backpost as classify_backpost,
)
from apps.exports.selection import (
    closed_case_context as closed_case_context,
)
from apps.exports.selection import (
    prior_exported_days as prior_exported_days,
)
from apps.exports.settings import SINK_SECRET, sink_secret, test_sink_enabled
from apps.exports.sim_revisions import build_sim_revisions
from apps.exports.tracking import tracking_page as tracking_page
from apps.exports.tracking_routes import router as tracking_router
from apps.exports.tracking_routes import tracking as tracking
from apps.ingest.manifests import validate_business_date
from apps.request_body import read_limited_body
from apps.security.authentication import require_role
from apps.system.options import export_unit_of_work

router = APIRouter(prefix="/api/exports")
router.include_router(destinations_router)
router.include_router(resolution_router)
router.include_router(tracking_router)
EXPORT_DIR = Path(os.getenv("NIMBUS_EXPORT_DIR", "/app/exports"))
MAX_SINK_BODY_BYTES = 25 * 1024 * 1024
logger = logging.getLogger(__name__)


async def deliver(
    destination: ExportDestination,
    batch: ExportBatch,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Deliver using the configured export root and optional shared HTTP client."""
    await perform_delivery(destination, batch, client, EXPORT_DIR)


async def require_test_sink_enabled() -> None:
    if not test_sink_enabled():
        raise HTTPException(status_code=404, detail="Not found")


def _is_sink_receipt_conflict(exc: IntegrityError) -> bool:
    return violates_unique_constraint(
        exc,
        constraint_names={"test_sink_receipts_pkey"},
        sqlite_messages={"UNIQUE constraint failed: test_sink_receipts.idempotency_key"},
    )


async def finish_delivery(
    db: AsyncSession, batch: ExportBatch, dest_name: str, *, retrying: bool
) -> dict:
    """Persist a delivery result only while this attempt still owns the batch."""
    result = (
        await db.execute(
            update(ExportBatch)
            .where(
                ExportBatch.id == batch.id,
                ExportBatch.status == "Pending",
                ExportBatch.delivery_attempt_id == batch.delivery_attempt_id,
            )
            .values(
                status=batch.status,
                sent_at=batch.sent_at,
                acked_at=batch.acked_at,
                response_code=batch.response_code,
                response_ref=batch.response_ref,
                error=batch.error,
                delivery_attempt_id=None,
            )
            .returning(ExportBatch.id)
        )
    ).scalar_one_or_none()
    if result is None:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Delivery attempt was superseded; reconcile the downstream outcome",
        )
    if batch.status in ("Sent", "Acknowledged"):
        await mark_delivered(db, batch.id)
    event = (
        "EXPORT_RETRIED"
        if retrying
        else {"Acknowledged": "EXPORT_ACKNOWLEDGED", "Sent": "EXPORT_SENT"}.get(
            batch.status, "EXPORT_FAILED"
        )
    )
    audit(
        db,
        event,
        None,
        "ExportBatch",
        batch.id,
        f"Export to '{dest_name}' {batch.status.lower()}"
        + (f": {batch.error}" if batch.error else ""),
        actor="export-service",
    )
    await db.commit()
    return batch_view(batch, dest_name)


@router.get("/datasets")
async def datasets(_: dict = Depends(require_role("finance", "it"))):
    return [{"key": k, "description": v} for k, v in DATASETS.items()]


async def ensure_defaults(db):
    """Compatibility wrapper for initializing default export destinations."""
    await ensure_destination_defaults(
        db, test_sink_enabled=test_sink_enabled(), sink_secret=sink_secret()
    )


@router.post("/run")
async def run_export(
    body: RunIn,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
    request: Request = None,
):
    dest = await validate_export_request(body, db)
    actor = user["user"] or "demo.user"
    await validate_audit_export_claim(body, dest, db)
    if body.dataset == "inventory_reservations" and body.dry_run:
        records, _, _, _ = await build_inventory_reservations(db, dest, body.scope)
        return {
            "dry_run": True,
            "count": len(records),
            "sample": records[:3],
            "capped_at": MAX_BATCH,
            "waiting": summarize(records),
            "file_unit": {
                "store_id": records[0]["store_id"] if records else None,
                "business_date": records[0]["business_date"] if records else None,
            },
            "preview_note": "Preview shows the next eligible store/day ORIN file.",
            "scope": body.scope,
        }
    if body.dataset == "inventory_reservations" and not body.dry_run:
        return await run_inventory_reservation_exports(body, dest, db, actor, request)
    if body.dataset == "rms_posu" and body.dry_run:
        records, _, _, _ = await build_rms_posu(db, dest, body.scope)
        return {
            "dry_run": True,
            "count": len(records),
            "sample": records[:3],
            "capped_at": MAX_BATCH,
            "waiting": summarize(records),
            "file_unit": {
                "store_id": records[0]["store_id"] if records else None,
                "business_date": records[0]["business_date"] if records else None,
            },
            "preview_note": "Preview shows the next eligible store/day RMS POSU file.",
            "scope": body.scope,
        }
    if body.dataset == "oracle_poslog" and body.dry_run:
        records, _, _, _ = await build_poslog(db, dest, body.scope)
        return {
            "dry_run": True,
            "count": len(records),
            "sample": records[:3],
            "capped_at": 5000,
            "waiting": summarize(records),
            "file_unit": {
                "store_id": records[0]["store_id"] if records else None,
                "business_date": records[0]["business_date"] if records else None,
            },
            "preview_note": "Preview shows eligible POSLog transactions for one Store Day.",
            "scope": body.scope,
        }
    if body.dataset == "oracle_poslog" and not body.dry_run:
        return await run_poslog_exports(body, dest, db, actor, request)
    if body.dataset == "rms_posu" and not body.dry_run:
        return await run_rms_posu_exports(body, dest, db, actor, request)
    if body.dataset == "sim_revisions" and body.dry_run:
        records, _, _, _ = await build_sim_revisions(db, dest, body.scope)
        return {
            "dry_run": True,
            "count": len(records),
            "sample": records[:3],
            "capped_at": MAX_BATCH,
            "waiting": summarize(records),
            "file_unit": {
                "store_id": records[0]["store_id"] if records else None,
                "business_date": records[0]["business_date"] if records else None,
            },
            "preview_note": "Preview shows the next eligible store/day SIMT file.",
            "scope": body.scope,
        }
    if body.dataset == "sim_revisions" and not body.dry_run:
        return await run_sim_revision_exports(body, dest, db, actor, request)
    records, items, r_from, r_to = await build(
        db,
        dest,
        body.dataset,
        body.scope,
        lock_cases=not body.dry_run,
    )
    everything = summarize(records)
    if body.dry_run and body.scope != "all" and body.dataset != "audit":
        unscoped_records, _, _, _ = await build(db, dest, body.dataset)
        everything = summarize(unscoped_records)  # preview is capped at MAX_BATCH
    if body.dry_run:
        return {
            "dry_run": True,
            "count": len(records),
            "sample": records[:3],
            "capped_at": MAX_BATCH,
            "waiting": everything,
            "scope": body.scope,
        }
    if not records:
        return {
            "dry_run": False,
            "count": 0,
            "message": "Nothing new to export."
            if body.scope == "all"
            else f"Nothing waiting in the '{body.scope}' scope.",
        }
    b = await reserve_export_batch(db, body, dest, actor, records, items, r_from, r_to)
    client = getattr(request.app.state, "export_http_client", None) if request else None
    if client is None:
        await deliver(dest, b)
    else:
        await deliver(dest, b, client)
    return await finish_delivery(db, b, dest.name, retrying=False)


async def run_inventory_reservation_exports(body, destination, db, actor, request):
    """Deliver each Oracle ORIN file as its own store/day unit of work."""
    delivered = []
    for _ in range(100):
        records, items, range_from, range_to = await build_inventory_reservations(
            db, destination, body.scope
        )
        if not records:
            break
        batch = await reserve_export_batch(
            db,
            body,
            destination,
            actor,
            records,
            items,
            range_from,
            range_to,
        )
        client = getattr(request.app.state, "export_http_client", None) if request else None
        if client is None:
            await perform_delivery(destination, batch, None, EXPORT_DIR)
        else:
            await perform_delivery(destination, batch, client, EXPORT_DIR)
        result = await finish_delivery(db, batch, destination.name, retrying=False)
        delivered.append(result)
        if result["status"] == "Failed":
            break
    if not delivered:
        return {
            "dry_run": False,
            "count": 0,
            "message": "Nothing new to export.",
        }
    statuses = {row["status"] for row in delivered}
    status = "Failed" if "Failed" in statuses else "Sent" if "Sent" in statuses else "Acknowledged"
    record_count = sum(row["record_count"] for row in delivered)
    message = f"Delivered {record_count} inventory reservation record(s) in {len(delivered)} ORIN file(s)."
    if len(delivered) == 100:
        message += " More store days may remain; run the export again."
    return {
        "dry_run": False,
        "status": status,
        "record_count": record_count,
        "batch_count": len(delivered),
        "batches": delivered,
        "message": message,
    }


async def run_rms_posu_exports(body, destination, db, actor, request):
    """Deliver every eligible POSU file as its own store/day unit of work."""
    delivered = []
    for _ in range(100):
        records, items, range_from, range_to = await build_rms_posu(db, destination, body.scope)
        if not records:
            break
        batch = await reserve_export_batch(
            db, body, destination, actor, records, items, range_from, range_to
        )
        client = getattr(request.app.state, "export_http_client", None) if request else None
        if client is None:
            await deliver(destination, batch)
        else:
            await deliver(destination, batch, client)
        result = await finish_delivery(db, batch, destination.name, retrying=False)
        delivered.append(result)
        if result["status"] == "Failed":
            break
    if not delivered:
        return {"dry_run": False, "count": 0, "message": "Nothing new to export."}
    statuses = {row["status"] for row in delivered}
    status = "Failed" if "Failed" in statuses else "Sent" if "Sent" in statuses else "Acknowledged"
    record_count = sum(row["record_count"] for row in delivered)
    message = (
        f"Delivered {record_count} RMS POSU item rollup(s) in {len(delivered)} store/day file(s)."
    )
    if len(delivered) == 100:
        message += " More store days may remain; run the export again."
    return {
        "dry_run": False,
        "status": status,
        "record_count": record_count,
        "batch_count": len(delivered),
        "batches": delivered,
        "message": message,
    }


async def run_poslog_exports(body, destination, db, actor, request):
    """Deliver each POSLog XML payload as one Store Day unit."""
    delivered = []
    for _ in range(100):
        records, items, range_from, range_to = await build_poslog(db, destination, body.scope)
        if not records:
            break
        batch = await reserve_export_batch(
            db, body, destination, actor, records, items, range_from, range_to
        )
        client = getattr(request.app.state, "export_http_client", None) if request else None
        if client is None:
            await deliver(destination, batch)
        else:
            await deliver(destination, batch, client)
        result = await finish_delivery(db, batch, destination.name, retrying=False)
        delivered.append(result)
        if result["status"] == "Failed":
            break
    if not delivered:
        return {"dry_run": False, "count": 0, "message": "Nothing new to export."}
    statuses = {row["status"] for row in delivered}
    status = "Failed" if "Failed" in statuses else "Sent" if "Sent" in statuses else "Acknowledged"
    record_count = sum(row["record_count"] for row in delivered)
    message = f"Delivered {record_count} POSLog line(s) in {len(delivered)} Store Day file(s)."
    if len(delivered) == 100:
        message += " More store days may remain; run the export again."
    return {
        "dry_run": False,
        "status": status,
        "record_count": record_count,
        "batch_count": len(delivered),
        "batches": delivered,
        "message": message,
    }


async def run_sim_revision_exports(body, destination, db, actor, request):
    """Publish approved quantity revisions as separate atomic store/day SIMT files."""
    delivered = []
    for _ in range(100):
        records, items, range_from, range_to = await build_sim_revisions(
            db, destination, body.scope
        )
        if not records:
            break
        batch = await reserve_export_batch(
            db, body, destination, actor, records, items, range_from, range_to
        )
        client = getattr(request.app.state, "export_http_client", None) if request else None
        if client is None:
            await deliver(destination, batch)
        else:
            await deliver(destination, batch, client)
        result = await finish_delivery(db, batch, destination.name, retrying=False)
        delivered.append(result)
        if result["status"] == "Failed":
            break
    if not delivered:
        return {"dry_run": False, "count": 0, "message": "Nothing new to export."}
    statuses = {row["status"] for row in delivered}
    status = "Failed" if "Failed" in statuses else "Sent" if "Sent" in statuses else "Acknowledged"
    record_count = sum(row["record_count"] for row in delivered)
    message = f"Delivered {record_count} SIMT revision(s) in {len(delivered)} store/day file(s)."
    if len(delivered) == 100:
        message += " More store days may remain; run the export again."
    return {
        "dry_run": False,
        "status": status,
        "record_count": record_count,
        "batch_count": len(delivered),
        "batches": delivered,
        "message": message,
    }


async def auto_export_valid_transactions(
    db: AsyncSession,
    request: Request | None = None,
    store_ids: list[str] | set[str] | None = None,
) -> list[dict]:
    """Deliver validated transaction batches after reconciliation commits in Transaction mode."""
    if await export_unit_of_work(db) != "Transaction":
        return []
    destinations = (
        (
            await db.execute(
                select(ExportDestination)
                .where(ExportDestination.enabled.is_(True))
                .order_by(ExportDestination.name, ExportDestination.id)
            )
        )
        .scalars()
        .all()
    )
    destination_refs = [(destination.id, destination.name) for destination in destinations]
    summaries = []
    for destination_id, destination_name in destination_refs:
        destination = (
            await db.execute(
                select(ExportDestination)
                .where(
                    ExportDestination.id == destination_id,
                    ExportDestination.enabled.is_(True),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if destination is None:
            continue
        records_sent = 0
        batches = 0
        failed_batches = 0
        try:
            while True:
                records, items, r_from, r_to = await build(
                    db,
                    destination,
                    "audited_transactions",
                    lock_cases=True,
                    store_ids=store_ids,
                )
                if not records:
                    break
                body = RunIn(
                    destination_id=destination.id,
                    dataset="audited_transactions",
                    scope="all",
                )
                batch = await reserve_export_batch(
                    db,
                    body,
                    destination,
                    "export-service",
                    records,
                    items,
                    r_from,
                    r_to,
                )
                client = getattr(request.app.state, "export_http_client", None) if request else None
                if client is None:
                    await deliver(destination, batch)
                else:
                    await deliver(destination, batch, client)
                result = await finish_delivery(db, batch, destination.name, retrying=False)
                batches += 1
                records_sent += len(records)
                failed_batches += result["status"] == "Failed"
                if len(records) < MAX_BATCH:
                    break
        except Exception as exc:
            await db.rollback()
            logger.exception(
                "Automatic transaction export failed for destination %s", destination_id
            )
            audit(
                db,
                "AUTO_EXPORT_PREPARATION_FAILED",
                None,
                "ExportDestination",
                destination_id,
                f"Automatic transaction export could not prepare a batch ({type(exc).__name__})",
                actor="export-service",
            )
            await db.commit()
            summaries.append(
                {
                    "destination": destination_name,
                    "batches": batches,
                    "records": records_sent,
                    "failed_batches": failed_batches,
                    "preparation_error": type(exc).__name__,
                }
            )
            continue
        summaries.append(
            {
                "destination": destination_name,
                "batches": batches,
                "records": records_sent,
                "failed_batches": failed_batches,
            }
        )
    return summaries


async def validate_export_request(body: RunIn, db: AsyncSession) -> ExportDestination:
    """Validate dataset, scope, and destination before preparing an export."""
    if body.dataset not in DATASETS:
        raise HTTPException(status_code=400, detail="Unknown dataset")
    if body.scope not in SCOPES:
        raise HTTPException(status_code=400, detail=f"scope must be one of {SCOPES}")
    destination_query = select(ExportDestination).where(ExportDestination.id == body.destination_id)
    if not body.dry_run:
        # Serialize delivery claims against destination toggles and audit range allocation.
        destination_query = destination_query.with_for_update()
    destination = (await db.execute(destination_query)).scalar_one_or_none()
    if destination is None:
        raise HTTPException(status_code=404, detail="Destination not found")
    if not destination.enabled:
        raise HTTPException(status_code=409, detail="Destination is disabled")
    if body.dataset in {"inventory_reservations", "rms_posu", "sim_revisions"} and (
        destination.kind != "file" or destination.format != "flat"
    ):
        raise HTTPException(
            status_code=422,
            detail="Oracle ORIN, RMS POSU, and SIMT datasets require a flat-file destination.",
        )
    if body.dataset == "uar_totals" and (
        destination.kind != "file"
        or destination.format != "csv"
        or (destination.config or {}).get("target_application") != "UAR"
        or (destination.config or {}).get("uar_usage_type")
        not in {"Lottery", "Bank Deposit", "Money Order", "Credit Card"}
    ):
        raise HTTPException(
            status_code=422,
            detail="UAR exports require a CSV file destination with a configured UAR usage type.",
        )
    if body.dataset.startswith("sagetref_") and (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="SAGETREF references require a flat-file destination targeted to sales audit.",
        )
    if body.dataset == "oracle_poslog" and (
        destination.kind != "file"
        or destination.format != "xml"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Oracle POSLog exports require an XML file destination targeted to sales audit.",
        )
    if (
        body.dataset == "rms_posu"
        and (destination.config or {}).get("target_application", "generic") != "RMS"
    ):
        raise HTTPException(
            status_code=422,
            detail="RMS POSU exports require a destination targeted to Oracle RMS.",
        )
    if (
        body.dataset == "sim_revisions"
        and (destination.config or {}).get("target_application") != "SIM"
    ):
        raise HTTPException(
            status_code=422,
            detail="SIMT exports require a destination targeted to Oracle SIM.",
        )
    return destination


async def validate_audit_export_claim(
    body: RunIn, destination: ExportDestination, db: AsyncSession
) -> None:
    """Prevent a second audit range while a prior batch remains unresolved."""
    if body.dataset != "audit" or body.dry_run:
        return
    outstanding = (
        await db.execute(
            select(ExportBatch.id)
            .where(
                ExportBatch.destination_id == destination.id,
                ExportBatch.dataset == "audit",
                ExportBatch.status.in_(["Pending", "Failed"]),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if outstanding:
        raise HTTPException(
            status_code=409,
            detail="An audit export is pending or failed; resolve the existing batch first",
        )


@router.get("/batches")
async def batches(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    rows = (
        await db.execute(
            select(ExportBatch, ExportDestination.name)
            .join(ExportDestination, ExportDestination.id == ExportBatch.destination_id)
            .order_by(ExportBatch.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [batch_view(b, n) for b, n in rows]


def batch_history_filters(
    destination_id: str | None,
    dataset: str | None,
    status: str | None,
    query: str | None,
    start: str | None,
    end: str | None,
) -> list:
    filters = []
    if destination_id:
        filters.append(ExportBatch.destination_id == destination_id)
    if dataset:
        filters.append(ExportBatch.dataset == dataset)
    if status:
        filters.append(ExportBatch.status == status)
    if query:
        filters.append(
            or_(
                ExportBatch.id.icontains(query, autoescape=True),
                ExportBatch.response_ref.icontains(query, autoescape=True),
                ExportBatch.error.icontains(query, autoescape=True),
            )
        )
    for value, lower_bound in ((start, True), (end, False)):
        if not value:
            continue
        try:
            validate_business_date(value)
            day = date.fromisoformat(value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        boundary = datetime.combine(day, time.min, tzinfo=UTC)
        filters.append(
            ExportBatch.created_at >= boundary
            if lower_bound
            else ExportBatch.created_at < boundary + timedelta(days=1)
        )
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="start must be on or before end")
    return filters


async def batch_history_page(db, filters: list, offset: int, limit: int):
    rows = (
        await db.execute(
            select(ExportBatch, ExportDestination.name)
            .join(ExportDestination, ExportDestination.id == ExportBatch.destination_id)
            .where(*filters)
            .order_by(ExportBatch.created_at.desc(), ExportBatch.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    has_more = len(rows) > limit
    return [batch_view(batch, destination) for batch, destination in rows[:limit]], has_more


@router.get("/batches/history")
async def batch_history(
    destination_id: str | None = Query(None, min_length=1, max_length=36),
    dataset: str | None = Query(None, min_length=1, max_length=30),
    status: str | None = Query(None, pattern="^(Pending|Sent|Acknowledged|Failed)$"),
    q: str | None = Query(None, min_length=1, max_length=120),
    start: str | None = Query(None, min_length=10, max_length=10),
    end: str | None = Query(None, min_length=10, max_length=10),
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(50, ge=10, le=200),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    if dataset and dataset not in DATASETS:
        raise HTTPException(status_code=400, detail="Unknown dataset")
    items, has_more = await batch_history_page(
        db,
        batch_history_filters(destination_id, dataset, status, q, start, end),
        (page - 1) * page_size,
        page_size,
    )
    return {"items": items, "page": page, "page_size": page_size, "has_more": has_more}


@router.get("/batches/history.csv")
async def export_batch_history(
    destination_id: str | None = Query(None, min_length=1, max_length=36),
    dataset: str | None = Query(None, min_length=1, max_length=30),
    status: str | None = Query(None, pattern="^(Pending|Sent|Acknowledged|Failed)$"),
    q: str | None = Query(None, min_length=1, max_length=120),
    start: str | None = Query(None, min_length=10, max_length=10),
    end: str | None = Query(None, min_length=10, max_length=10),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    if dataset and dataset not in DATASETS:
        raise HTTPException(status_code=400, detail="Unknown dataset")
    filters = batch_history_filters(destination_id, dataset, status, q, start, end)
    exported, offset, has_more = [], 0, True
    chunk_size, max_rows = 1000, 50_000
    while has_more and len(exported) < max_rows:
        items, has_more = await batch_history_page(db, filters, offset, chunk_size)
        exported.extend(items)
        offset += chunk_size
        if not items:
            break
    truncated = has_more and len(exported) >= max_rows
    rows = [
        [
            item["created_at"],
            item["destination"],
            item["dataset"],
            item["record_count"],
            item["status"],
            item["response_ref"] or "",
            item["payload_hash"] or "",
            item["error"] or "",
            item["retries"],
            item["backposted_count"],
            item["created_by"],
        ]
        for item in exported[:max_rows]
    ]
    return Response(
        csv_table(
            [
                "Created at",
                "Destination",
                "Dataset",
                "Records",
                "Status",
                "Receiver reference",
                "Payload hash",
                "Error",
                "Retries",
                "Back-posted records",
                "Created by",
            ],
            rows,
        ),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=export-history.csv",
            "X-Export-History-Truncated": "true" if truncated else "false",
        },
    )


@router.get("/batches/{batch_id}/payload")
async def payload(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    from fastapi.responses import Response

    b = (
        await db.execute(select(ExportBatch).where(ExportBatch.id == batch_id))
    ).scalar_one_or_none()
    if not b or b.payload is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    d = (
        await db.execute(select(ExportDestination).where(ExportDestination.id == b.destination_id))
    ).scalar_one()
    return Response(
        b.payload,
        media_type=media_type(d.format),
        headers={
            "Content-Disposition": f"attachment; filename={b.dataset}-{b.id[:8]}.{extension(d.format)}"
        },
    )


@router.post("/batches/{batch_id}/retry")
async def retry(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
    request: Request = None,
):
    b = (
        await db.execute(select(ExportBatch).where(ExportBatch.id == batch_id))
    ).scalar_one_or_none()
    if not b:
        raise HTTPException(status_code=404, detail="Batch not found")
    if b.status != "Failed":
        raise HTTPException(status_code=409, detail=f"Batch is {b.status}")
    dest = (
        await db.execute(
            select(ExportDestination)
            .where(ExportDestination.id == b.destination_id)
            .with_for_update()
        )
    ).scalar_one()
    if not dest.enabled:
        raise HTTPException(status_code=409, detail="Destination is disabled")
    claimed = (
        await db.execute(
            update(ExportBatch)
            .where(ExportBatch.id == batch_id, ExportBatch.status == "Failed")
            .values(
                status="Pending",
                retries=ExportBatch.retries + 1,
                delivery_attempt_id=str(uuid.uuid4()),
                attempt_started_at=utcnow(),
            )
            .returning(ExportBatch.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if claimed is None:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Batch is no longer available for retry")
    await db.commit()
    await db.refresh(b)
    db.expunge(b)
    client = getattr(request.app.state, "export_http_client", None) if request else None
    if client is None:
        await deliver(dest, b)
    else:
        await deliver(dest, b, client)
    return await finish_delivery(db, b, dest.name, retrying=True)


@router.post("/batches/{batch_id}/ack")
async def acknowledge(
    batch_id: str,
    body: AckIn,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
):
    """Record the downstream system's acknowledgment (for file drops and asynchronous receivers)."""
    acknowledged_at = utcnow()
    updated_id = (
        await db.execute(
            update(ExportBatch)
            .where(ExportBatch.id == batch_id, ExportBatch.status == "Sent")
            .values(
                status="Acknowledged",
                acked_at=acknowledged_at,
                response_ref=body.reference or ExportBatch.response_ref,
            )
            .returning(ExportBatch.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if updated_id is None:
        current_status = (
            await db.execute(select(ExportBatch.status).where(ExportBatch.id == batch_id))
        ).scalar_one_or_none()
        if current_status is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        raise HTTPException(
            status_code=409,
            detail=f"Only 'Sent' batches can be acknowledged (this one is {current_status})",
        )
    b = (await db.execute(select(ExportBatch).where(ExportBatch.id == updated_id))).scalar_one()
    audit(
        db,
        "EXPORT_ACKNOWLEDGED",
        None,
        "ExportBatch",
        b.id,
        f"Downstream acknowledged export (ref {body.reference or 'n/a'})",
        actor=user["user"] or "demo.user",
    )
    await db.commit()
    return batch_view(b)


@router.post("/_sink", dependencies=[Depends(require_test_sink_enabled)])
async def sink(
    request: Request,
    x_nimbus_signature: str | None = Header(default=None),
    x_nimbus_idempotency_key: str | None = Header(default=None),
    x_nimbus_dataset: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    x_nimbus_envelope_signature: str | None = Header(default=None),
):
    """Built-in test receiver with durable retry deduplication; not for production use."""
    body = await read_limited_body(request, MAX_SINK_BODY_BYTES)
    if not valid_signature(x_nimbus_signature, sign(SINK_SECRET, body)):
        raise HTTPException(status_code=401, detail="Bad signature")
    if not x_nimbus_idempotency_key or not re.fullmatch(r"[0-9a-f]{64}", x_nimbus_idempotency_key):
        raise HTTPException(status_code=400, detail="A valid idempotency key is required")
    if x_nimbus_dataset not in DATASETS:
        raise HTTPException(status_code=400, detail="A valid dataset is required")
    if not valid_signature(
        x_nimbus_envelope_signature,
        sign_envelope(SINK_SECRET, x_nimbus_dataset, x_nimbus_idempotency_key, body),
    ):
        raise HTTPException(status_code=401, detail="Bad envelope signature")
    digest = hashlib.sha256(body).hexdigest()
    try:
        async with db.begin_nested():
            await db.execute(
                insert(TestSinkReceipt).values(
                    idempotency_key=x_nimbus_idempotency_key,
                    dataset=x_nimbus_dataset,
                    payload_hash=digest,
                    byte_count=len(body),
                )
            )
    except IntegrityError as exc:
        if not _is_sink_receipt_conflict(exc):
            raise
        receipt = await db.get(TestSinkReceipt, x_nimbus_idempotency_key)
        if not receipt or receipt.payload_hash != digest or receipt.dataset != x_nimbus_dataset:
            raise HTTPException(
                status_code=409, detail="Idempotency key was already used for a different delivery"
            ) from exc
    await db.commit()
    return {
        "status": "acknowledged",
        "reference": f"SINK-{x_nimbus_idempotency_key[:10]}",
        "bytes": len(body),
    }
