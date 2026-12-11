"""Monthly range partitions on business date for transactions, their four child tables and events.

One offline step in a single transaction: each table is renamed ``<table>_old``, rebuilt as a
partitioned table (monthly partitions covering the existing data and three months ahead, plus a
default partition) and copied; per store-day counts and amounts and per-table row counts are then
compared, and any difference aborts the whole migration with nothing changed. The old tables stay
renamed for one release (a later migration drops them); the downgrade swaps them back.

Keys: ``(id, business_date)``. Lines, tenders, discounts and taxes keep a composite foreign key to
their transaction. The return link, exception links, transaction adjustments and register-event
adjustments become plain references with no database foreign key. ``register_events`` uniqueness on
the source record widens to include the date. The business-date-only indexes are not recreated.

The ORM models still describe plain tables with single-column keys; ``create_all`` in tests builds
those. Production schemas differ only as described here. See ``alembic/PARTITIONED_INDEXES.md``
for how to add indexes afterwards.

Offline (``--sql``) rendering is not supported: the partition span comes from the data.
"""

import re

import sqlalchemy as sa
from alembic import context, op

revision = "0188"
down_revision = "0187"
branch_labels = None
depends_on = None

PARENT = "canonical_transactions"
CHILDREN = [
    "transaction_lines",
    "transaction_tenders",
    "transaction_discounts",
    "transaction_taxes",
]
TABLES = [PARENT, "register_events", *CHILDREN]  # parents before children
MONTHS_AHEAD = 3
REDUNDANT_INDEXES = {
    "ix_canonical_transactions_business_date",
    "ix_register_events_business_date",
}
# Unpartitioned tables that pointed at the old tables with a foreign key; the policy drops them.
DROPPED_REFERENCES = [
    ("exception_transactions", "exception_transactions_transaction_id_fkey", PARENT),
    ("transaction_adjustments", "transaction_adjustments_transaction_id_fkey", PARENT),
    ("register_event_adjustments", "register_event_adjustments_event_id_fkey", "register_events"),
]
RESTORED_REFERENCES = {
    "exception_transactions_transaction_id_fkey": (
        "exception_transactions",
        "FOREIGN KEY (transaction_id) REFERENCES canonical_transactions (id)",
    ),
    "transaction_adjustments_transaction_id_fkey": (
        "transaction_adjustments",
        "FOREIGN KEY (transaction_id) REFERENCES canonical_transactions (id)",
    ),
    "register_event_adjustments_event_id_fkey": (
        "register_event_adjustments",
        "FOREIGN KEY (event_id) REFERENCES register_events (id)",
    ),
}
SUMS = {
    "transaction_lines": "gross_amount",
    "transaction_tenders": "amount",
    "transaction_discounts": "amount",
    "transaction_taxes": "tax_amount",
}
DATED_TRIGGER_TABLES = [PARENT, *CHILDREN]


class PartitionCopyMismatch(RuntimeError):
    """The copy does not match the old tables; the migration aborts and changes nothing."""


def _scalar(bind, sql: str, **params):
    return bind.execute(sa.text(sql), params).scalar()


def _rows(bind, sql: str, **params) -> list:
    return list(bind.execute(sa.text(sql), params).all())


def _month_span(bind) -> list[str]:
    """First day of every month from the oldest business date to the newest, plus 3 ahead."""
    low = _scalar(
        bind,
        f"SELECT LEAST((SELECT min(business_date) FROM {PARENT}),"
        " (SELECT min(business_date) FROM register_events))",
    )
    high = _scalar(
        bind,
        f"SELECT GREATEST((SELECT max(business_date) FROM {PARENT}),"
        " (SELECT max(business_date) FROM register_events))",
    )
    today = _scalar(bind, "SELECT to_char(current_date, 'YYYY-MM-DD')")
    low = min(low or today, today)
    high = max(high or today, today)
    year, month = int(low[:4]), int(low[5:7])
    end_year, end_month = int(high[:4]), int(high[5:7])
    end_index = end_year * 12 + end_month - 1 + MONTHS_AHEAD
    months = []
    while year * 12 + month - 1 <= end_index:
        months.append(f"{year:04d}-{month:02d}-01")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def _next_month(first: str) -> str:
    year, month = int(first[:4]), int(first[5:7])
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return f"{year:04d}-{month:02d}-01"


def _columns(bind, table: str) -> list[str]:
    return [
        row[0]
        for row in _rows(
            bind,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :t ORDER BY ordinal_position",
            t=table,
        )
    ]


def _renamed(name: str) -> str:
    return f"{name}_old"


def _park_old(bind, table: str) -> list[tuple[str, str]]:
    """Rename a table and its indexes out of the way; return (index, definition) to rebuild."""
    indexes = _rows(
        bind,
        "SELECT i.indexname, i.indexdef, c.oid IS NOT NULL AS constrained FROM pg_indexes i "
        "LEFT JOIN pg_constraint c ON c.conindid = "
        "(quote_ident(i.schemaname) || '.' || quote_ident(i.indexname))::regclass "
        "AND c.contype IN ('p', 'u') "
        "WHERE i.schemaname = current_schema() AND i.tablename = :t ORDER BY i.indexname",
        t=table,
    )
    rebuild = []
    for name, definition, constrained in indexes:
        if not constrained and name not in REDUNDANT_INDEXES:
            rebuild.append((name, definition))
        op.execute(f"ALTER INDEX {name} RENAME TO {_renamed(name)}")
    op.execute(f"ALTER TABLE {table} RENAME TO {_renamed(table)}")
    return rebuild


def _create_partitioned(bind, table: str, months: list[str]) -> None:
    old = _renamed(table)
    op.execute(
        f"CREATE TABLE {table} (LIKE {old} INCLUDING DEFAULTS INCLUDING CONSTRAINTS) "
        "PARTITION BY RANGE (business_date)"
    )
    op.execute(f"ALTER TABLE {table} ADD PRIMARY KEY (id, business_date)")
    if table == "register_events":
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT register_events_source_record_id_key "
            "UNIQUE (source_record_id, business_date)"
        )
    for first in months:
        suffix = first[:7].replace("-", "_")
        op.execute(
            f"CREATE TABLE {table}_{suffix} PARTITION OF {table} "
            f"FOR VALUES FROM ('{first}') TO ('{_next_month(first)}')"
        )
    op.execute(f"CREATE TABLE {table}_default PARTITION OF {table} DEFAULT")


def _rebuild_indexes(table: str, rebuild: list[tuple[str, str]]) -> None:
    for name, definition in rebuild:
        sql = re.sub(rf" ON (\S+\.)?{_renamed(table)} ", rf" ON \1{table} ", definition, count=1)
        sql = re.sub(rf"INDEX {re.escape(_renamed(name))} ", f"INDEX {name} ", sql, count=1)
        op.execute(sql)


def _add_references(bind, table: str) -> None:
    """Re-create the table's own foreign keys the way the foreign-key policy allows."""
    old = _renamed(table)
    for name, definition in _rows(
        bind,
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid = CAST(:t AS regclass) AND contype = 'f'",
        t=old,
    ):
        if f"REFERENCES {_renamed(PARENT)}(id)" in definition:
            if table in CHILDREN:
                op.execute(
                    f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY "
                    f"(transaction_id, business_date) REFERENCES {PARENT} (id, business_date)"
                )
            # The return link (self reference) keeps no database foreign key.
        else:
            op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")


def _function_for(table: str) -> str:
    return (
        "forbid_transaction_business_date_change"
        if table == PARENT
        else "forbid_business_date_change"
    )


def copy_rows(bind, table: str) -> None:
    columns = ", ".join(f'"{name}"' for name in _columns(bind, table))
    op.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {_renamed(table)}")


def _verify(bind, tables: list[str], source, target) -> None:
    """Compare ``source(table)`` with ``target(table)``: row counts, store-day counts and amounts."""
    problems = []
    for table in tables:
        a, b = source(table), target(table)
        counts = [_scalar(bind, f"SELECT count(*) FROM {t}") for t in (a, b)]
        if counts[0] != counts[1]:
            problems.append(f"{table}: {counts[0]} rows before, {counts[1]} after")
    queries = {
        PARENT: "SELECT store_id, business_date, count(*), coalesce(sum(signed_amount), 0) FROM {} "
        "GROUP BY store_id, business_date",
        "register_events": "SELECT store_id, business_date, count(*), 0 FROM {} "
        "GROUP BY store_id, business_date",
    }
    for table, column in SUMS.items():
        queries[table] = (
            f"SELECT business_date, '', count(*), coalesce(sum({column}), 0) FROM {{}} "
            "GROUP BY business_date"
        )
    for table in tables:
        query = queries[table]
        old_rows = {tuple(r) for r in _rows(bind, query.format(source(table)))}
        new_rows = {tuple(r) for r in _rows(bind, query.format(target(table)))}
        if old_rows != new_rows:
            problems.append(
                f"{table}: {len(old_rows ^ new_rows)} store-day groups differ in count or amount"
            )
    if problems:
        raise PartitionCopyMismatch("; ".join(problems))


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(
            "DO $$ BEGIN RAISE EXCEPTION "
            "'migration 0188 reads the data to size its partitions: run alembic upgrade online'; "
            "END $$"
        )
        return
    bind = op.get_bind()
    malformed = _scalar(
        bind,
        "SELECT count(*) FROM register_events "
        "WHERE business_date !~ '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'",
    )
    if malformed:
        raise PartitionCopyMismatch(f"{malformed} register events have a malformed business date")
    months = _month_span(bind)

    for table, constraint, _ in DROPPED_REFERENCES:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint}")
    parked = {table: _park_old(bind, table) for table in TABLES}
    for table in TABLES:
        _create_partitioned(bind, table, months)
        _rebuild_indexes(table, parked[table])
        _add_references(bind, table)
        copy_rows(bind, table)
    for table in DATED_TRIGGER_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_business_date_digits BEFORE INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION require_business_date_digits()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_business_date_fixed BEFORE UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {_function_for(table)}()"
        )
    strays = sum(_scalar(bind, f"SELECT count(*) FROM {t}_default") for t in TABLES)
    if strays:
        raise PartitionCopyMismatch(f"{strays} rows fell outside the created partitions")
    _verify(bind, TABLES, _renamed, lambda table: table)


def _carry_back(bind, table: str) -> None:
    """Rows written to the partitioned table since the swap go back into the old table."""
    columns = ", ".join(f'"{name}"' for name in _columns(bind, _renamed(table)))
    op.execute(
        f"INSERT INTO {_renamed(table)} ({columns}) SELECT {columns} FROM {table} n "
        f"WHERE NOT EXISTS (SELECT 1 FROM {_renamed(table)} o WHERE o.id = n.id)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        _carry_back(bind, table)
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    for table in TABLES:
        for (name,) in _rows(
            bind,
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
            "AND tablename = :t AND indexname LIKE '%\\_old'",
            t=_renamed(table),
        ):
            op.execute(f"ALTER INDEX {name} RENAME TO {name[: -len('_old')]}")
        op.execute(f"ALTER TABLE {_renamed(table)} RENAME TO {table}")
    # Rows deleted from the partitioned tables (retention) can leave references dangling, so the
    # restored keys are added NOT VALID: enforced for new rows, not re-checked against old ones.
    for name, (table, definition) in RESTORED_REFERENCES.items():
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition} NOT VALID")
