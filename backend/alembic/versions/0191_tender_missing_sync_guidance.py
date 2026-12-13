"""Replace evidence-request wording with source-sync guidance for missing tenders."""

import sqlalchemy as sa
from alembic import op

revision = "0191"
down_revision = "0190"
branch_labels = None
depends_on = None

OLD_RECOMMENDATION = (
    "Request the source tender detail, add an evidenced tender through approved review, and re-audit."
)
NEW_RECOMMENDATION = (
    "Wait for synchronized POS tender detail or linked payment records. Keep the case open until "
    "source data is available. Add a tender only when synchronized source evidence verifies the "
    "row and an authorized review approves it; then re-audit."
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE sales_audit_error_definitions "
            "SET recommended_solution = :new_recommendation "
            "WHERE code = 'TENDER_MISSING' AND recommended_solution = :old_recommendation"
        ).bindparams(
            new_recommendation=NEW_RECOMMENDATION,
            old_recommendation=OLD_RECOMMENDATION,
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE sales_audit_error_definitions "
            "SET recommended_solution = :old_recommendation "
            "WHERE code = 'TENDER_MISSING' AND recommended_solution = :new_recommendation"
        ).bindparams(
            old_recommendation=OLD_RECOMMENDATION,
            new_recommendation=NEW_RECOMMENDATION,
        )
    )
