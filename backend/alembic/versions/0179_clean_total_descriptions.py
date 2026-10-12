"""Remove vendor wording from stored total descriptions."""

from alembic import op

revision = "0179"
down_revision = "0178"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "update audit_total_definitions set description = "
        "regexp_replace(regexp_replace(description, '^[A-Za-z]+ calculated total', 'Calculated total'), "
        "'\\s*-\\s*[A-Za-z]+ required', '') "
        "where description ~ '^[A-Za-z]+ calculated total' or description ~ '-\\s*[A-Za-z]+ required'"
    )


def downgrade() -> None:
    pass
