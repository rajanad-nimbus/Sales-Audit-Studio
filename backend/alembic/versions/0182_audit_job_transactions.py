"""Audit jobs can name the transactions they must look at (cross-store return re-audits)."""

import sqlalchemy as sa
from alembic import op

revision = "0182"
down_revision = "0181"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_jobs", sa.Column("transaction_ids", sa.JSON))


def downgrade() -> None:
    op.drop_column("audit_jobs", "transaction_ids")
