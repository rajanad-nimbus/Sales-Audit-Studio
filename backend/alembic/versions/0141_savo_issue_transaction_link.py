"""Link SAVO voucher issuance to its imported sale transaction when present."""

import sqlalchemy as sa
from alembic import op

revision = "0141"
down_revision = "0140"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vouchers", sa.Column("issued_transaction_id", sa.String(length=36)))


def downgrade() -> None:
    op.drop_column("vouchers", "issued_transaction_id")
