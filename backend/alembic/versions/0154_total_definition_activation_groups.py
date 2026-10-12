"""Record atomic approval for related total-definition drafts."""

import sqlalchemy as sa
from alembic import op

revision = "0154"
down_revision = "0153"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_total_definitions", sa.Column("activation_group_id", sa.String(length=36)))
    op.create_table(
        "total_definition_activation_groups",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("member_definition_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("impact_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("submitted_by", sa.String(length=255), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.String(length=255)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("returned_by", sa.String(length=255)),
        sa.Column("returned_at", sa.DateTime(timezone=True)),
        sa.Column("return_reason", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("total_definition_activation_groups")
    op.drop_column("audit_total_definitions", "activation_group_id")
