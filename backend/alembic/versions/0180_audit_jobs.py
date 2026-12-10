"""Audit jobs: queued store-day work that worker processes claim with SKIP LOCKED."""

import sqlalchemy as sa
from alembic import op

revision = "0180"
down_revision = "0179"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("store_id", sa.String(50), nullable=False),
        sa.Column("business_date", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("priority", sa.Integer, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("claimed_by", sa.String(100)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rerun_requested", sa.Boolean, nullable=False),
        sa.Column("policy_id", sa.String(36)),
        sa.Column("last_error", sa.Text),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_audit_jobs_one_pending",
        "audit_jobs",
        ["kind", "store_id", "business_date"],
        unique=True,
        postgresql_where=sa.text("status = 'Pending'"),
        sqlite_where=sa.text("status = 'Pending'"),
    )
    op.create_index("ix_audit_jobs_claim", "audit_jobs", ["status", "priority", "enqueued_at"])
    op.create_index(
        "ix_audit_jobs_scope", "audit_jobs", ["kind", "store_id", "business_date", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_audit_jobs_scope", table_name="audit_jobs")
    op.drop_index("ix_audit_jobs_claim", table_name="audit_jobs")
    op.drop_index("uq_audit_jobs_one_pending", table_name="audit_jobs")
    op.drop_table("audit_jobs")
