"""Record the supplier hierarchy level of voucher income partners.

Revision ID: 0137
Revises: 0136
"""

import sqlalchemy as sa
from alembic import op

revision = "0137"
down_revision = "0136"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "voucher_routing_policy",
        sa.Column("income_partner_type", sa.String(length=2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("voucher_routing_policy", "income_partner_type")
