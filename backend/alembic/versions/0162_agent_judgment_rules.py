"""Agent judgment rules, their evidence and use, and a flattened record of each human decision."""

import sqlalchemy as sa
from alembic import op

revision = "0162"
down_revision = "0161"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "judgment_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("rule_key", sa.String(64), nullable=False),
        sa.Column("exception_type", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("current_version", sa.Integer, nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("promoted_by", sa.String(255)),
        sa.Column("promoted_at", sa.DateTime(timezone=True)),
        sa.Column("retired_by", sa.String(255)),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_judgment_rules_rule_key", "judgment_rules", ["rule_key"], unique=True)
    op.create_index("ix_judgment_rules_exception_type", "judgment_rules", ["exception_type"])
    op.create_index("ix_judgment_rules_state", "judgment_rules", ["state"])
    op.create_index("ix_judgment_rules_type_state", "judgment_rules", ["exception_type", "state"])

    op.create_table(
        "judgment_rule_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("rule_id", sa.String(36), sa.ForeignKey("judgment_rules.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("scope", sa.JSON, nullable=False),
        sa.Column("guidance", sa.JSON, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("change_note", sa.Text),
        sa.Column("edited_by", sa.String(255), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("rule_id", "version", name="uq_judgment_rule_version"),
    )
    op.create_index("ix_judgment_rule_versions_rule_id", "judgment_rule_versions", ["rule_id"])

    op.create_table(
        "judgment_rule_evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("rule_id", sa.String(36), sa.ForeignKey("judgment_rules.id"), nullable=False),
        sa.Column("decision_signal_id", sa.String(36), nullable=False),
        sa.Column("case_id", sa.String(36), nullable=False),
        sa.Column("relation", sa.String(16), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("rule_id", "decision_signal_id", name="uq_judgment_rule_evidence"),
    )
    op.create_index("ix_judgment_rule_evidence_rule_id", "judgment_rule_evidence", ["rule_id"])
    op.create_index(
        "ix_judgment_rule_evidence_decision_signal_id",
        "judgment_rule_evidence",
        ["decision_signal_id"],
    )
    op.create_index("ix_judgment_rule_evidence_case_id", "judgment_rule_evidence", ["case_id"])

    op.create_table(
        "judgment_rule_applications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("rule_id", sa.String(36), sa.ForeignKey("judgment_rules.id"), nullable=False),
        sa.Column("rule_version", sa.Integer, nullable=False),
        sa.Column("case_id", sa.String(36), nullable=False),
        sa.Column("recommendation_id", sa.String(36), nullable=False),
        sa.Column("effect", sa.String(40), nullable=False),
        sa.Column("outcome", sa.String(16)),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_judgment_rule_applications_rule_id", "judgment_rule_applications", ["rule_id"]
    )
    op.create_index(
        "ix_judgment_rule_applications_case_id", "judgment_rule_applications", ["case_id"]
    )
    op.create_index(
        "ix_judgment_rule_applications_recommendation_id",
        "judgment_rule_applications",
        ["recommendation_id"],
    )

    op.create_table(
        "decision_signals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("human_decision_id", sa.String(36), nullable=False, unique=True),
        sa.Column("case_id", sa.String(36), nullable=False),
        sa.Column("recommendation_id", sa.String(36), nullable=False),
        sa.Column("exception_type", sa.String(64), nullable=False),
        sa.Column("store_id", sa.String(50), nullable=False),
        sa.Column("currency", sa.String(3)),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("disposition_type", sa.String(50), nullable=False),
        sa.Column("action_class", sa.String(50), nullable=False),
        sa.Column("expected_workflow", sa.Text),
        sa.Column("confidence", sa.String(20), nullable=False),
        sa.Column("decision", sa.String(50), nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_decision_signals_case_id", "decision_signals", ["case_id"])
    op.create_index(
        "ix_decision_signals_recommendation_id", "decision_signals", ["recommendation_id"]
    )
    op.create_index("ix_decision_signals_exception_type", "decision_signals", ["exception_type"])
    op.create_index("ix_decision_signals_decided_at", "decision_signals", ["decided_at"])
    op.create_index(
        "ix_decision_signals_type_decided", "decision_signals", ["exception_type", "decided_at"]
    )


def downgrade() -> None:
    for table in (
        "decision_signals",
        "judgment_rule_applications",
        "judgment_rule_evidence",
        "judgment_rule_versions",
        "judgment_rules",
    ):
        op.drop_table(table)
