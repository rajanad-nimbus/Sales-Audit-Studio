"""Record whether reconciliation comparison inputs were actually available."""

import sqlalchemy as sa
from alembic import op

revision = "0153"
down_revision = "0152"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_totals", sa.Column("comparison_status", sa.String(length=32)))


def downgrade() -> None:
    op.drop_column("audit_totals", "comparison_status")
