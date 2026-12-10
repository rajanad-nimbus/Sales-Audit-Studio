"""Source payloads are purged after 90 days, archived first, by default."""

from alembic import op

revision = "0186"
down_revision = "0185"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Plain SQL so the chain also renders offline (--sql).
    op.execute(
        """
        INSERT INTO retention_policies
            (id, dataset, retain_days, archive_before_purge, updated_by, updated_at)
        SELECT gen_random_uuid()::text, 'source_payloads', 90, true, 'migration 0186', now()
        WHERE NOT EXISTS (SELECT 1 FROM retention_policies WHERE dataset = 'source_payloads')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM retention_policies WHERE dataset = 'source_payloads'")
