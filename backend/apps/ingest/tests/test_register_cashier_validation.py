"""Transaction identifiers are checked against maintained Register and Cashier references."""

import asyncio

import pytest
from apps.ingest.reconciliation import reconcile
from apps.ingest.service import ingest
from models import Base, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def transaction(record_id: str, *, register_id: str = "R1", cashier_id: str = "C1") -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "store_id": "S1",
        "amount": "10.00",
        "register_id": register_id,
        "cashier_id": cashier_id,
        "lines": [{"item_code": "A", "quantity": "1", "unit_price": "10.00"}],
        "tenders": [{"tender_type": "Cash", "amount": "10.00"}],
    }


@pytest.mark.parametrize(
    ("register_id", "cashier_id", "expected_error"),
    [
        ("UNKNOWN-REGISTER", "C1", "REGISTER_NOT_FOUND"),
        ("R1", "UNKNOWN-CASHIER", "CASHIER_NOT_FOUND"),
    ],
)
def test_unknown_pos_register_or_cashier_creates_an_audit_finding(
    register_id, cashier_id, expected_error
):
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="register-1", category="Register", code="R1", name="Register 1", active=True
                ),
                FoundationReference(
                    id="cashier-1", category="Cashier", code="C1", name="Cashier 1", active=True
                ),
            ]
        )
        await db.flush()
        await ingest(
            db,
            "POS",
            "identifier-check",
            [transaction("invalid-id", register_id=register_id, cashier_id=cashier_id)],
        )
        result = await reconcile(db, DAY)
        assert result["exceptions"].get(expected_error) == 1

    run_with_db(scenario)


@pytest.mark.parametrize(
    ("category", "field", "error_code"),
    [
        ("Register", "register_id", "REGISTER_NOT_FOUND"),
        ("Cashier", "cashier_id", "CASHIER_NOT_FOUND"),
    ],
)
def test_operator_reference_must_be_effective_on_the_transaction_date(category, field, error_code):
    async def scenario(db):
        db.add(
            FoundationReference(
                id="operator-ref",
                category=category,
                code="R1" if category == "Register" else "C1",
                name="Operator reference",
                active=True,
                attributes={"effective_from": "2026-10-02"},
            )
        )
        await db.flush()
        await ingest(db, "POS", "out-of-range", [transaction("out-of-range")])
        result = await reconcile(db, DAY)
        assert result["exceptions"].get(error_code) == 1

    run_with_db(scenario)


def test_effective_register_and_cashier_references_pass_for_the_transaction_date():
    async def scenario(db):
        db.add_all(
            [
                FoundationReference(
                    id="register-valid",
                    category="Register",
                    code="R1",
                    name="Register 1",
                    active=True,
                    attributes={"effective_from": "2026-09-01", "effective_to": "2026-10-31"},
                ),
                FoundationReference(
                    id="cashier-valid",
                    category="Cashier",
                    code="C1",
                    name="Cashier 1",
                    active=True,
                    attributes={"effective_from": "2026-10-01"},
                ),
            ]
        )
        await db.flush()
        await ingest(db, "POS", "valid-ids", [transaction("valid-ids")])
        result = await reconcile(db, DAY)
        assert result["exceptions"].get("REGISTER_NOT_FOUND", 0) == 0
        assert result["exceptions"].get("CASHIER_NOT_FOUND", 0) == 0

    run_with_db(scenario)


@pytest.mark.parametrize(
    ("store_id", "attributes", "active", "expected"),
    [
        ("UNKNOWN-STORE", {}, True, True),
        ("S1", {"effective_from": "2026-10-02"}, True, True),
        ("S1", {"effective_from": "2026-09-01", "effective_to": "2026-10-31"}, True, False),
        ("S1", {}, False, True),
    ],
)
def test_pos_store_reference_must_exist_and_be_effective_for_business_date(
    store_id, attributes, active, expected
):
    async def scenario(db):
        db.add(
            FoundationReference(
                id="store-ref",
                category="Store",
                code="S1",
                name="Store 1",
                active=active,
                attributes=attributes,
            )
        )
        await db.flush()
        record = transaction("store-id-check")
        record["store_id"] = store_id
        await ingest(db, "POS", "store-id-check", [record])
        result = await reconcile(db, DAY)
        assert bool(result["exceptions"].get("STORE_NOT_FOUND")) is expected

    run_with_db(scenario)


def test_unconfigured_store_catalog_does_not_mark_every_pos_transaction_invalid():
    async def scenario(db):
        await ingest(db, "POS", "no-store-catalog", [transaction("no-store-catalog")])
        result = await reconcile(db, DAY)
        assert result["exceptions"].get("STORE_NOT_FOUND", 0) == 0

    run_with_db(scenario)
