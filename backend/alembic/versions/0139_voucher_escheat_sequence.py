"""Allocate stable sales audit-style escheat sequence numbers to vouchers."""

import sqlalchemy as sa
from alembic import op

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vouchers", sa.Column("escheat_sequence", sa.String(length=20)))
    op.create_index(
        "uq_vouchers_escheat_sequence",
        "vouchers",
        ["escheat_sequence"],
        unique=True,
    )
    op.create_table(
        "voucher_escheat_sequences",
        sa.Column("id", sa.String(length=20), primary_key=True),
        sa.Column("next_value", sa.Numeric(20, 0), nullable=False),
        sa.Column("block_end", sa.Numeric(20, 0), nullable=False),
        sa.Column("block_size", sa.Integer(), nullable=False, server_default="100"),
        sa.CheckConstraint("next_value > 0", name="ck_voucher_escheat_sequence_next_positive"),
        sa.CheckConstraint("block_end >= 0", name="ck_voucher_escheat_sequence_block_nonnegative"),
        sa.CheckConstraint(
            "block_size > 0", name="ck_voucher_escheat_sequence_block_size_positive"
        ),
    )

    op.execute(
        sa.text(
            "UPDATE vouchers AS target SET escheat_sequence = CAST(("
            "SELECT COUNT(*) FROM vouchers AS prior "
            "WHERE prior.status = 'Escheated' AND ("
            "COALESCE(prior.escheated_on, '9999-12-31') < "
            "COALESCE(target.escheated_on, '9999-12-31') OR ("
            "COALESCE(prior.escheated_on, '9999-12-31') = "
            "COALESCE(target.escheated_on, '9999-12-31') "
            "AND prior.id <= target.id))) AS VARCHAR(20)) "
            "WHERE target.status = 'Escheated'"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO voucher_escheat_sequences (id, next_value, block_end, block_size) "
            "SELECT 'default', COUNT(*) + 1, COUNT(*), 100 FROM vouchers "
            "WHERE status = 'Escheated'"
        )
    )


def downgrade() -> None:
    op.drop_table("voucher_escheat_sequences")
    op.drop_index("uq_vouchers_escheat_sequence", table_name="vouchers")
    op.drop_column("vouchers", "escheat_sequence")
