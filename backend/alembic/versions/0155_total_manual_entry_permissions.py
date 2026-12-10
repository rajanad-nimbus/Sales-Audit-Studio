"""Store total Store/HQ manual-entry permissions."""

import sqlalchemy as sa
from alembic import op

revision = "0155"
down_revision = "0154"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "audit_total_definitions",
        sa.Column(
            "store_override_allowed", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "audit_total_definitions",
        sa.Column("hq_override_allowed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("audit_total_definitions", "hq_override_allowed")
    op.drop_column("audit_total_definitions", "store_override_allowed")
