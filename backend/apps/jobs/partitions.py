"""Monthly partitions on business date: keep them created ahead, and report when they are not.

Migration 0188 partitions six tables by month plus a default partition. A scheduled job (every
worker's timer, deduplicated by a lock) creates months up to three ahead. A row in a default
partition, or a missing future month, makes the pipeline degraded.
"""

from datetime import UTC, date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PARTITIONED_TABLES = (
    "canonical_transactions",
    "transaction_lines",
    "transaction_tenders",
    "transaction_discounts",
    "transaction_taxes",
    "register_events",
)
MONTHS_AHEAD = 3
LOCK_KEYS = (0x5A455453, 0x50415254)  # "ZETS", "PART"


def months_needed(today: date, ahead: int = MONTHS_AHEAD) -> list[str]:
    """First day of this month and each of the next ``ahead`` months, as ISO dates."""
    index = today.year * 12 + today.month - 1
    return [f"{(index + n) // 12:04d}-{(index + n) % 12 + 1:02d}-01" for n in range(ahead + 1)]


def _next(first: str) -> str:
    return months_needed(date(int(first[:4]), int(first[5:7]), 1), 1)[1]


def partition_name(table: str, first: str) -> str:
    return f"{table}_{first[:4]}_{first[5:7]}"


async def _partitioned(db: AsyncSession) -> list[str]:
    """Which of the tables are partitioned in this database (none on SQLite)."""
    if db.get_bind().dialect.name != "postgresql":
        return []
    rows = await db.execute(
        text(
            "SELECT c.relname FROM pg_class c JOIN pg_partitioned_table p ON p.partrelid = c.oid "
            "WHERE c.relnamespace = current_schema()::regnamespace AND c.relname = ANY(:tables)"
        ),
        {"tables": list(PARTITIONED_TABLES)},
    )
    present = {name for (name,) in rows.all()}
    return [table for table in PARTITIONED_TABLES if table in present]


async def _existing(db: AsyncSession, table: str) -> set[str]:
    rows = await db.execute(
        text(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
            "WHERE i.inhparent = CAST(:t AS regclass)"
        ),
        {"t": table},
    )
    return {name for (name,) in rows.all()}


async def ensure_partitions(db: AsyncSession, today: date | None = None) -> dict:
    """Create every missing month up to three ahead; safe to repeat and to run on every worker.

    A table whose default partition already holds rows for a month cannot get that month's
    partition (Postgres refuses); it is reported under ``failed`` and stays degraded.
    """
    today = today or datetime.now(UTC).date()
    tables = await _partitioned(db)
    if not tables:
        return {"created": [], "failed": {}}
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:a, :b)"), {"a": LOCK_KEYS[0], "b": LOCK_KEYS[1]}
    )
    created, failed = [], {}
    for table in tables:
        have = await _existing(db, table)
        for first in months_needed(today):
            name = partition_name(table, first)
            if name in have:
                continue
            try:
                async with db.begin_nested():
                    await db.execute(
                        text(
                            f"CREATE TABLE {name} PARTITION OF {table} "
                            f"FOR VALUES FROM ('{first}') TO ('{_next(first)}')"
                        )
                    )
                created.append(name)
            except Exception as error:
                failed[name] = type(error).__name__
    return {"created": created, "failed": failed}


async def partition_figures(db: AsyncSession, today: date | None = None) -> dict:
    """Rows stranded in default partitions and future months that do not exist yet."""
    today = today or datetime.now(UTC).date()
    tables = await _partitioned(db)
    default_rows: dict[str, int] = {}
    missing: list[str] = []
    for table in tables:
        if await db.scalar(text(f"SELECT EXISTS (SELECT 1 FROM {table}_default)")):
            default_rows[table] = await db.scalar(text(f"SELECT count(*) FROM {table}_default"))
        have = await _existing(db, table)
        missing += [
            partition_name(table, first)
            for first in months_needed(today)
            if partition_name(table, first) not in have
        ]
    return {"default_partition_rows": default_rows, "missing_partitions": missing}
