"""Read-only lookups of a store's bank account details, shared by ACH and the UAR export."""

import re
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.cash.models import Bank, BankStore

# A UAR reference may name a bank detail of the store the total belongs to. These never carry an
# account or routing number, only the bank and the name of the account in the secret manager.
BANK_TOKENS = ("{bank_id}", "{bank_name}", "{bank_account_reference}", "{bank_account_type}")
_BRACED = re.compile(r"\{[^{}]*\}")


async def consolidating_mappings(
    db: AsyncSession, store_ids: Collection[str] | None = None
) -> list[dict]:
    """Each store's consolidating account, in the shape the ACH transfer preview reads."""
    query = (
        select(BankStore, Bank)
        .join(Bank, Bank.bank_id == BankStore.bank_id)
        .where(BankStore.consolidating.is_(True))
        .order_by(BankStore.store_id)
    )
    if store_ids is not None:
        query = query.where(BankStore.store_id.in_(store_ids))
    return [
        {
            "store_id": link.store_id,
            "bank_id": link.bank_id,
            "bank_name": bank.name,
            "consolidating_account": link.account_reference,
            "partner_country": link.partner_country,
            "partner_currency": link.partner_currency,
            "rdfi_account_type": link.account_type,
        }
        for link, bank in (await db.execute(query)).all()
    ]


def unknown_bank_tokens(text: str | None) -> list[str]:
    """Anything in braces that is not a bank token, so a typo is caught when it is saved."""
    return [token for token in _BRACED.findall(text or "") if token not in BANK_TOKENS]


def has_bank_tokens(text: str | None) -> bool:
    return any(token in (text or "") for token in BANK_TOKENS)


def expand_bank_tokens(text: str | None, mapping: dict) -> str:
    values = {
        "{bank_id}": mapping["bank_id"],
        "{bank_name}": mapping["bank_name"],
        "{bank_account_reference}": mapping["consolidating_account"],
        "{bank_account_type}": mapping["rdfi_account_type"],
    }
    result = text or ""
    for token, value in values.items():
        result = result.replace(token, value)
    return result
