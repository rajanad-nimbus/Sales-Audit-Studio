"""System health: one list of checks, each ok, warning or critical, with what it found."""

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.diagnostics.feeds import feed_status
from apps.exports.models import ExportBatch
from apps.operations.batch_routes import status as batch_status
from apps.security.authentication import AUTH_ENABLED
from apps.store_days.models import StoreDay
from apps.totals.required import required_total_problems
from apps.totals.trait_coverage import trait_coverage_problems
from apps.transactions.models import CanonicalTransaction

OK, WARNING, CRITICAL = "ok", "warning", "critical"
SEVERITY = {OK: 0, WARNING: 1, CRITICAL: 2}
SLOW_QUERY_MS = 500
UNRECONCILED_AFTER_DAYS = 2
UNACKNOWLEDGED_AFTER = timedelta(hours=24)
AGENT_WINDOW = timedelta(days=14)
AGENT_FAILURE_SAMPLE = 5
AGENT_CHECK_SAMPLE_LIMIT = 1000
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def check(name: str, status: str, detail: str, value=None) -> dict:
    return {"name": name, "status": status, "detail": detail, "value": value}


def worst(checks: list[dict]) -> str:
    return max((c["status"] for c in checks), key=SEVERITY.__getitem__, default=OK)


def expected_revision() -> str | None:
    """The migration this code expects, or None when the migration scripts are not shipped."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        config = Config(str(ALEMBIC_INI))
        config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
        return ScriptDirectory.from_config(config).get_current_head()
    except Exception:
        return None


async def database_checks(db: AsyncSession) -> list[dict]:
    started = time.perf_counter()
    await db.execute(select(1))
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    checks = [
        check(
            "Database",
            OK if elapsed <= SLOW_QUERY_MS else WARNING,
            f"Answered a query in {elapsed} ms",
            elapsed,
        )
    ]
    try:
        current = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar()
    except Exception:
        await db.rollback()
        current = None
    expected = expected_revision()
    if current is None or expected is None:
        checks.append(check("Database schema", WARNING, "The schema revision could not be read"))
    elif current == expected:
        checks.append(
            check("Database schema", OK, f"At revision {current}, as the code expects", current)
        )
    else:
        checks.append(
            check(
                "Database schema",
                CRITICAL,
                f"The database is at revision {current} but this version expects {expected}",
                current,
            )
        )
    return checks


async def pipeline_checks(db: AsyncSession, now: datetime) -> list[dict]:
    checks = []
    batch = await batch_status(db)
    if batch.get("last_failed"):
        checks.append(check("Daily batch", CRITICAL, "The most recent batch run failed", "failed"))
    elif batch["freshness"] == "never":
        checks.append(check("Daily batch", WARNING, "The daily batch has never succeeded", "never"))
    elif batch["freshness"] == "stale":
        checks.append(
            check(
                "Daily batch",
                WARNING,
                f"The last successful batch finished {batch['hours_since_success']} hours ago",
                "stale",
            )
        )
    else:
        checks.append(
            check(
                "Daily batch",
                OK,
                f"Last succeeded {batch['hours_since_success']} hours ago; data through {batch['data_as_of']}",
                "fresh",
            )
        )

    feeds = await feed_status(db, now)
    silent = [f["source_system"] for f in feeds["feeds"] if f["state"] != "Current"]
    checks.append(
        check(
            "Data feeds",
            WARNING if silent else OK,
            f"No recent data from {', '.join(silent)}"
            if silent
            else "Every feed has sent data recently",
            len(silent),
        )
    )
    held = sum(f["quarantined_24h"] for f in feeds["feeds"])
    checks.append(
        check(
            "Quarantined records",
            WARNING if held else OK,
            f"{held} record(s) set aside in the last 24 hours"
            if held
            else "Nothing set aside in the last 24 hours",
            held,
        )
    )
    cutoff = (now - timedelta(days=UNRECONCILED_AFTER_DAYS)).date().isoformat()
    backlog = (
        await db.execute(
            select(func.count())
            .select_from(CanonicalTransaction)
            .where(
                CanonicalTransaction.reconciliation_status == "Unmatched",
                CanonicalTransaction.business_date < cutoff,
            )
        )
    ).scalar_one()
    checks.append(
        check(
            "Reconciliation backlog",
            WARNING if backlog else OK,
            f"{backlog} transaction(s) from before {cutoff} are still unmatched"
            if backlog
            else "No transaction is waiting more than two days to be matched",
            backlog,
        )
    )
    return checks


async def audit_work_checks(db: AsyncSession, now: datetime) -> list[dict]:
    stale = (
        await db.execute(select(func.count()).select_from(StoreDay).where(StoreDay.totals_stale))
    ).scalar_one()
    late = (
        await db.execute(
            select(func.count())
            .select_from(Case)
            .where(Case.status != "Closed", Case.sla_due_at < now)
        )
    ).scalar_one()
    failed = (
        await db.execute(
            select(func.count()).select_from(ExportBatch).where(ExportBatch.status == "Failed")
        )
    ).scalar_one()
    unacknowledged = (
        await db.execute(
            select(func.count())
            .select_from(ExportBatch)
            .where(ExportBatch.status == "Sent", ExportBatch.sent_at < now - UNACKNOWLEDGED_AFTER)
        )
    ).scalar_one()
    return [
        check(
            "Out-of-date totals",
            WARNING if stale else OK,
            f"{stale} store day(s) need re-totaling"
            if stale
            else "Every store day's totals are current",
            stale,
        ),
        check(
            "Cases past their due time",
            WARNING if late else OK,
            f"{late} open case(s) are past their due time" if late else "No open case is overdue",
            late,
        ),
        check(
            "Failed exports",
            CRITICAL if failed else OK,
            f"{failed} export batch(es) failed and need a retry or cancel"
            if failed
            else "No export has failed",
            failed,
        ),
        check(
            "Unacknowledged exports",
            WARNING if unacknowledged else OK,
            f"{unacknowledged} batch(es) were sent over a day ago and never acknowledged"
            if unacknowledged
            else "Every sent export has been acknowledged or is recent",
            unacknowledged,
        ),
    ]


def _partition_detail(figures: dict, reasons: list[str]) -> str:
    parts = []
    if "partition_default_rows" in reasons:
        rows = sum(figures["default_partition_rows"].values())
        parts.append(
            f"{rows} row(s) sit in a default partition and need a partition for their month"
        )
    if "partitions_missing" in reasons:
        parts.append(
            f"{len(figures['missing_partitions'])} upcoming monthly partition(s) are missing"
        )
    return "; ".join(parts) or "Monthly partitions exist for the next 3 months"


async def audit_job_checks(db: AsyncSession, now: datetime) -> list[dict]:
    from apps.jobs import health as jobs

    figures = await jobs.pipeline_figures(db, now)
    reasons = jobs.degraded_reasons(figures)
    oldest = figures["oldest_pending_seconds"]
    return [
        check(
            "Audit job queue",
            WARNING if "audit_queue_stalled" in reasons else OK,
            f"The oldest waiting job has waited {oldest // 60} minutes"
            if "audit_queue_stalled" in reasons
            else "Audit jobs are being picked up",
            oldest,
        ),
        check(
            "Audit workers",
            WARNING if {"audit_workers_missing", "audit_workers_silent"} & set(reasons) else OK,
            f"{sum(figures['queue_by_kind'].values())} waiting job(s) have no active audit worker"
            if "audit_workers_missing" in reasons
            else f"{figures['running']} job(s) are running but no worker has renewed its lease in 5 minutes"
            if "audit_workers_silent" in reasons
            else f"{figures['workers_alive']} worker(s) active",
            figures["workers_alive"],
        ),
        check(
            "Database partitions",
            WARNING if {"partition_default_rows", "partitions_missing"} & set(reasons) else OK,
            _partition_detail(figures, reasons),
            len(figures["missing_partitions"]) + sum(figures["default_partition_rows"].values()),
        ),
        check(
            "Failed audit jobs",
            CRITICAL if figures["failed"] else OK,
            f"{figures['failed']} audit job(s) failed and need a retry"
            if figures["failed"]
            else "No audit job has failed",
            figures["failed"],
        ),
    ]


async def agent_investigation_check(db: AsyncSession, now: datetime) -> dict:
    """Report recent autonomous investigation failures and missing run provenance."""
    rows = (
        await db.execute(
            select(AuditEvent.event_type, AuditEvent.after_state)
            .where(
                AuditEvent.event_type.in_(("AGENT_RUN", "SPECIALIST_AGENT_RUN")),
                AuditEvent.created_at >= now - AGENT_WINDOW,
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(AGENT_CHECK_SAMPLE_LIMIT)
        )
    ).all()
    total = len(rows)
    failed = 0
    missing_source = 0
    for event_type, after_state in rows:
        after = after_state if isinstance(after_state, dict) else {}
        if after.get("run_source") not in {
            "manual",
            "bulk_action",
            "automatic_batch",
            "assistant_chat",
        }:
            missing_source += 1
        if event_type == "AGENT_RUN":
            if not after.get("result"):
                failed += 1
        elif (after.get("status") in {None, "failed", "unavailable"}) or not after.get("result"):
            failed += 1

    if not total:
        pending = (
            await db.execute(
                select(func.count())
                .select_from(Case)
                .where(
                    Case.status == "Open",
                    Case.investigation_status == "Pending",
                    Case.amount_needs_review.is_(False),
                )
            )
        ).scalar_one()
        return check(
            "Agent investigations",
            WARNING if pending else OK,
            f"{pending} eligible case(s) are pending with no recorded investigation in the last 14 days"
            if pending
            else "No eligible investigation outcomes were recorded in the last 14 days",
            pending,
        )

    failure_rate = failed / total
    if total >= AGENT_FAILURE_SAMPLE and failure_rate >= 0.5:
        status = CRITICAL
    elif failed or missing_source:
        status = WARNING
    else:
        status = OK
    detail = f"{failed} of {total} investigation run(s) failed in the last 14 days"
    if missing_source:
        detail += f"; {missing_source} run(s) have no recorded trigger"
    if total == AGENT_CHECK_SAMPLE_LIMIT:
        detail += f"; assessed the latest {AGENT_CHECK_SAMPLE_LIMIT} runs"
    return check("Agent investigations", status, detail, failed)


async def system_health(db: AsyncSession, now: datetime | None = None) -> dict:
    from integrations.ontology.ontology_integration import integration

    now = now or datetime.now(UTC)
    checks = await database_checks(db)
    ontology = integration.status()
    checks += [
        check(
            "User authentication",
            OK if AUTH_ENABLED else WARNING,
            "Users sign in through Ontology Studio"
            if AUTH_ENABLED
            else "Ontology authentication is not configured",
        ),
        check(
            "Approved audit rules",
            OK if ontology["ready"] else CRITICAL,
            "An approved Sales Audit ontology release is in use"
            if ontology["ready"]
            else "No approved Sales Audit rule release is loaded; audit and Store Day re-total actions are unavailable",
        ),
    ]
    problems = await required_total_problems(db)
    checks.append(
        check(
            "Required totals",
            CRITICAL if problems else OK,
            " ".join(problems) or "OVRSHT_S, and OVRSHT_B where balancing needs it, are live",
        )
    )
    trait_problems = await trait_coverage_problems(db)
    checks.append(
        check(
            "Total location traits",
            WARNING if trait_problems else OK,
            " ".join(trait_problems) or "Every location trait on a live total reaches a store",
        )
    )
    checks += await pipeline_checks(db, now)
    checks += await audit_work_checks(db, now)
    checks += await audit_job_checks(db, now)
    checks.append(await agent_investigation_check(db, now))
    return {"status": worst(checks), "checked_at": now, "checks": checks}
