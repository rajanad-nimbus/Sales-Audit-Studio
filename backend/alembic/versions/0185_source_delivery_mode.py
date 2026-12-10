"""A source delivers end-of-day or by trickle polling, with a polling interval."""

import sqlalchemy as sa
from alembic import op

revision = "0185"
down_revision = "0184"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("source_settings") as table:
        table.add_column(
            sa.Column("delivery_mode", sa.String(12), nullable=False, server_default="end-of-day")
        )
        table.add_column(
            sa.Column("poll_interval_minutes", sa.Integer, nullable=False, server_default="15")
        )
        table.create_check_constraint(
            "ck_source_settings_delivery_mode", "delivery_mode IN ('end-of-day', 'trickle')"
        )
        table.create_check_constraint(
            "ck_source_settings_poll_interval_minutes", "poll_interval_minutes >= 5"
        )


def downgrade() -> None:
    with op.batch_alter_table("source_settings") as table:
        table.drop_constraint("ck_source_settings_poll_interval_minutes", type_="check")
        table.drop_constraint("ck_source_settings_delivery_mode", type_="check")
        table.drop_column("poll_interval_minutes")
        table.drop_column("delivery_mode")
