"""Index source and settlement scope for periodic bank reconciliation."""

from alembic import op

revision = "0147"
down_revision = "0146"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_ct_source_settlement_store",
        "canonical_transactions",
        ["source_lineage", "settlement_date", "store_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_ct_source_settlement_store", table_name="canonical_transactions")
