"""Persist Oracle Store Banner context on canonical transactions."""

import sqlalchemy as sa
from alembic import op

revision = "0145"
down_revision = "0144"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("canonical_transactions", sa.Column("banner_id", sa.String(length=100)))
    op.create_index("ix_canonical_transactions_banner_id", "canonical_transactions", ["banner_id"])


def downgrade() -> None:
    op.drop_index("ix_canonical_transactions_banner_id", table_name="canonical_transactions")
    op.drop_column("canonical_transactions", "banner_id")
