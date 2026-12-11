"""Rows of a transaction carry its business date; a linked return carries its sale's.

Expand step for partitioning. Backfills from the parent, then checks the shape in the database and
refuses any later change of a business date (the application also stamps it on every insert).
"""

import sqlalchemy as sa
from alembic import op
from model_base import business_date_check

revision = "0187"
down_revision = "0186"
branch_labels = None
depends_on = None

STRICT = "'^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'"

# table, key to the parent, parent table, whether the date may stay empty
CHILDREN = [
    ("transaction_lines", "transaction_id", "canonical_transactions", False),
    ("transaction_taxes", "transaction_id", "canonical_transactions", False),
    ("transaction_discounts", "transaction_id", "canonical_transactions", False),
    ("transaction_tenders", "transaction_id", "canonical_transactions", False),
    ("transaction_adjustments", "transaction_id", "canonical_transactions", True),
    ("exception_transactions", "transaction_id", "canonical_transactions", False),
    ("register_event_adjustments", "event_id", "register_events", False),
]
DATED = ["canonical_transactions", *(table for table, *_ in CHILDREN)]


def _check(table: str, column: str = "business_date", *, nullable: bool = False) -> None:
    """The same text the models declare, so the two cannot drift apart."""
    constraint = business_date_check(table, column, nullable=nullable)
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint.name} CHECK ({constraint.sqltext})")


def upgrade() -> None:
    for table, key, parent, nullable in CHILDREN:
        op.add_column(table, sa.Column("business_date", sa.String(10), nullable=True))
        op.execute(
            f"UPDATE {table} AS c SET business_date = p.business_date "
            f"FROM {parent} AS p WHERE p.id = c.{key}"
        )
        if not nullable:
            op.alter_column(table, "business_date", nullable=False)
        _check(table, nullable=nullable)
    op.add_column("canonical_transactions", sa.Column("original_business_date", sa.String(10)))
    op.execute(
        "UPDATE canonical_transactions AS r SET original_business_date = s.business_date "
        "FROM canonical_transactions AS s WHERE s.id = r.original_transaction_id"
    )
    _check("canonical_transactions")
    _check("canonical_transactions", "original_business_date", nullable=True)
    op.execute(
        "ALTER TABLE canonical_transactions ADD CONSTRAINT ck_ct_original_business_date "
        "CHECK (original_transaction_id IS NULL OR original_business_date IS NOT NULL)"
    )

    # Postgres also checks the digits and the calendar range strictly, and refuses any change.
    op.execute(
        f"""
        CREATE FUNCTION require_business_date_digits() RETURNS trigger AS $$
        BEGIN
            IF NEW.business_date IS NOT NULL AND NEW.business_date !~ {STRICT} THEN
                RAISE EXCEPTION 'business_date must be a real YYYY-MM-DD date';
            END IF;
            RETURN NEW;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE FUNCTION forbid_business_date_change() RETURNS trigger AS $$
        BEGIN
            IF NEW.business_date IS DISTINCT FROM OLD.business_date THEN
                RAISE EXCEPTION 'business_date cannot change after receipt';
            END IF;
            RETURN NEW;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE FUNCTION forbid_transaction_business_date_change() RETURNS trigger AS $$
        BEGIN
            IF NEW.business_date IS DISTINCT FROM OLD.business_date
               OR (OLD.original_business_date IS NOT NULL
                   AND NEW.original_business_date IS DISTINCT FROM OLD.original_business_date) THEN
                RAISE EXCEPTION 'business_date cannot change after receipt';
            END IF;
            RETURN NEW;
        END $$ LANGUAGE plpgsql
        """
    )
    for table in DATED:
        function = (
            "forbid_transaction_business_date_change"
            if table == "canonical_transactions"
            else "forbid_business_date_change"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_business_date_digits BEFORE INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION require_business_date_digits()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_business_date_fixed BEFORE UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}()"
        )


def downgrade() -> None:
    for table in DATED:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_business_date_fixed ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_business_date_digits ON {table}")
    op.execute("DROP FUNCTION IF EXISTS require_business_date_digits()")
    op.execute("DROP FUNCTION IF EXISTS forbid_business_date_change()")
    op.execute("DROP FUNCTION IF EXISTS forbid_transaction_business_date_change()")
    for name in (
        "ck_ct_original_business_date",
        "ck_canonical_transactions_original_business_date",
        "ck_canonical_transactions_business_date",
    ):
        op.execute(f"ALTER TABLE canonical_transactions DROP CONSTRAINT IF EXISTS {name}")
    op.drop_column("canonical_transactions", "original_business_date")
    for table, *_ in reversed(CHILDREN):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS ck_{table}_business_date")
        op.drop_column(table, "business_date")
