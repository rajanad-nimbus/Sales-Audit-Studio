"""Track POS deliveries per Store Day for multi-file DCLOSE completion."""

import sqlalchemy as sa
from alembic import op

revision = "0148"
down_revision = "0147"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_settings", sa.Column("expected_delivery_count", sa.Integer()))
    op.create_check_constraint(
        "ck_source_settings_expected_delivery_count",
        "source_settings",
        "expected_delivery_count IS NULL OR expected_delivery_count >= 1",
    )
    op.create_table(
        "pos_delivery_receipts",
        sa.Column("store_id", sa.String(50), primary_key=True),
        sa.Column("business_date", sa.String(10), primary_key=True),
        sa.Column("delivery_id", sa.String(255), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_pos_delivery_receipt_store_day",
        "pos_delivery_receipts",
        ["store_id", "business_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_pos_delivery_receipt_store_day", table_name="pos_delivery_receipts")
    op.drop_table("pos_delivery_receipts")
    op.drop_constraint(
        "ck_source_settings_expected_delivery_count", "source_settings", type_="check"
    )
    op.drop_column("source_settings", "expected_delivery_count")
