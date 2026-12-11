"""Drop three transaction indexes that no query uses.

Evidence (development database at migration 0179, 2,729 transactions, statistics never reset):
``pg_stat_user_indexes.idx_scan`` was 0 for ix_canonical_transactions_{banner_id,chain_id,
transaction_date}, and no application query filters, joins or sorts on those columns. Indexes with
scans, or whose column the code does filter on (source_transaction_group_id, tender_type,
discount code, customer_id, detail_status), are kept: a small table never uses a secondary index,
so zero scans there is only proof when the code agrees.

On a partitioned table, dropping the parent index drops every partition's copy. To restore an index
use the pattern in alembic/PARTITIONED_INDEXES.md.
"""

from alembic import op

revision = "0190"
down_revision = "0189"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_canonical_transactions_banner_id": "banner_id",
    "ix_canonical_transactions_chain_id": "chain_id",
    "ix_canonical_transactions_transaction_date": "transaction_date",
}


def upgrade() -> None:
    for name in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")


def downgrade() -> None:
    for name, column in INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON canonical_transactions ({column});")
