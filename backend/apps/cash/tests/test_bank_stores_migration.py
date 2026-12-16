import importlib.util
import json
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


def test_existing_ach_bank_mappings_become_consolidating_bank_stores():
    path = Path(__file__).resolve().parents[3] / "alembic/versions/0193_bank_stores.py"
    spec = importlib.util.spec_from_file_location("bank_stores_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    mappings = [
        {
            "store_id": "S1",
            "bank_id": "B1",
            "bank_name": "Main Bank",
            "consolidating_account": "VAULT/S1",
            "partner_country": "US",
            "partner_currency": "USD",
            "rdfi_account_type": "Savings",
        },
        {"store_id": "S2", "bank_id": "B1", "bank_name": "Main Bank"},
        {"store_id": "S1", "bank_id": "B2", "bank_name": "Duplicate store, skipped"},
    ]
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE TABLE ach_transfer_configuration (id VARCHAR(20), banks JSON)")
            )
            connection.execute(
                text("INSERT INTO ach_transfer_configuration VALUES ('default', :banks)"),
                {"banks": json.dumps(mappings)},
            )
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
            banks = connection.execute(text("SELECT bank_id, name FROM banks")).all()
            stores = connection.execute(
                text(
                    "SELECT store_id, bank_id, account_type, consolidating, account_reference, "
                    "partner_country FROM bank_stores ORDER BY store_id"
                )
            ).all()

        assert banks == [("B1", "Main Bank")]
        assert stores == [
            ("S1", "B1", "Savings", 1, "VAULT/S1", "US"),
            ("S2", "B1", "Checking", 1, "B1", "US"),
        ]
    finally:
        engine.dispose()
