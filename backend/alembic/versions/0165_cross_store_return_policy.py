"""Configure whether exact return references can link across Stores."""

import sqlalchemy as sa
from alembic import op

revision = "0165"
down_revision = "0164"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_policies",
        sa.Column(
            "allow_cross_store_returns", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    op.drop_column("reconciliation_policies", "allow_cross_store_returns")
