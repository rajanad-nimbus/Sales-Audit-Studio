"""Versioned agent prompts: every saved wording is kept, one is active."""

import sqlalchemy as sa
from alembic import op

revision = "0164"
down_revision = "0163"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_prompt_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("note", sa.String(300), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "version", name="uq_agent_prompt_version"),
    )
    op.create_index("ix_agent_prompt_versions_name", "agent_prompt_versions", ["name"])


def downgrade() -> None:
    op.drop_index("ix_agent_prompt_versions_name", table_name="agent_prompt_versions")
    op.drop_table("agent_prompt_versions")
