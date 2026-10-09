"""Store the sales audit today-estimated-deposit adjustment separately."""

import sqlalchemy as sa
from alembic import op

revision = "0151"
down_revision = "0150"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ach_store_estimates",
        sa.Column("today_estimated_adjustment", sa.Numeric(15, 2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ach_store_estimates", "today_estimated_adjustment")
