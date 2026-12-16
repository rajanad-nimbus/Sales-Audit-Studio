"""Bank master, per-store bank accounts, and their link to the ACH transfer preview."""

import asyncio

import pytest
from apps.cash.ach_routes import (
    ACHBankMapping,
    ACHConfigurationBody,
    get_transfer_configuration,
    put_transfer_configuration,
)
from apps.cash.bank_routes import (
    BankBody,
    BankStoreBody,
    BankStoreChange,
    add_bank_store,
    change_bank_store,
    delete_bank_store,
    list_bank_stores,
    list_banks,
    save_bank,
)
from apps.controls.foundation.models import FoundationReference
from fastapi import HTTPException
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

IT = {"user": "it@example.test", "role": "it"}
FINANCE = {"user": "finance@example.test", "role": "finance"}


def run_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for code in ("S1", "S2"):
                    db.add(
                        FoundationReference(
                            id=f"store-{code}", category="Store", code=code, name=f"Store {code}"
                        )
                    )
                await db.commit()
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def account(store="S1", **over):
    return BankStoreBody(
        store_id=store, account_type="Checking", account_reference="VAULT/MAIN", **over
    )


async def bank(db, bank_id="B1", name="Main Bank"):
    return await save_bank(bank_id, BankBody(name=name), db, IT)


def test_banks_are_added_renamed_listed_and_audited():
    async def scenario(db):
        await bank(db)
        await save_bank("B1", BankBody(name="Main Bank Ltd"), db, IT)
        await add_bank_store("B1", account(), db, IT)

        listed = await list_banks(db, FINANCE)
        events = (await db.execute(select(AuditEvent.event_type))).scalars().all()

        assert listed == [
            {"bank_id": "B1", "name": "Main Bank Ltd", "active": True, "store_count": 1}
        ]
        assert events.count("BANK_SAVED") == 2
        assert "BANK_STORE_ADDED" in events

    run_db(scenario)


def test_a_store_must_be_known_and_listed_once_per_bank():
    async def scenario(db):
        await bank(db)
        with pytest.raises(HTTPException) as unknown:
            await add_bank_store("B1", account("NOPE"), db, IT)
        assert unknown.value.status_code == 422
        with pytest.raises(HTTPException) as missing_bank:
            await add_bank_store("B9", account(), db, IT)
        assert missing_bank.value.status_code == 404

        await add_bank_store("B1", account(), db, IT)
        with pytest.raises(HTTPException) as duplicate:
            await add_bank_store("B1", account(), db, IT)
        assert duplicate.value.status_code == 409

    run_db(scenario)


def test_a_store_has_at_most_one_consolidating_account():
    async def scenario(db):
        await bank(db)
        await bank(db, "B2", "Second Bank")
        await add_bank_store("B1", account(consolidating=True), db, IT)
        await add_bank_store("B2", account(), db, IT)

        with pytest.raises(HTTPException) as refused:
            await add_bank_store("B2", account("S1", consolidating=True), db, IT)
        with pytest.raises(HTTPException) as also:
            await change_bank_store(
                "B2",
                "S1",
                BankStoreChange(account_type="Savings", consolidating=True, account_reference="X"),
                db,
                IT,
            )
        # the existing consolidating account can still be edited
        kept = await change_bank_store(
            "B1",
            "S1",
            BankStoreChange(
                account_type="Savings", consolidating=True, account_reference="VAULT/NEW"
            ),
            db,
            IT,
        )

        assert refused.value.status_code == also.value.status_code == 409
        assert kept["account_type"] == "Savings" and kept["account_reference"] == "VAULT/NEW"

    run_db(scenario)


def test_a_store_can_be_removed_from_a_bank_and_the_removal_is_audited():
    async def scenario(db):
        await bank(db)
        await add_bank_store("B1", account(), db, IT)

        await delete_bank_store("B1", "S1", db, IT)

        assert await list_bank_stores("B1", db, FINANCE) == []
        with pytest.raises(HTTPException) as gone:
            await delete_bank_store("B1", "S1", db, IT)
        assert gone.value.status_code == 404
        events = (await db.execute(select(AuditEvent.event_type))).scalars().all()
        assert "BANK_STORE_DELETED" in events

    run_db(scenario)


def test_a_switched_off_bank_takes_no_new_stores():
    async def scenario(db):
        await save_bank("B1", BankBody(name="Old Bank", active=False), db, IT)
        with pytest.raises(HTTPException) as refused:
            await add_bank_store("B1", account(), db, IT)
        assert refused.value.status_code == 409

    run_db(scenario)


def mapping(store="S1", bank_id="B1", **over):
    return ACHBankMapping(
        store_id=store,
        bank_id=bank_id,
        bank_name="Main Bank",
        consolidating_account=over.pop("consolidating_account", "VAULT/MAIN"),
        partner_country="US",
        partner_currency="USD",
        rdfi_account_type="Checking",
    )


def test_the_ach_configuration_shows_each_stores_consolidating_account():
    async def scenario(db):
        await bank(db)
        await add_bank_store("B1", account(consolidating=True), db, IT)
        await add_bank_store("B1", account("S2"), db, IT)  # not consolidating

        configuration = await get_transfer_configuration(db, FINANCE)

        assert [row["store_id"] for row in configuration["banks"]] == ["S1"]
        assert configuration["banks"][0]["consolidating_account"] == "VAULT/MAIN"

    run_db(scenario)


def test_saving_the_ach_settings_updates_the_tables_without_losing_accounts():
    async def scenario(db):
        await bank(db)
        await add_bank_store("B1", account(consolidating=True), db, IT)
        await add_bank_store("B1", account("S2"), db, IT)
        current = await get_transfer_configuration(db, IT)

        saved = await put_transfer_configuration(
            ACHConfigurationBody(
                revision=current["revision"],
                originator_name="Retail Co",
                originator_id="1234567890",
                enabled=True,
                banks=[mapping("S2", consolidating_account="VAULT/S2")],
            ),
            db,
            IT,
        )

        stores = {row["store_id"]: row for row in await list_bank_stores("B1", db, IT)}
        assert [row["store_id"] for row in saved["banks"]] == ["S2"]
        # S1 stays at the bank, no longer consolidating; S2 took over
        assert stores["S1"]["consolidating"] is False
        assert stores["S2"]["consolidating"] and stores["S2"]["account_reference"] == "VAULT/S2"

    run_db(scenario)


def test_changing_a_bank_store_moves_the_ach_revision_so_open_settings_pages_reload():
    async def scenario(db):
        await bank(db)
        first = await put_transfer_configuration(
            ACHConfigurationBody(
                revision=0,
                originator_name="Retail Co",
                originator_id="1234567890",
                banks=[mapping()],
            ),
            db,
            IT,
        )
        await add_bank_store("B1", account("S2"), db, IT)

        after = await get_transfer_configuration(db, IT)

        assert after["revision"] == first["revision"] + 1

    run_db(scenario)
