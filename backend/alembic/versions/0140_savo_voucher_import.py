"""Import Oracle SAVO voucher lifecycle records."""

import sqlalchemy as sa
from alembic import op

revision = "0140"
down_revision = "0139"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("vouchers", "amount", type_=sa.Numeric(20, 4), existing_type=sa.Numeric(15, 2))
    op.alter_column(
        "voucher_identities", "amount", type_=sa.Numeric(20, 4), existing_type=sa.Numeric(15, 2)
    )
    op.add_column("vouchers", sa.Column("savo_sequence", sa.String(length=20)))
    op.add_column("vouchers", sa.Column("redeemed_amount", sa.Numeric(20, 4)))
    op.add_column("vouchers", sa.Column("savo_details", sa.JSON()))
    op.create_index("uq_vouchers_savo_sequence", "vouchers", ["savo_sequence"], unique=True)
    op.create_table(
        "voucher_savo_imports",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("header_timestamp", sa.String(length=14), nullable=False),
        sa.Column("business_date", sa.String(length=10), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("applied_count", sa.Integer(), nullable=False),
        sa.Column("rejected_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("rejects", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_sha256", name="uq_voucher_savo_import_file"),
    )


def downgrade() -> None:
    op.drop_table("voucher_savo_imports")
    op.drop_index("uq_vouchers_savo_sequence", table_name="vouchers")
    op.drop_column("vouchers", "savo_details")
    op.drop_column("vouchers", "redeemed_amount")
    op.drop_column("vouchers", "savo_sequence")
    op.alter_column(
        "voucher_identities", "amount", type_=sa.Numeric(15, 2), existing_type=sa.Numeric(20, 4)
    )
    op.alter_column("vouchers", "amount", type_=sa.Numeric(15, 2), existing_type=sa.Numeric(20, 4))
