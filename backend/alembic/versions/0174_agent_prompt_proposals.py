"""Agent prompt changes go through a proposal that a second administrator approves."""

import sqlalchemy as sa
from alembic import op

revision = "0174"
down_revision = "0173"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_prompt_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("restore_version", sa.Integer),
        sa.Column("base_version", sa.Integer),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("proposed_by", sa.String(255), nullable=False),
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(255)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_note", sa.String(500)),
        sa.Column("resulting_version", sa.Integer),
    )
    op.create_index("ix_agent_prompt_proposals_name", "agent_prompt_proposals", ["name"])
    op.create_index("ix_agent_prompt_proposals_status", "agent_prompt_proposals", ["status"])


def downgrade() -> None:
    op.drop_index("ix_agent_prompt_proposals_status", table_name="agent_prompt_proposals")
    op.drop_index("ix_agent_prompt_proposals_name", table_name="agent_prompt_proposals")
    op.drop_table("agent_prompt_proposals")
