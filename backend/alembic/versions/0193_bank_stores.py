"""Add the bank master and per-store bank accounts, moving ACH bank mappings out of JSON."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0193"
down_revision = "0192"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "banks",
        sa.Column("bank_id", sa.String(length=50), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.String(length=255)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "bank_stores",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("bank_id", sa.String(length=50), sa.ForeignKey("banks.bank_id"), nullable=False),
        sa.Column("store_id", sa.String(length=50), nullable=False),
        sa.Column("account_type", sa.String(length=10), nullable=False),
        sa.Column("consolidating", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("account_reference", sa.String(length=100), nullable=False),
        sa.Column("partner_country", sa.String(length=2), nullable=False),
        sa.Column("partner_currency", sa.String(length=3), nullable=False),
        sa.Column("updated_by", sa.String(length=255)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("bank_id", "store_id", name="uq_bank_store"),
        sa.CheckConstraint("account_type IN ('Checking', 'Savings')", name="ck_bank_store_type"),
    )
    op.create_index("ix_bank_stores_store", "bank_stores", ["store_id"])
    op.create_index(
        "uq_bank_store_consolidating",
        "bank_stores",
        ["store_id"],
        unique=True,
        sqlite_where=sa.text("consolidating"),
        postgresql_where=sa.text("consolidating"),
    )

    if op.get_context().as_sql:
        return  # offline SQL rendering has no data to carry over

    # Carry over what IT already configured. Each old mapping was a store's consolidating account.
    bind = op.get_bind()
    configured = bind.execute(
        sa.text("SELECT banks FROM ach_transfer_configuration WHERE id = 'default'")
    ).scalar()
    if isinstance(configured, str):
        import json

        configured = json.loads(configured)
    banks = sa.table(
        "banks",
        sa.column("bank_id"),
        sa.column("name"),
        sa.column("active"),
        sa.column("updated_by"),
        sa.column("updated_at"),
    )
    stores = sa.table(
        "bank_stores",
        sa.column("id"),
        sa.column("bank_id"),
        sa.column("store_id"),
        sa.column("account_type"),
        sa.column("consolidating"),
        sa.column("account_reference"),
        sa.column("partner_country"),
        sa.column("partner_currency"),
        sa.column("updated_by"),
        sa.column("updated_at"),
    )
    now = datetime.now(UTC)
    seen_banks: set[str] = set()
    seen_stores: set[str] = set()
    for mapping in configured or []:
        bank_id, store_id = mapping.get("bank_id"), mapping.get("store_id")
        if not bank_id or not store_id or store_id in seen_stores:
            continue
        if bank_id not in seen_banks:
            seen_banks.add(bank_id)
            op.bulk_insert(
                banks,
                [
                    {
                        "bank_id": bank_id,
                        "name": mapping.get("bank_name") or bank_id,
                        "active": True,
                        "updated_by": "migration 0193",
                        "updated_at": now,
                    }
                ],
            )
        seen_stores.add(store_id)
        op.bulk_insert(
            stores,
            [
                {
                    "id": str(uuid.uuid4()),
                    "bank_id": bank_id,
                    "store_id": store_id,
                    "account_type": mapping.get("rdfi_account_type") or "Checking",
                    "consolidating": True,
                    "account_reference": mapping.get("consolidating_account") or bank_id,
                    "partner_country": mapping.get("partner_country") or "US",
                    "partner_currency": mapping.get("partner_currency") or "USD",
                    "updated_by": "migration 0193",
                    "updated_at": now,
                }
            ],
        )
    # The tables are now the source of truth; the old column stays, unread, for rollback.


def downgrade() -> None:
    op.drop_index("uq_bank_store_consolidating", table_name="bank_stores")
    op.drop_index("ix_bank_stores_store", table_name="bank_stores")
    op.drop_table("bank_stores")
    op.drop_table("banks")
