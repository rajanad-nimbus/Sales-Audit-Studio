"""Define the excessive refund activity audit finding."""

from alembic import op
import sqlalchemy as sa

revision = "0170"
down_revision = "0169"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "INSERT INTO sales_audit_error_definitions "
            "(code, description, short_description, form, tab, recommended_solution) "
            "SELECT 'EXCESSIVE_REFUNDS', "
            "'The approved Return or Refund transaction count threshold was exceeded for this Store Day scope.', "
            "'Excessive refund activity', 'Non Transactional', NULL, "
            "'Review the scoped Return or Refund transactions and approved threshold with the store manager.' "
            "WHERE NOT EXISTS (SELECT 1 FROM sales_audit_error_definitions "
            "WHERE code = 'EXCESSIVE_REFUNDS')"
        )
    )


def downgrade():
    op.execute(
        sa.text(
            "DELETE FROM sales_audit_error_definitions WHERE code = 'EXCESSIVE_REFUNDS'"
        )
    )
