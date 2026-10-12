"""Per-store POS cutoff for stores whose POS does not send a Day Close marker."""

import sqlalchemy as sa
from alembic import op

revision = "0176"
down_revision = "0175"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "store_pos_cutoffs",
        sa.Column("store_id", sa.String(50), primary_key=True),
        sa.Column("cutoff_time", sa.String(5), nullable=False),
        sa.Column("cutoff_day", sa.String(4), nullable=False, server_default="next"),
        sa.Column("cutoff_timezone", sa.String(64), nullable=False),
        sa.Column("updated_by", sa.String(255)),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("cutoff_day IN ('same', 'next')", name="ck_store_pos_cutoffs_day"),
    )


def downgrade() -> None:
    op.drop_table("store_pos_cutoffs")
