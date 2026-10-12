"""Consolidate assignments into the three supported business roles."""

from alembic import op

revision = "0175"
down_revision = "0174"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep prior assignments visible to administrators, but move them to the read-only fallback.
    op.execute(
        "UPDATE user_role_assignments SET role = 'viewer' "
        "WHERE role IN ('auditor', 'sales_audit_manager')"
    )


def downgrade() -> None:
    # Retired assignments remain Viewer on downgrade; reviving them could restore privileges.
    pass
