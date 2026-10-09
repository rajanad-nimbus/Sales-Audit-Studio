"""Persist sales audit customer contact/address details per transaction."""

import sqlalchemy as sa
from alembic import op

revision = "0146"
down_revision = "0145"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("canonical_transactions", sa.Column("customer_details", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("canonical_transactions", "customer_details")
