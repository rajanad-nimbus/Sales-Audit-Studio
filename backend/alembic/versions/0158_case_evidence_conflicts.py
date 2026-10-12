"""Persist evidence conflicts and structured human evidence assessments."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSON

revision = "0158"
down_revision = "0157"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("evidence_requests", sa.Column("asserted_cause", sa.String(length=255)))
    op.add_column("evidence_requests", sa.Column("asserted_verdict", sa.String(length=20)))
    op.create_table(
        "evidence_conflicts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("case_id", sa.String(length=36), sa.ForeignKey("cases.id"), nullable=False),
        sa.Column("investigation_id", sa.String(length=36), nullable=False),
        sa.Column("requirement", sa.String(length=100), nullable=False),
        sa.Column("conflict_type", sa.String(length=32), nullable=False),
        sa.Column("cause", sa.String(length=255), nullable=False),
        sa.Column("left_evidence", JSON, nullable=False),
        sa.Column("right_evidence", JSON, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="Open"),
        sa.Column("selected_side", sa.String(length=16)),
        sa.Column("resolution_reason", sa.Text()),
        sa.Column("resolved_by", sa.String(length=255)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_evidence_conflicts_case_id", "evidence_conflicts", ["case_id"])
    op.create_index(
        "ix_evidence_conflicts_investigation_id", "evidence_conflicts", ["investigation_id"]
    )
    op.create_index("ix_evidence_conflicts_status", "evidence_conflicts", ["status"])
    op.create_index(
        "ix_evidence_conflicts_case_status",
        "evidence_conflicts",
        ["case_id", "status", "created_at"],
    )


def downgrade():
    op.drop_index("ix_evidence_conflicts_case_status", table_name="evidence_conflicts")
    op.drop_index("ix_evidence_conflicts_status", table_name="evidence_conflicts")
    op.drop_index("ix_evidence_conflicts_investigation_id", table_name="evidence_conflicts")
    op.drop_index("ix_evidence_conflicts_case_id", table_name="evidence_conflicts")
    op.drop_table("evidence_conflicts")
    op.drop_column("evidence_requests", "asserted_verdict")
    op.drop_column("evidence_requests", "asserted_cause")
