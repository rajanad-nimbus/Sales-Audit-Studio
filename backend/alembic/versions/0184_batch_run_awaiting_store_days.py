"""A jobs-mode batch run records the store-days whose jobs decide its outcome."""

import sqlalchemy as sa
from alembic import op

revision = "0184"
down_revision = "0183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("batch_runs", sa.Column("awaiting_store_days", sa.JSON))


def downgrade() -> None:
    op.drop_column("batch_runs", "awaiting_store_days")
