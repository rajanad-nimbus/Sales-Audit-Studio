"""Define the excessive post-void audit finding."""

import sqlalchemy as sa
from alembic import op

revision = "0169"
down_revision = "0168"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "INSERT INTO sales_audit_error_definitions "
            "(code, description, short_description, form, tab, recommended_solution) "
            "SELECT 'EXCESSIVE_VOIDS', "
            "'The approved post-void count threshold was exceeded for this Store Day scope.', "
            "'Excessive post-voids', 'Non Transactional', NULL, "
            "'Review the scoped post-void events and approved threshold with the store manager.' "
            "WHERE NOT EXISTS (SELECT 1 FROM sales_audit_error_definitions "
            "WHERE code = 'EXCESSIVE_VOIDS')"
        )
    )


def downgrade():
    op.execute(
        sa.text(
            "DELETE FROM sales_audit_error_definitions WHERE code = 'EXCESSIVE_VOIDS'"
        )
    )
