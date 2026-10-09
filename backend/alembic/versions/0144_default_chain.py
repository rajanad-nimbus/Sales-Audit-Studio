"""Store Oracle ReSA Default Chain on canonical transactions."""

import sqlalchemy as sa
from alembic import op

revision = "0144"
down_revision = "0143"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("canonical_transactions", sa.Column("chain_id", sa.String(length=100)))
    op.create_index("ix_canonical_transactions_chain_id", "canonical_transactions", ["chain_id"])


def downgrade() -> None:
    op.drop_index("ix_canonical_transactions_chain_id", table_name="canonical_transactions")
    op.drop_column("canonical_transactions", "chain_id")
