"""Optional, scoped reconciliation immediately after a standalone source delivery."""

import logging
from collections import defaultdict

from sqlalchemy.ext.asyncio import AsyncSession

from apps.ingest import reconciliation
from apps.ingest.service import prepare_record
from apps.system.options import automatic_audit_after_import_enabled

logger = logging.getLogger(__name__)


async def reconcile_store_scope(
    db: AsyncSession,
    business_date: str,
    store_ids: set[str] | None,
    *,
    request=None,
) -> dict:
    """Reconcile and complete the configured store-day handoff for one date/scope."""
    from apps.store_days.automation import closed_store_ids_for_date, run_store_day_agent

    # Operational close follows the source boundary. Downstream sales/source reconciliation
    # is limited to store scopes whose operational day is actually closed.
    result = {"store_days": await run_store_day_agent(db, business_date, store_ids=store_ids)}
    await db.commit()
    closed_store_ids = await closed_store_ids_for_date(db, business_date, store_ids)
    if not closed_store_ids:
        result["reconciliation"] = {
            "deferred": True,
            "reason": "Source day is not operationally closed",
            "closed_stores": 0,
        }
    else:
        result["reconciliation_scope"] = {
            "closed_stores": len(closed_store_ids),
            "deferred_stores": (
                len(store_ids - closed_store_ids) if store_ids is not None else None
            ),
        }
        try:
            result["reconciliation"] = await reconciliation.reconcile(
                db, business_date, store_ids=closed_store_ids
            )
        except Exception as exc:
            await reconciliation.record_failed_run(
                db,
                operation="source-sales",
                date_kind="business_date",
                run_date=business_date,
                store_ids=closed_store_ids,
                error=exc,
            )
            raise
        await db.commit()

    result.update(
        await after_reconciliation(
            db,
            business_date,
            store_ids,
            request=request,
            reconciled=not result.get("reconciliation", {}).get("deferred"),
        )
    )
    return result


async def investigate_bank_cases(
    db: AsyncSession, settlement_date: str, store_ids: set[str] | None
) -> dict:
    """Investigate the cases a committed bank settlement check raised.

    A bank case is dated by its settlement date, so it is investigated as soon as the check that
    raised it commits, as cases from a Store Day audit are. Per-case failures are isolated.
    """
    from apps.agents import agent_settings, investigation_service

    enabled = (await agent_settings.load(db))["auto_investigate"]
    outcomes: dict[str, int] = {}
    investigated = 0
    if enabled:
        investigated = await investigation_service.auto_investigate(
            db, settlement_date, store_ids=store_ids, outcomes=outcomes
        )
        await db.commit()
    return {
        "enabled": enabled,
        "new_cases_investigated": investigated,
        "new_cases_failed": outcomes.get("failed", 0),
    }


async def after_reconciliation(
    db: AsyncSession,
    business_date: str,
    store_ids: set[str] | None,
    *,
    request=None,
    reconciled: bool,
) -> dict:
    """Investigate waiting and new cases, then export valid transactions, as configured."""
    from apps.agents import agent_settings, investigation_service

    result: dict = {}
    investigation_enabled = (await agent_settings.load(db))["auto_investigate"]
    result["case_investigation"] = {
        "enabled": investigation_enabled,
        "new_cases_investigated": 0,
        "new_cases_failed": 0,
        "waiting_cases_resumed": 0,
        "waiting_cases_failed": 0,
    }
    if investigation_enabled:
        waiting_outcomes: dict[str, int] = {}
        result["case_investigation"][
            "waiting_cases_resumed"
        ] = await investigation_service.resume_waiting_cases(
            db, business_date, store_ids=store_ids, outcomes=waiting_outcomes
        )
        result["case_investigation"]["waiting_cases_failed"] = waiting_outcomes.get("failed", 0)
        # Fresh reconciliation cases otherwise remain Pending until a later batch or a
        # user opens them. Only investigate new cases after source reconciliation ran;
        # an open Store Day is explicitly deferred and must not be treated as audited.
        if reconciled:
            investigation_outcomes: dict[str, int] = {}
            result["case_investigation"][
                "new_cases_investigated"
            ] = await investigation_service.auto_investigate(
                db,
                business_date,
                store_ids=store_ids,
                outcomes=investigation_outcomes,
            )
            result["case_investigation"]["new_cases_failed"] = investigation_outcomes.get(
                "failed", 0
            )
    from apps.exports.routes import auto_export_valid_transactions

    result["automatic_exports"] = await auto_export_valid_transactions(
        db, request, store_ids=store_ids
    )
    await db.commit()
    return result


async def reconcile_after_import(
    db: AsyncSession,
    source: str,
    records: list[dict],
    *,
    request=None,
    extra_scopes: set[tuple[str, str]] | None = None,
    force: bool = False,
) -> dict | None:
    """Reconcile each affected store/date after ingestion has committed; batch runs still reconcile once at end.

    With the audit pipeline at "jobs", nothing is audited here: each store-day the import
    touched gets a settle job, and the request returns at once.
    """
    from apps.jobs.store_day_jobs import (
        enqueue_bank_settlement_jobs,
        enqueue_imported_store_days,
        jobs_pipeline,
    )

    pipeline_jobs = await jobs_pipeline(db)
    if not pipeline_jobs and not force and not await automatic_audit_after_import_enabled(db):
        return None

    stores_by_date: dict[str, set[str]] = defaultdict(set)
    stores_by_settlement_date: dict[str, set[str]] = defaultdict(set)
    for record in records:
        prepared = prepare_record(source, record)
        if not prepared.parsed:
            continue
        store_id = record.get("store_id")
        if not isinstance(store_id, str) or not store_id:
            continue
        parsed = prepared.parsed
        business_date = parsed.get("business_date") or parsed["ts"].date().isoformat()
        stores_by_date[business_date].add(store_id)
        # Processor and bank deliveries can arrive after the Store Day was closed.
        # Their settlement date is a separate reconciliation boundary, so route those
        # records through the bank-only engine without reopening or re-auditing the day.
        if source in ("Processor", "Bank"):
            settlement_date = parsed.get("settlement_date")
            if settlement_date:
                stores_by_settlement_date[settlement_date].add(store_id)
    for business_date, store_id in extra_scopes or ():
        stores_by_date[business_date].add(store_id)

    runs = []
    settle_jobs = audit_jobs = bank_jobs = None
    if pipeline_jobs:
        bank_jobs = await enqueue_bank_settlement_jobs(
            db,
            {
                (store_id, settlement_date)
                for settlement_date, store_ids in stores_by_settlement_date.items()
                for store_id in store_ids
            },
        )
        stores_by_settlement_date = {}
        settle_jobs, audit_jobs = await enqueue_imported_store_days(
            db,
            {
                (store_id, business_date)
                for business_date, store_ids in stores_by_date.items()
                for store_id in store_ids
            },
        )
        await db.commit()
        stores_by_date = {}
    for business_date, store_ids in sorted(stores_by_date.items()):
        try:
            result = await reconcile_store_scope(db, business_date, store_ids, request=request)
            runs.append(
                {
                    "business_date": business_date,
                    "stores": len(store_ids),
                    "store_ids": sorted(store_ids),
                    **result,
                }
            )
        except Exception as exc:
            await db.rollback()
            logger.exception("Automatic audit failed after %s import for %s", source, business_date)
            runs.append(
                {
                    "business_date": business_date,
                    "stores": len(store_ids),
                    "store_ids": sorted(store_ids),
                    "error": str(exc)
                    if isinstance(exc, reconciliation.ReconciliationCapacityError)
                    else f"Automatic audit failed ({type(exc).__name__})",
                }
            )
    bank_settlement_runs = []
    for settlement_date, store_ids in sorted(stores_by_settlement_date.items()):
        try:
            result = await reconciliation.reconcile_bank_settlements(
                db, settlement_date, store_ids=store_ids
            )
            await db.commit()
            result["case_investigation"] = await investigate_bank_cases(
                db, settlement_date, store_ids
            )
            bank_settlement_runs.append(
                {
                    "settlement_date": settlement_date,
                    "store_ids": sorted(store_ids),
                    **result,
                }
            )
        except Exception as exc:
            await db.rollback()
            await reconciliation.record_failed_run(
                db,
                operation="bank-settlement",
                date_kind="settlement_date",
                run_date=settlement_date,
                store_ids=store_ids,
                error=exc,
            )
            logger.exception(
                "Automatic bank settlement reconciliation failed for %s", settlement_date
            )
            bank_settlement_runs.append(
                {
                    "settlement_date": settlement_date,
                    "store_ids": sorted(store_ids),
                    "error": str(exc)
                    if isinstance(exc, reconciliation.ReconciliationCapacityError)
                    else f"Bank settlement reconciliation failed ({type(exc).__name__})",
                }
            )
    result = {"enabled": True, "runs": runs, "bank_settlement_runs": bank_settlement_runs}
    if settle_jobs is not None:
        result.update(
            pipeline="jobs",
            settle_jobs_enqueued=settle_jobs,
            audit_jobs_enqueued=audit_jobs,
            bank_settlement_jobs_enqueued=bank_jobs,
        )
    return result
