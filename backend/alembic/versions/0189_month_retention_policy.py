"""Transactions and their child tables are dropped by month after 13 months, archived first."""

from alembic import op

revision = "0189"
down_revision = "0188"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO retention_policies
            (id, dataset, retain_days, archive_before_purge, updated_by, updated_at)
        SELECT gen_random_uuid()::text, 'transaction_months', 396, true, 'migration 0189', now()
        WHERE NOT EXISTS (SELECT 1 FROM retention_policies WHERE dataset = 'transaction_months')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM retention_policies WHERE dataset = 'transaction_months'")
