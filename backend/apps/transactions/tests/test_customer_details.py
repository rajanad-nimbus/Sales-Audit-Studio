import json
from types import SimpleNamespace

import pytest
from apps.corrections.routes import view as adjustment_view
from apps.transactions.customer_details import (
    mask_customer_detail_payload,
    mask_customer_details_preview,
    normalize_customer_details,
    redact_customer_details,
)
from apps.transactions.detail_routes import decode_payload
from apps.transactions.views import row_view


def test_customer_detail_fields_match_sales_audit_customer_section():
    values = {
        "name": "Tom",
        "work_phone": "716-298-1822",
        "home_phone": "517-324-3585",
        "email": "tom@example.test",
        "birthdate": "1978-09-15",
        "address_line_1": "1246 Everett Avenue",
        "address_line_2": "Unit 2",
        "city": "Los Angeles",
        "state": "LA",
        "postal_code": "40204",
        "country": "AZ",
    }
    assert normalize_customer_details(values) == values
    assert normalize_customer_details({"name": "Tom", "email": ""}) == {"name": "Tom"}


@pytest.mark.parametrize(
    "values",
    [
        {"unknown": "value"},
        {"name": "  Tom"},
        {"name": "x" * 256},
        {"birthdate": "1978-02-30"},
        {"birthdate": "09/15/1978"},
        {"email": 123},
    ],
)
def test_customer_details_reject_unsupported_or_malformed_values(values):
    with pytest.raises(ValueError):
        normalize_customer_details(values)


def test_customer_details_redact_pan_values():
    assert redact_customer_details({"name": "4111111111111111"}) == {
        "name": "••••1111"
    }


def test_source_preview_masks_customer_details_for_unprivileged_readers():
    payload = {
        "details": {
            "customer_details": {"name": "Tom", "home_phone": "555-0101"},
            "customer_attributes": {"tier": "Gold"},
        }
    }
    assert mask_customer_detail_payload(payload) == {
        "details": {
            "customer_details": {"name": "••••", "home_phone": "••••"},
            "customer_attributes": {"tier": "Gold"},
        }
    }
    assert mask_customer_details_preview(
        '{"details":{"customer_details":{"name":"Tom","home_phone":"555-0101"}'
    ) == '{"details":{"customer_details":"[REDACTED]"'


def test_transaction_and_source_projections_gate_customer_details_to_finance_and_it():
    details = {"name": "Tom", "email": "tom@example.test"}
    transaction = SimpleNamespace(
        id="tx",
        business_date="2026-10-01",
        event_timestamp=None,
        store_id="S1",
        chain_id=None,
        banner_id=None,
        customer_id="CUSTOMER-1234",
        customer_identification_type="Loyalty",
        customer_details=details,
        customer_attributes={},
        user_references={},
        paid_out_details={},
        register_id=None,
        transaction_number=None,
        cashier_id=None,
        salesperson_id=None,
        transaction_type="Sale",
        tender_type="Cash",
        payment_reference=None,
        signed_amount=10,
        currency="USD",
        reconciliation_status="Matched",
        detail_status="No detail",
        original_reference=None,
        source_transaction_group_id=None,
    )
    assert row_view(transaction, None)["customer_details"] == {}
    assert row_view(transaction, None, reveal_customer_details=True)["customer_details"] == details

    raw = json.dumps({"customer_details": details}).encode()
    masked_source = json.loads(decode_payload(raw)["text"])
    finance_source = json.loads(decode_payload(raw, reveal_customer_details=True)["text"])
    assert masked_source["customer_details"] == {"name": "••••", "email": "••••"}
    assert finance_source["customer_details"] == details

    adjustment = SimpleNamespace(
        id="adj",
        transaction_id="tx",
        source_record_id=None,
        adjustment_type="Customer",
        proposed_values={"customer_details": details, "before_customer_details": {"name": "Old"}},
        rationale="Verified receipt",
        status="Proposed",
        proposed_by="analyst",
        reviewed_by=None,
        review_reason=None,
        created_at=None,
    )
    assert "customer_details" not in adjustment_view(adjustment)["proposed_values"]
    assert adjustment_view(adjustment, reveal_customer_details=True)["proposed_values"][
        "customer_details"
    ] == details
