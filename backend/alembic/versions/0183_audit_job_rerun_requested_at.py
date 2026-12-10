"""A rerun asked for while a job runs is enqueued as of the request."""

import sqlalchemy as sa
from alembic import op

revision = "0183"
down_revision = "0182"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_jobs", sa.Column("rerun_requested_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("audit_jobs", "rerun_requested_at")
