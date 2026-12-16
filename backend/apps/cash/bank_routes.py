"""Banks and the stores that bank with them (Foundation Data > Bank Store).

A bank-store row says which account a store deposits into. One account per store is its
consolidating account, the one its ACH transfer lands in. Account and routing numbers are held
in the deployment secret manager and are never stored here; ``account_reference`` only names them.
"""

import uuid
from datetime import UTC, datetime
from typing import Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cash.bank_lookup import consolidating_mappings
from apps.cash.models import ACHTransferConfiguration, Bank, BankStore
from apps.security.authentication import require_role
from apps.security.routes import known_store_codes
from apps.totals.currency import validate_currency

router = APIRouter(prefix="/api/foundation/bank-stores", tags=["Bank stores"])
READERS = ("finance", "it")
WRITERS = ("it",)


def _text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Value cannot be blank")
    return value


class BankBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    active: bool = True

    _name = field_validator("name")(lambda cls, value: _text(value))


class BankStoreBody(BaseModel):
    store_id: str = Field(min_length=1, max_length=50)
    account_type: Literal["Checking", "Savings"]
    consolidating: bool = False
    account_reference: str = Field(min_length=1, max_length=100)
    partner_country: str = Field(default="US", min_length=2, max_length=2)
    partner_currency: str = Field(default="USD", min_length=3, max_length=3)

    @field_validator("store_id", "account_reference")
    @classmethod
    def required_text(cls, value: str) -> str:
        return _text(value)

    @field_validator("partner_country")
    @classmethod
    def country(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise ValueError("Use a two-letter partner country code")
        return value

    @field_validator("partner_currency")
    @classmethod
    def currency(cls, value: str) -> str:
        return validate_currency(value)


class BankStoreChange(BaseModel):
    """Everything about a bank-store row except which store it is."""

    account_type: Literal["Checking", "Savings"]
    consolidating: bool = False
    account_reference: str = Field(min_length=1, max_length=100)
    partner_country: str = Field(default="US", min_length=2, max_length=2)
    partner_currency: str = Field(default="USD", min_length=3, max_length=3)

    _reference = field_validator("account_reference")(lambda cls, value: _text(value))
    _country = field_validator("partner_country")(BankStoreBody.country.__func__)
    _currency = field_validator("partner_currency")(BankStoreBody.currency.__func__)


def bank_view(bank: Bank, stores: int = 0) -> dict:
    return {
        "bank_id": bank.bank_id,
        "name": bank.name,
        "active": bank.active,
        "store_count": stores,
    }


def store_view(row: BankStore) -> dict:
    return {
        "bank_id": row.bank_id,
        "store_id": row.store_id,
        "account_type": row.account_type,
        "consolidating": row.consolidating,
        "account_reference": row.account_reference,
        "partner_country": row.partner_country,
        "partner_currency": row.partner_currency,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


async def mirror_to_configuration(db: AsyncSession) -> None:
    """Keep the ACH configuration's revision and its old JSON copy in step with the tables.

    The revision moves so an open ACH settings page knows its bank list is stale; the JSON copy
    is never read, but keeps a rollback of the migration from losing the mappings.
    """
    configuration = (
        await db.execute(
            select(ACHTransferConfiguration)
            .where(ACHTransferConfiguration.id == "default")
            .with_for_update()
        )
    ).scalar_one_or_none()
    if configuration is not None:
        configuration.banks = await consolidating_mappings(db)
        configuration.revision += 1


async def replace_consolidating_mappings(db: AsyncSession, mappings: list, actor: str) -> None:
    """Make the consolidating accounts exactly the given list (the ACH settings save).

    A store left out of the list keeps its account at the bank but stops being its consolidating
    one; nothing is deleted, so a mistaken save never loses account details.
    """
    now = datetime.now(UTC)
    wanted = {mapping.store_id: mapping for mapping in mappings}
    links = (await db.execute(select(BankStore))).scalars().all()
    for link in links:
        if link.consolidating and (
            link.store_id not in wanted or wanted[link.store_id].bank_id != link.bank_id
        ):
            link.consolidating = False
    await db.flush()
    for mapping in wanted.values():
        bank = await db.get(Bank, mapping.bank_id)
        if bank is None:
            bank = Bank(bank_id=mapping.bank_id)
            db.add(bank)
        bank.name, bank.updated_by, bank.updated_at = mapping.bank_name, actor, now
        link = next(
            (
                item
                for item in links
                if item.bank_id == mapping.bank_id and item.store_id == mapping.store_id
            ),
            None,
        )
        if link is None:
            link = BankStore(
                id=str(uuid.uuid4()), bank_id=mapping.bank_id, store_id=mapping.store_id
            )
            db.add(link)
            links.append(link)
        link.account_type = mapping.rdfi_account_type
        link.consolidating = True
        link.account_reference = mapping.consolidating_account
        link.partner_country, link.partner_currency = (
            mapping.partner_country,
            mapping.partner_currency,
        )
        link.updated_by, link.updated_at = actor, now
        await db.flush()


def audit(db: AsyncSession, event: str, user: dict, bank_id: str, text: str, **state) -> None:
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type=event,
            actor=user.get("user") or "ontology.user",
            object_type="Bank",
            object_id=bank_id,
            action_description=text,
            before_state=jsonable_encoder(state.get("before")),
            after_state=jsonable_encoder(state.get("after")),
        )
    )


async def load_bank(db: AsyncSession, bank_id: str) -> Bank:
    bank = await db.get(Bank, bank_id)
    if bank is None:
        raise HTTPException(status_code=404, detail="Bank not found")
    return bank


async def load_link(db: AsyncSession, bank_id: str, store_id: str) -> BankStore:
    link = (
        await db.execute(
            select(BankStore).where(BankStore.bank_id == bank_id, BankStore.store_id == store_id)
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(status_code=404, detail="This store has no account at this bank")
    return link


async def require_free_consolidating(
    db: AsyncSession, store_id: str, *, besides: BankStore | None = None
) -> None:
    other = (
        await db.execute(
            select(BankStore).where(
                BankStore.store_id == store_id, BankStore.consolidating.is_(True)
            )
        )
    ).scalar_one_or_none()
    if other is not None and other is not besides:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Store {store_id} already has a consolidating account at {other.bank_id}. "
                "Clear that one first."
            ),
        )


@router.get("")
async def list_banks(db: AsyncSession = Depends(get_db), _: dict = Depends(require_role(*READERS))):
    counts = dict(
        (
            await db.execute(select(BankStore.bank_id, func.count()).group_by(BankStore.bank_id))
        ).all()
    )
    banks = (await db.execute(select(Bank).order_by(Bank.name, Bank.bank_id))).scalars().all()
    return [bank_view(bank, counts.get(bank.bank_id, 0)) for bank in banks]


@router.put("/{bank_id}")
async def save_bank(
    bank_id: str,
    body: BankBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    """Add a bank or rename it. A bank that still has stores can be switched off, not removed."""
    bank_id = bank_id.strip()
    if not bank_id or len(bank_id) > 50:
        raise HTTPException(status_code=422, detail="Bank ID must be 1 to 50 characters")
    bank = await db.get(Bank, bank_id)
    before = bank_view(bank) if bank else None
    if bank is None:
        bank = Bank(bank_id=bank_id)
        db.add(bank)
    bank.name, bank.active = body.name, body.active
    bank.updated_by, bank.updated_at = user.get("user") or "ontology.user", datetime.now(UTC)
    audit(
        db,
        "BANK_SAVED",
        user,
        bank_id,
        f"Bank {bank_id} {'updated' if before else 'added'}",
        before=before,
        after=bank_view(bank),
    )
    await db.commit()
    stores = await db.scalar(
        select(func.count()).select_from(BankStore).where(BankStore.bank_id == bank_id)
    )
    return bank_view(bank, stores or 0)


@router.get("/{bank_id}/stores")
async def list_bank_stores(
    bank_id: str,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role(*READERS)),
):
    await load_bank(db, bank_id)
    rows = (
        (
            await db.execute(
                select(BankStore).where(BankStore.bank_id == bank_id).order_by(BankStore.store_id)
            )
        )
        .scalars()
        .all()
    )
    return [store_view(row) for row in rows]


@router.post("/{bank_id}/stores", status_code=201)
async def add_bank_store(
    bank_id: str,
    body: BankStoreBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    bank = await load_bank(db, bank_id)
    if not bank.active:
        raise HTTPException(status_code=409, detail="This bank is switched off")
    if body.store_id not in set(await known_store_codes(db)):
        raise HTTPException(status_code=422, detail=f"Store {body.store_id} is not a known store")
    if (
        await db.execute(
            select(BankStore.id).where(
                BankStore.bank_id == bank_id, BankStore.store_id == body.store_id
            )
        )
    ).first():
        raise HTTPException(
            status_code=409, detail=f"Store {body.store_id} already has an account at this bank"
        )
    if body.consolidating:
        await require_free_consolidating(db, body.store_id)
    link = BankStore(
        id=str(uuid.uuid4()),
        bank_id=bank_id,
        **body.model_dump(),
        updated_by=user.get("user") or "ontology.user",
        updated_at=datetime.now(UTC),
    )
    db.add(link)
    audit(
        db,
        "BANK_STORE_ADDED",
        user,
        bank_id,
        f"Store {body.store_id} added to bank {bank_id}",
        after=store_view(link),
    )
    await mirror_to_configuration(db)
    await db.commit()
    return store_view(link)


@router.put("/{bank_id}/stores/{store_id}")
async def change_bank_store(
    bank_id: str,
    store_id: str,
    body: BankStoreChange,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    link = await load_link(db, bank_id, store_id)
    before = store_view(link)
    if body.consolidating:
        await require_free_consolidating(db, store_id, besides=link)
    for field, value in body.model_dump().items():
        setattr(link, field, value)
    link.updated_by, link.updated_at = user.get("user") or "ontology.user", datetime.now(UTC)
    audit(
        db,
        "BANK_STORE_CHANGED",
        user,
        bank_id,
        f"Store {store_id} changed at bank {bank_id}",
        before=before,
        after=store_view(link),
    )
    await mirror_to_configuration(db)
    await db.commit()
    return store_view(link)


@router.delete("/{bank_id}/stores/{store_id}", status_code=204)
async def delete_bank_store(
    bank_id: str,
    store_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*WRITERS)),
):
    link = await load_link(db, bank_id, store_id)
    before = store_view(link)
    await db.delete(link)
    audit(
        db,
        "BANK_STORE_DELETED",
        user,
        bank_id,
        f"Store {store_id} removed from bank {bank_id}",
        before=before,
    )
    await mirror_to_configuration(db)
    await db.commit()
    return Response(status_code=204)
