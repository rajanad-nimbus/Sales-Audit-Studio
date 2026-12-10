"""Remove store-scoped roles and local user store assignments."""

import sqlalchemy as sa
from alembic import op

revision = "0135"
down_revision = "0134"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Remove retired business roles from both manually assigned and cached identity data.
    op.execute("DELETE FROM user_role_assignments WHERE role IN ('store_manager', 'store_staff')")
    op.execute("UPDATE verified_store_users SET role = 'viewer' WHERE role IN ('store_manager', 'store_staff')")
    op.drop_table("store_assignments")


def downgrade() -> None:
    op.create_table(
        "store_assignments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_identifier", sa.String(length=255), nullable=False),
        sa.Column("store_ids", sa.JSON(), nullable=False),
        sa.Column(
            "location_traits", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
        sa.Column("updated_by", sa.String(length=255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_identifier"),
    )
