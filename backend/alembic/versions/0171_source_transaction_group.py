"""Preserve source transaction grouping for split canonical records."""

import sqlalchemy as sa
from alembic import op

revision = "0171"
down_revision = "0170"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "canonical_transactions",
        sa.Column("source_transaction_group_id", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "ix_canonical_transactions_source_transaction_group_id",
        "canonical_transactions",
        ["source_transaction_group_id"],
    )


def downgrade():
    op.drop_index(
        "ix_canonical_transactions_source_transaction_group_id",
        table_name="canonical_transactions",
    )
    op.drop_column("canonical_transactions", "source_transaction_group_id")
