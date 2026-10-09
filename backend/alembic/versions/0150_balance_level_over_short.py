"""Mark the Oracle-required OVRSHT_B total on existing installations."""

import sqlalchemy as sa
from alembic import op

revision = "0150"
down_revision = "0149"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "update audit_total_definitions set required_by_system = true "
            "where name = 'OVRSHT_B' and updated_by = 'system'"
        )
    )


def downgrade():
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "update audit_total_definitions set required_by_system = false "
            "where name = 'OVRSHT_B' and updated_by = 'system'"
        )
    )
