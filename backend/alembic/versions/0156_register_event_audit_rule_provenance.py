"""Store configured rule provenance on flagged register events."""

import sqlalchemy as sa
from alembic import op

revision = "0156"
down_revision = "0155"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("register_events", sa.Column("audit_rule_id", sa.String(length=100)))
    op.add_column("register_events", sa.Column("audit_rule_name", sa.String(length=200)))


def downgrade() -> None:
    op.drop_column("register_events", "audit_rule_name")
    op.drop_column("register_events", "audit_rule_id")
