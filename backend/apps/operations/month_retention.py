"""Retention by whole business-date month for the partitioned transaction tables.

A month is eligible once all of it is older than the policy's period. It is held while an open case
links one of its transactions or a pending adjustment names one. An eligible month is archived
(one JSONL file per table, hash verified), recorded as a retention run, detached and dropped,
the four child tables before the transactions. References to a dropped month are listed by the
dangling-reference report; the archive holds the original rows.
"""

import hashlib
import os
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.operations.models import RetentionPolicy, RetentionRun
from apps.operations.retention import RetentionArchiveWriter, audit_retention_run, serialise_row

DATASET = "transaction_months"
DEFAULT_RETAIN_DAYS = 396  # 13 months
# Children first: only they hold database foreign keys into the transactions partition.
DROP_ORDER = (
    "transaction_lines",
    "transaction_tenders",
    "transaction_discounts",
    "transaction_taxes",
    "canonical_transactions",
    "register_events",
)
CLOSED_CASE = ("Closed", "Auto-Resolved", "Resolved")
MONTH_NAME = re.compile(r"_(\d{4})_(\d{2})$")
REPORT_LIMIT = 1000
PAGE = 2000


def _first(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}-01"


def _following(first: str) -> str:
    year, month = int(first[:4]), int(first[5:7])
    return _first(year + (month == 12), month % 12 + 1)


async def _months(db: AsyncSession) -> list[str]:
    """First day of each month that has a partition on the transactions table."""
    rows = await db.execute(
        text(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
            "WHERE i.inhparent = CAST('canonical_transactions' AS regclass)"
        )
    )
    found = []
    for (name,) in rows.all():
        match = MONTH_NAME.search(name)
        if match:
            found.append(_first(int(match[1]), int(match[2])))
    return sorted(found)


async def holds(db: AsyncSession, first: str) -> dict:
    """What keeps a month from being dropped: open cases linking it, pending adjustments."""
    last = _following(first)
    open_cases = await db.scalar(
        text(
            "SELECT count(DISTINCT c.id) FROM exception_transactions l "
            "JOIN exceptions e ON e.id = l.exception_id JOIN cases c ON c.id = e.case_id "
            "WHERE l.business_date >= :a AND l.business_date < :b AND c.status NOT IN :closed"
        ).bindparams(bindparam("closed", expanding=True)),
        {"a": first, "b": last, "closed": list(CLOSED_CASE)},
    )
    pending = await db.scalar(
        text(
            "SELECT count(*) FROM transaction_adjustments "
            "WHERE business_date >= :a AND business_date < :b AND status = 'Proposed'"
        ),
        {"a": first, "b": last},
    )
    return {"open_cases": open_cases or 0, "pending_adjustments": pending or 0}


def _archive_dir(first: str) -> Path:
    return Path(os.getenv("NIMBUS_ARCHIVE_DIR", "/app/archives")) / DATASET / first[:7]


async def archive_month(db: AsyncSession, first: str) -> tuple[Path, str, dict]:
    """Write one verified JSONL file per table; return the directory, a combined hash, counts."""
    directory = _archive_dir(first)
    hashes, counts = {}, {}
    for table in DROP_ORDER:
        partition = f"{table}_{first[:4]}_{first[5:7]}"
        expected = await db.scalar(text(f"SELECT count(*) FROM {partition}"))
        path = directory / f"{table}.jsonl"
        # Keyset pages, not a server-side cursor: an open cursor would block the DROP below.
        with RetentionArchiveWriter(path, unlimited=True) as writer:
            last = ""
            while True:
                page = (
                    (
                        await db.execute(
                            text(
                                f"SELECT * FROM {partition} WHERE id > :last ORDER BY id LIMIT :n"
                            ),
                            {"last": last, "n": PAGE},
                        )
                    )
                    .mappings()
                    .all()
                )
                if not page:
                    break
                for row in page:
                    writer.write(serialise_row(dict(row)))
                last = page[-1]["id"]
            digest, written = writer.digest.hexdigest(), writer.record_count
        if written != expected:
            raise RuntimeError(f"{table} {first[:7]}: archived {written} of {expected} rows")
        if written and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"{table} {first[:7]}: archive file does not match its hash")
        hashes[table], counts[table] = digest, written
    combined = hashlib.sha256(
        "".join(f"{table}:{hashes[table]}\n" for table in DROP_ORDER).encode()
    ).hexdigest()
    return directory, combined, counts


async def drop_month(db: AsyncSession, first: str) -> None:
    """Detach then drop the month's partitions, children before the transactions."""
    await db.execute(text("SET LOCAL lock_timeout = '10s'"))
    for table in DROP_ORDER:
        partition = f"{table}_{first[:4]}_{first[5:7]}"
        # Plain DETACH: CONCURRENTLY is refused while the table has a default partition.
        await db.execute(text(f"ALTER TABLE {table} DETACH PARTITION {partition}"))
        await db.execute(text(f"DROP TABLE {partition}"))


async def run_month_retention(
    db: AsyncSession, *, today: date | None = None, actor: str = "retention-scheduler"
) -> dict:
    """Drop every eligible, unheld month, oldest first; report what was held."""
    today = today or datetime.now(UTC).date()
    policy = await db.scalar(select(RetentionPolicy).where(RetentionPolicy.dataset == DATASET))
    if policy is None:
        return {"status": "no_policy", "dropped": [], "held": {}}
    cutoff = (today - timedelta(days=policy.retain_days)).isoformat()
    dropped, held = [], {}
    await db.execute(text("SELECT pg_advisory_xact_lock(1515151515, 1323232323)"))
    for first in await _months(db):
        if _following(first) > cutoff:
            continue  # part of this month is still inside the retention period
        reasons = await holds(db, first)
        if any(reasons.values()):
            held[first[:7]] = reasons
            continue
        counts: dict = {}
        location, digest = None, None
        if policy.archive_before_purge:
            directory, digest, counts = await archive_month(db, first)
            location = str(directory)
        total = sum(counts.values())
        run = RetentionRun(
            id=str(uuid.uuid4()),
            dataset=DATASET,
            retain_days=policy.retain_days,
            eligible_records=total,
            archived_records=total if policy.archive_before_purge else 0,
            purged_records=total if policy.archive_before_purge else 0,
            archive_location=location,
            archive_hash=digest,
            performed_by=actor,
        )
        db.add(run)
        audit_retention_run(db, run, f"{DATASET} {first[:7]}")
        await db.flush()
        await drop_month(db, first)
        await db.commit()
        dropped.append(first[:7])
    return {"status": "completed", "dropped": dropped, "held": held}


async def dangling_references(db: AsyncSession, limit: int = REPORT_LIMIT) -> dict:
    """References whose transaction no longer exists (its month was dropped)."""
    exception_links = (
        await db.execute(
            text(
                "SELECT l.exception_id, l.transaction_id, l.business_date, c.id, c.case_number, c.status "
                "FROM exception_transactions l "
                "JOIN exceptions e ON e.id = l.exception_id JOIN cases c ON c.id = e.case_id "
                "WHERE NOT EXISTS (SELECT 1 FROM canonical_transactions t "
                "WHERE t.id = l.transaction_id AND t.business_date = l.business_date) "
                "ORDER BY l.business_date, l.transaction_id LIMIT :n"
            ),
            {"n": limit},
        )
    ).all()
    adjustments = (
        await db.execute(
            text(
                "SELECT a.id, a.transaction_id, a.business_date, a.status FROM transaction_adjustments a "
                "WHERE a.transaction_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM canonical_transactions t "
                "WHERE t.id = a.transaction_id AND t.business_date = a.business_date) "
                "ORDER BY a.business_date, a.id LIMIT :n"
            ),
            {"n": limit},
        )
    ).all()
    returns = (
        await db.execute(
            text(
                "SELECT r.id, r.original_transaction_id, r.original_business_date "
                "FROM canonical_transactions r WHERE r.original_transaction_id IS NOT NULL "
                "AND NOT EXISTS (SELECT 1 FROM canonical_transactions t "
                "WHERE t.id = r.original_transaction_id "
                "AND t.business_date = r.original_business_date) "
                "ORDER BY r.original_business_date, r.id LIMIT :n"
            ),
            {"n": limit},
        )
    ).all()
    return {
        "exception_links": [
            {
                "exception_id": e,
                "transaction_id": t,
                "business_date": d,
                "case_id": c,
                "case_number": n,
                "case_status": s,
            }
            for e, t, d, c, n, s in exception_links
        ],
        "adjustments": [
            {"adjustment_id": a, "transaction_id": t, "business_date": d, "status": s}
            for a, t, d, s in adjustments
        ],
        "return_links": [
            {"return_id": r, "original_transaction_id": t, "original_business_date": d}
            for r, t, d in returns
        ],
        "truncated": max(len(exception_links), len(adjustments), len(returns)) >= limit,
    }
