"""Persist transaction lineage on individual reconciliation exceptions."""

from alembic import op
import sqlalchemy as sa


revision = "0149"
down_revision = "0148"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exception_transactions",
        sa.Column(
            "exception_id",
            sa.String(length=36),
            sa.ForeignKey("exceptions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "transaction_id",
            sa.String(length=36),
            sa.ForeignKey("canonical_transactions.id"),
            primary_key=True,
        ),
    )
    op.create_index(
        "ix_exception_transactions_transaction",
        "exception_transactions",
        ["transaction_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_exception_transactions_transaction", table_name="exception_transactions")
    op.drop_table("exception_transactions")
