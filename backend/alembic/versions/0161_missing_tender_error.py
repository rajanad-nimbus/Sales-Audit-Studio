"""Add a distinct audit error for a sale with no tender detail rows."""

import sqlalchemy as sa
from alembic import op

revision = "0161"
down_revision = "0160"
branch_labels = None
depends_on = None

COLUMNS = ("code", "description", "short_description", "form", "tab", "recommended_solution")
ROW = (
    "TENDER_MISSING",
    "A nonzero sale has no tender detail rows.",
    "Missing tender",
    "Transaction Detail",
    None,
    "Request the source tender detail, add an evidenced tender through approved review, and re-audit.",
)


def upgrade() -> None:
    values = ", ".join(
        "NULL" if value is None else "'" + value.replace("'", "''") + "'" for value in ROW
    )
    op.execute(
        sa.text(
            f"INSERT INTO sales_audit_error_definitions ({', '.join(COLUMNS)}) "
            f"SELECT {values} WHERE NOT EXISTS "
            f"(SELECT 1 FROM sales_audit_error_definitions WHERE code = 'TENDER_MISSING')"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM sales_audit_error_definitions WHERE code = 'TENDER_MISSING'"))
