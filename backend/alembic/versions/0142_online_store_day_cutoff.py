"""Configure online Store Day cutoffs independently from delivery schedules."""

import sqlalchemy as sa
from alembic import op

revision = "0142"
down_revision = "0141"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_settings", sa.Column("store_day_cutoff_time", sa.String(length=5)))
    op.add_column(
        "source_settings", sa.Column("store_day_cutoff_timezone", sa.String(length=64))
    )
    op.execute(
        """
        UPDATE source_settings
        SET store_day_cutoff_time = sync_time,
            store_day_cutoff_timezone = COALESCE(sync_timezone, 'UTC')
        WHERE source_system = 'Shopify'
          AND sync_frequency = 'daily'
          AND sync_time IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_column("source_settings", "store_day_cutoff_timezone")
    op.drop_column("source_settings", "store_day_cutoff_time")
