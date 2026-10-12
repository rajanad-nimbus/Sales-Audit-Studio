"""Persist reason for rejecting a proposed transaction correction."""

import sqlalchemy as sa
from alembic import op

revision = "0168"
down_revision = "0167"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "transaction_adjustments",
        sa.Column("review_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("transaction_adjustments", "review_reason")
