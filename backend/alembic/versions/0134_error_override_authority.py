"""Configure Store or HQ authority for each sales audit error override."""

import sqlalchemy as sa
from alembic import op

revision = "0134"
down_revision = "0133"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sales_audit_error_definitions",
        sa.Column("override_authority", sa.String(length=10), nullable=False, server_default="HQ"),
    )
    op.create_check_constraint(
        "ck_sales_audit_error_override_authority",
        "sales_audit_error_definitions",
        "override_authority IN ('Store', 'HQ', 'Both')",
    )


def downgrade():
    op.drop_constraint(
        "ck_sales_audit_error_override_authority",
        "sales_audit_error_definitions",
        type_="check",
    )
    op.drop_column("sales_audit_error_definitions", "override_authority")
