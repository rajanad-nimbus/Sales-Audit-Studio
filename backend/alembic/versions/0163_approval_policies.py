"""Approval policy per scenario (needs approval or auto) and the record of automatic handling."""

import sqlalchemy as sa
from alembic import op

revision = "0163"
down_revision = "0162"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_policies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scenario_key", sa.String(64), nullable=False),
        sa.Column("exception_type", sa.String(64), nullable=False),
        sa.Column("scope", sa.JSON, nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("max_amount", sa.Numeric(15, 2)),
        sa.Column("daily_cap", sa.Integer),
        sa.Column("requested_mode", sa.String(20)),
        sa.Column("requested_by", sa.String(255)),
        sa.Column("requested_at", sa.DateTime(timezone=True)),
        sa.Column("approved_by", sa.String(255)),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("disabled_reason", sa.Text),
        sa.Column("updated_by", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_approval_policies_scenario_key", "approval_policies", ["scenario_key"], unique=True
    )
    op.create_index("ix_approval_policies_exception_type", "approval_policies", ["exception_type"])
    op.create_table(
        "approval_policy_uses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "policy_id", sa.String(36), sa.ForeignKey("approval_policies.id"), nullable=False
        ),
        sa.Column("case_id", sa.String(36), nullable=False),
        sa.Column("recommendation_id", sa.String(36), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column("undone_by", sa.String(255)),
        sa.Column("undo_reason", sa.Text),
    )
    op.create_index("ix_approval_policy_uses_policy_id", "approval_policy_uses", ["policy_id"])
    op.create_index("ix_approval_policy_uses_case_id", "approval_policy_uses", ["case_id"])
    op.create_index(
        "ix_approval_policy_uses_recommendation_id", "approval_policy_uses", ["recommendation_id"]
    )
    op.create_index("ix_approval_policy_uses_used_at", "approval_policy_uses", ["used_at"])


def downgrade() -> None:
    op.drop_table("approval_policy_uses")
    op.drop_table("approval_policies")
