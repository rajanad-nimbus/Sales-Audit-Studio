"""Request validation for normalized foundation reference identifiers."""

import asyncio

import pytest
from apps.controls.foundation.routes import ReferenceBody, require_calendar_store
from fastapi import HTTPException
from pydantic import ValidationError


@pytest.mark.parametrize("field", ["category", "code", "name"])
@pytest.mark.parametrize("value", ["", " ", "\t\n"])
def test_reference_request_rejects_blank_required_text(field, value):
    payload = {"category": "Store", "code": "S1", "name": "Store 1"}
    payload[field] = value

    with pytest.raises(ValidationError):
        ReferenceBody(**payload)


def test_reference_request_trims_required_text_before_persistence():
    body = ReferenceBody(category=" Store ", code=" S1 ", name=" Store 1 ")

    assert (body.category, body.code, body.name) == ("Store", "S1", "Store 1")


@pytest.mark.parametrize(
    "traits",
    [
        "North",
        ["North", "  "],
        ["North", 1],
        ["North"] * 101,
    ],
)
def test_store_reference_rejects_invalid_location_traits(traits):
    with pytest.raises(ValidationError, match="location_traits"):
        ReferenceBody(
            category="Store",
            code="S1",
            name="Store 1",
            attributes={"location_traits": traits},
        )


def test_store_reference_normalizes_location_traits():
    body = ReferenceBody(
        category="Store",
        code="S1",
        name="Store 1",
        attributes={"location_traits": [" North ", "Mall"]},
    )

    assert body.attributes["location_traits"] == ["Mall", "North"]


def test_store_reference_accepts_and_normalizes_erp_synced_iana_timezone():
    body = ReferenceBody(
        category="Store",
        code="S1",
        name="Store 1",
        attributes={"iana_timezone": " America/New_York "},
    )

    assert body.attributes["iana_timezone"] == "America/New_York"


@pytest.mark.parametrize("timezone", ["", "Not/A_Timezone", "UTC+5", 5])
def test_store_reference_rejects_invalid_erp_synced_iana_timezone(timezone):
    with pytest.raises(ValidationError, match="iana_timezone"):
        ReferenceBody(
            category="Store",
            code="S1",
            name="Store 1",
            attributes={"iana_timezone": timezone},
        )


@pytest.mark.parametrize(
    ("code", "attributes"),
    [
        ("2026-12-25", {"business_date": "2026-12-25", "is_open": False}),
        (
            "S1|2026-12-25",
            {"business_date": "2026-12-25", "store_id": " S1 ", "is_open": True},
        ),
    ],
)
def test_business_calendar_entries_have_canonical_company_or_store_identity(code, attributes):
    body = ReferenceBody(
        category="BusinessCalendar",
        code=code,
        name="Holiday schedule",
        attributes=attributes,
    )

    assert body.code == code
    assert body.attributes["store_id"] == (
        attributes["store_id"].strip() if attributes.get("store_id") else None
    )
    assert body.attributes["business_date"] == "2026-12-25"


@pytest.mark.parametrize(
    ("code", "attributes"),
    [
        ("Holiday", {"business_date": "2026-12-25", "is_open": False}),
        ("2026-02-30", {"business_date": "2026-02-30", "is_open": False}),
        ("S1|2026-12-25", {"business_date": "2026-12-25", "store_id": "S1"}),
        (
            "S1|2026-12-25",
            {"business_date": "2026-12-25", "store_id": "S2", "is_open": False},
        ),
    ],
)
def test_business_calendar_entries_reject_invalid_date_scope_or_open_state(code, attributes):
    with pytest.raises(ValidationError, match="BusinessCalendar"):
        ReferenceBody(
            category="BusinessCalendar",
            code=code,
            name="Holiday schedule",
            attributes=attributes,
        )


@pytest.mark.parametrize("store_id", [None, "store-id"])
def test_store_calendar_entry_requires_a_foundation_store(store_id):
    class FakeDb:
        async def scalar(self, _query):
            return store_id

    body = ReferenceBody(
        category="BusinessCalendar",
        code="S1|2026-12-25",
        name="Store closure",
        attributes={
            "business_date": "2026-12-25",
            "store_id": "S1",
            "is_open": False,
        },
    )

    async def run():
        if store_id is None:
            with pytest.raises(HTTPException) as error:
                await require_calendar_store(FakeDb(), body)
            assert error.value.status_code == 422
            assert "Foundation Store" in error.value.detail
        else:
            await require_calendar_store(FakeDb(), body)

    asyncio.run(run())


@pytest.mark.parametrize("level", ["Transaction", "Customer", "Item", "Tender"])
def test_reference_field_definition_requires_a_supported_transaction_level(level):
    body = ReferenceBody(
        category="ReferenceField",
        code="LOYALTY_ID",
        name="Loyalty number",
        attributes={"level": level},
    )

    assert body.attributes["level"] == level


@pytest.mark.parametrize(
    "attributes", [{}, {"level": "Register"}, {"level": "customer"}, {"level": []}]
)
def test_reference_field_definition_rejects_missing_or_unknown_level(attributes):
    with pytest.raises(ValidationError, match="level"):
        ReferenceBody(
            category="ReferenceField",
            code="LOYALTY_ID",
            name="Loyalty number",
            attributes=attributes,
        )


def test_reference_field_definition_requires_a_stable_uppercase_code():
    with pytest.raises(ValidationError, match="uppercase"):
        ReferenceBody(
            category="ReferenceField",
            code="loyalty-id",
            name="Loyalty number",
            attributes={"level": "Customer"},
        )
