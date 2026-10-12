"""Add the audit error for a post void of a sale that was already exported."""

import sqlalchemy as sa
from alembic import op

revision = "0177"
down_revision = "0176"
branch_labels = None
depends_on = None


def upgrade():
    # Plain INSERT ... WHERE NOT EXISTS so the migration also renders offline (--sql).
    op.execute(
        sa.text(
            "INSERT INTO sales_audit_error_definitions "
            "(code, description, short_description, form, tab, recommended_solution) "
            "SELECT 'PVOID_AFTER_EXPORT', "
            "'A post void cancels a sale that was already exported.', "
            "'Post void after export', 'Transaction Detail', NULL, "
            "'Reverse the sale in the receiving system and record the reference.' "
            "WHERE NOT EXISTS "
            "(SELECT 1 FROM sales_audit_error_definitions WHERE code = 'PVOID_AFTER_EXPORT')"
        )
    )


def downgrade():
    op.execute(
        sa.text("DELETE FROM sales_audit_error_definitions WHERE code = 'PVOID_AFTER_EXPORT'")
    )
