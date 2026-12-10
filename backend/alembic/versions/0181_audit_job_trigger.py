"""Record what enqueued each audit job: an event, a cutoff timer or the safety-net sweep."""

import sqlalchemy as sa
from alembic import op

revision = "0181"
down_revision = "0180"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "audit_jobs",
        sa.Column("trigger", sa.String(20), nullable=False, server_default="event"),
    )


def downgrade() -> None:
    op.drop_column("audit_jobs", "trigger")
