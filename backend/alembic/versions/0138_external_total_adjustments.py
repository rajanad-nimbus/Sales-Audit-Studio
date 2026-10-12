"""Store Oracle SAIMPADJ external total adjustment imports."""

import sqlalchemy as sa
from alembic import op

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_total_adjustment_imports",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("header_timestamp", sa.String(length=14), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("staged_count", sa.Integer(), nullable=False),
        sa.Column("rejected_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("rejects", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_sha256", name="uq_external_total_adjustment_file"),
    )
    op.create_table(
        "external_total_adjustments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "import_id",
            sa.String(length=36),
            sa.ForeignKey("external_total_adjustment_imports.id"),
            nullable=False,
        ),
        sa.Column("line_id", sa.Integer(), nullable=False),
        sa.Column("source_system", sa.String(length=6), nullable=False),
        sa.Column("sign", sa.String(length=1), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("total_sequence", sa.String(length=20), nullable=False),
        sa.Column("store_id", sa.String(length=50), nullable=False),
        sa.Column("business_date", sa.String(length=10), nullable=False),
        sa.Column("total_id", sa.String(length=10), nullable=False),
        sa.Column("reference_1", sa.String(length=30), nullable=False),
        sa.Column("reference_2", sa.String(length=30), nullable=False),
        sa.Column("reference_3", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="Unmapped"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("import_id", "line_id", name="uq_external_total_adjustment_line"),
    )
    op.create_index(
        "ix_external_total_adjustments_import_id",
        "external_total_adjustments",
        ["import_id"],
    )
    op.create_index(
        "ix_external_total_adjustments_store_id",
        "external_total_adjustments",
        ["store_id"],
    )
    op.create_index(
        "ix_external_total_adjustments_business_date",
        "external_total_adjustments",
        ["business_date"],
    )
    op.create_index(
        "ix_external_total_adjustment_day",
        "external_total_adjustments",
        ["store_id", "business_date", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_external_total_adjustment_day", table_name="external_total_adjustments")
    op.drop_index(
        "ix_external_total_adjustments_business_date", table_name="external_total_adjustments"
    )
    op.drop_index("ix_external_total_adjustments_store_id", table_name="external_total_adjustments")
    op.drop_index(
        "ix_external_total_adjustments_import_id", table_name="external_total_adjustments"
    )
    op.drop_table("external_total_adjustments")
    op.drop_table("external_total_adjustment_imports")
