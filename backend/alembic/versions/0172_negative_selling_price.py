"""Define the configured negative selling price audit finding."""

import sqlalchemy as sa
from alembic import op

revision = "0172"
down_revision = "0171"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "INSERT INTO sales_audit_error_definitions "
            "(code, description, short_description, form, tab, recommended_solution) "
            "SELECT 'NEGATIVE_SELLING_PRICE', "
            "'An approved audit rule found a negative selling price on a Sale item line.', "
            "'Negative selling price', 'Transaction', 'Items', "
            "'Review the source POS record and request a corrected source record or approved source mapping review.' "
            "WHERE NOT EXISTS (SELECT 1 FROM sales_audit_error_definitions "
            "WHERE code = 'NEGATIVE_SELLING_PRICE')"
        )
    )


def downgrade():
    op.execute(
        sa.text(
            "DELETE FROM sales_audit_error_definitions WHERE code = 'NEGATIVE_SELLING_PRICE'"
        )
    )
