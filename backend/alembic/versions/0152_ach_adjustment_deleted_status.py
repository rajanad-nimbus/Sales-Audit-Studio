"""Allow audited deletion of ACH maintenance adjustments."""

from alembic import op

revision = "0152"
down_revision = "0151"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ach_adjustments") as batch:
        batch.drop_constraint("ck_ach_adjustment_status", type_="check")
        batch.create_check_constraint(
            "ck_ach_adjustment_status", "status IN ('Active', 'Reversed', 'Deleted')"
        )


def downgrade() -> None:
    with op.batch_alter_table("ach_adjustments") as batch:
        batch.drop_constraint("ck_ach_adjustment_status", type_="check")
        batch.create_check_constraint(
            "ck_ach_adjustment_status", "status IN ('Active', 'Reversed')"
        )
