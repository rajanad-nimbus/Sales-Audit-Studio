"""Use evidence-accurate generic Product wording for SKU_NOT_FOUND."""

import sqlalchemy as sa
from alembic import op

revision = "0167"
down_revision = "0166"
branch_labels = None
depends_on = None

OLD_DESCRIPTION = "The item is either empty or does not exist in RMS."
NEW_DESCRIPTION = (
    "No matching Product was found in the Product table snapshot applied during this audit. "
    "This does not establish whether a Product was valid on the business date."
)
OLD_RECOMMENDATION = "Choose a item from the list."
NEW_RECOMMENDATION = (
    "Confirm the original POS Product code and status. Check the Product table and business-date "
    "effective dates before requesting a correction or Product setup."
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE sales_audit_error_definitions "
            "SET description = :new_description, recommended_solution = :new_recommendation "
            "WHERE code = 'SKU_NOT_FOUND' AND description = :old_description "
            "AND recommended_solution = :old_recommendation"
        ).bindparams(
            new_description=NEW_DESCRIPTION,
            new_recommendation=NEW_RECOMMENDATION,
            old_description=OLD_DESCRIPTION,
            old_recommendation=OLD_RECOMMENDATION,
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE sales_audit_error_definitions "
            "SET description = :old_description, recommended_solution = :old_recommendation "
            "WHERE code = 'SKU_NOT_FOUND' AND description = :new_description "
            "AND recommended_solution = :new_recommendation"
        ).bindparams(
            old_description=OLD_DESCRIPTION,
            old_recommendation=OLD_RECOMMENDATION,
            new_description=NEW_DESCRIPTION,
            new_recommendation=NEW_RECOMMENDATION,
        )
    )
