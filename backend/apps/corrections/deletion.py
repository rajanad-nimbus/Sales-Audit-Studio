"""Snapshot and lifecycle helpers for governed whole-transaction deletion."""

import hashlib
import json

from sqlalchemy import select

from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)


async def transaction_deletion_snapshot(db, transaction: CanonicalTransaction) -> str:
    """Fingerprint transaction and detail state so Finance cannot approve a stale deletion."""
    tables = (TransactionLine, TransactionDiscount, TransactionTax, TransactionTender)
    snapshot = {
        "transaction": {
            column.name: getattr(transaction, column.name)
            for column in CanonicalTransaction.__table__.columns
        }
    }
    for model in tables:
        rows = (
            (
                await db.execute(
                    select(model)
                    .where(model.transaction_id == transaction.id)
                    .order_by(model.id)
                )
            )
            .scalars()
            .all()
        )
        snapshot[model.__tablename__] = [
            {column.name: getattr(row, column.name) for column in model.__table__.columns}
            for row in rows
        ]
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


async def transaction_export_object_ids(db, transaction: CanonicalTransaction) -> list[str]:
    """Return transaction and line identities that destination datasets may have reserved."""
    line_ids = (
        await db.execute(
            select(TransactionLine.id).where(TransactionLine.transaction_id == transaction.id)
        )
    ).scalars().all()
    return [transaction.id, *line_ids]
