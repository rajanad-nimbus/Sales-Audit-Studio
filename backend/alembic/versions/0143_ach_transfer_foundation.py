"""Add the Finance ACH estimate ledger and transfer configuration."""

import sqlalchemy as sa
from alembic import op

revision = "0143"
down_revision = "0142"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ach_store_estimates",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("store_id", sa.String(length=50), nullable=False),
        sa.Column("business_date", sa.String(length=10), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("estimated_deposit", sa.Numeric(15, 2), nullable=False),
        sa.Column("rationale", sa.String(length=500), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("estimated_deposit >= 0", name="ck_ach_estimate_nonnegative"),
    )
    op.create_index("ix_ach_store_estimates_store_id", "ach_store_estimates", ["store_id"])
    op.create_index(
        "ix_ach_store_estimates_business_date", "ach_store_estimates", ["business_date"]
    )
    op.create_index(
        "ix_ach_store_estimates_latest",
        "ach_store_estimates",
        ["store_id", "business_date", "version"],
    )
    op.create_table(
        "ach_transfer_configuration",
        sa.Column("id", sa.String(length=20), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("originator_name", sa.String(length=100)),
        sa.Column("originator_id", sa.String(length=20)),
        sa.Column("banks", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(length=255)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ach_transfer_configuration")
    op.drop_index("ix_ach_store_estimates_latest", table_name="ach_store_estimates")
    op.drop_index("ix_ach_store_estimates_business_date", table_name="ach_store_estimates")
    op.drop_index("ix_ach_store_estimates_store_id", table_name="ach_store_estimates")
    op.drop_table("ach_store_estimates")
