"""Record selected Manage Data template in Foundation import processes."""

import sqlalchemy as sa
from alembic import op

revision = "0136"
down_revision = "0135"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "foundation_import_runs",
        sa.Column("template_name", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("foundation_import_runs", "template_name")
