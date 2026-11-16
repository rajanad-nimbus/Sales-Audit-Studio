import pytest
from apps.ingest.service import parse_transaction
from apps.transactions.detail import extract
from apps.transactions.references import normalize_user_references


def test_user_references_keep_legacy_numbered_slots_and_allow_configured_field_codes():
    assert normalize_user_references(
        [
            {"field": 1, "value": "POS-123"},
            {"field": "LOYALTY_ID", "value": "L-456"},
        ]
    ) == {"reference_1": "POS-123", "LOYALTY_ID": "L-456"}


def test_pos_ingest_preserves_configured_fields_at_transaction_customer_item_and_tender_levels():
    record = {
        "source_record_id": "POS-1",
        "event_time": "2026-10-01T10:00:00+00:00",
        "record_type": "Sale",
        "amount": "10.00",
        "store_id": "S1",
        "user_references": [{"field": "LOYALTY_ID", "value": "L-456"}],
        "customer_attributes": {"LOYALTY_TIER": "Gold"},
        "customer_details": {
            "name": "Tom",
            "email": "tom@example.test",
            "address_line_1": "1246 Everett Avenue",
        },
        "lines": [
            {
                "item_code": "SKU-1",
                "quantity": "1",
                "unit_price": "10.00",
                "source_attributes": {"COLOR_CODE": "BLUE"},
            }
        ],
        "tenders": [
            {
                "tender_type": "Cash",
                "amount": "10.00",
                "source_attributes": {"TILL_SLIP": "TS-9"},
            }
        ],
    }

    parsed = parse_transaction("POS", record)
    details = extract(record, 1)

    assert parsed["user_references"] == {"LOYALTY_ID": "L-456"}
    assert parsed["customer_attributes"] == {"LOYALTY_TIER": "Gold"}
    assert parsed["customer_details"] == record["customer_details"]
    assert details["lines"][0]["source_attributes"]["COLOR_CODE"] == "BLUE"
    assert details["tenders"][0]["source_attributes"]["TILL_SLIP"] == "TS-9"


@pytest.mark.parametrize("field", ["", "lowercase", "has space", "1ST", "A" * 65])
def test_custom_user_reference_codes_must_be_bounded_uppercase_identifiers(field):
    with pytest.raises(ValueError, match="field"):
        normalize_user_references({field: "value"})
