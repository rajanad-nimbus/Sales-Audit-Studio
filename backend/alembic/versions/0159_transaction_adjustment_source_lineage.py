"""Link approved transaction corrections to their source record."""

import sqlalchemy as sa
from alembic import op

revision = "0159"
down_revision = "0158"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "transaction_adjustments",
        sa.Column(
            "source_record_id",
            sa.String(length=36),
            sa.ForeignKey("source_records.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_transaction_adjustments_source_record_id",
        "transaction_adjustments",
        ["source_record_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_transaction_adjustments_source_record_id",
        table_name="transaction_adjustments",
    )
    op.drop_column("transaction_adjustments", "source_record_id")
