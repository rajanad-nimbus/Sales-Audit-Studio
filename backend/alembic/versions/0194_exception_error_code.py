"""Add the optional error code an exception was raised under."""

import sqlalchemy as sa
from alembic import op

revision = "0194"
down_revision = "0193"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("exceptions", sa.Column("error_code", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("exceptions", "error_code")
