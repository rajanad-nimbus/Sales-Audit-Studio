import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


def test_tender_missing_recommendation_waits_for_source_sync_without_overwriting_custom_copy():
    migration_path = (
        Path(__file__).resolve().parents[3]
        / "alembic/versions/0191_tender_missing_sync_guidance.py"
    )
    spec = importlib.util.spec_from_file_location("tender_missing_sync_guidance", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE sales_audit_error_definitions "
                    "(code VARCHAR(100) PRIMARY KEY, recommended_solution TEXT NOT NULL)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO sales_audit_error_definitions (code, recommended_solution) "
                    "VALUES ('TENDER_MISSING', :legacy), ('CUSTOM', 'Keep approved custom wording')"
                ),
                {"legacy": migration.OLD_RECOMMENDATION},
            )
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                upgraded = connection.execute(
                    text(
                        "SELECT code, recommended_solution "
                        "FROM sales_audit_error_definitions ORDER BY code"
                    )
                ).all()
                assert upgraded == [
                    ("CUSTOM", "Keep approved custom wording"),
                    ("TENDER_MISSING", migration.NEW_RECOMMENDATION),
                ]
                assert "request" not in migration.NEW_RECOMMENDATION.lower()
                assert "synchronized POS tender detail" in migration.NEW_RECOMMENDATION

                migration.downgrade()
                restored = connection.execute(
                    text(
                        "SELECT recommended_solution FROM sales_audit_error_definitions "
                        "WHERE code = 'TENDER_MISSING'"
                    )
                ).scalar_one()
                assert restored == migration.OLD_RECOMMENDATION
    finally:
        engine.dispose()
