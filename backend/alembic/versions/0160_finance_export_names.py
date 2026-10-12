"""Use generic Finance naming for audited sales exports."""

from alembic import op

revision = "0160"
down_revision = "0159"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """UPDATE export_destinations
           SET name = 'Finance totals export'
           WHERE name = 'ERP/GL file drop'
             AND NOT EXISTS (
               SELECT 1 FROM export_destinations
               WHERE name = 'Finance totals export'
             )"""
    )
    op.execute(
        """UPDATE connectors
           SET name = 'Finance export'
           WHERE name = 'ERP / GL'
             AND NOT EXISTS (
               SELECT 1 FROM connectors WHERE name = 'Finance export'
             )"""
    )


def downgrade() -> None:
    op.execute(
        """UPDATE export_destinations
           SET name = 'ERP/GL file drop'
           WHERE name = 'Finance totals export'
             AND NOT EXISTS (
               SELECT 1 FROM export_destinations
               WHERE name = 'ERP/GL file drop'
             )"""
    )
    op.execute(
        """UPDATE connectors
           SET name = 'ERP / GL'
           WHERE name = 'Finance export'
             AND NOT EXISTS (
               SELECT 1 FROM connectors WHERE name = 'ERP / GL'
             )"""
    )
