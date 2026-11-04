from datetime import date

import pytest
from apps.controls.foundation.product_effectivity import product_validity
from apps.controls.foundation.routes import (
    VALID_CATEGORIES,
    ReferenceBody,
    validate_import_categories,
)
from fastapi import HTTPException
from pydantic import ValidationError


def test_product_effective_range_includes_boundary_dates():
    attributes = {"effective_from": "2026-10-01", "effective_to": "2026-10-31"}
    assert product_validity(attributes, "2026-10-01") == (True, "recorded")
    assert product_validity(attributes, "2026-10-31") == (True, "recorded")
    assert product_validity(attributes, "2026-11-01") == (False, "recorded")


def test_open_ended_effective_range_and_legacy_reference_are_distinct():
    assert product_validity({"effective_from": "2026-10-01"}, "2026-12-01") == (
        True,
        "recorded",
    )
    assert product_validity({}, "2026-10-01") == (True, "not_recorded")


@pytest.mark.parametrize("category", ["Item", "Product"])
@pytest.mark.parametrize(
    "attributes",
    [
        {"effective_to": "2026-10-31"},
        {"effective_from": "2026-10-32"},
        {"effective_from": "2026-11-01", "effective_to": "2026-10-31"},
    ],
)
def test_product_reference_rejects_invalid_effective_dates(category, attributes):
    with pytest.raises(ValidationError):
        ReferenceBody(category=category, code="SKU-1", name="Product", attributes=attributes)


@pytest.mark.parametrize("category", ["Item", "Product"])
def test_product_reference_normalizes_valid_effective_dates(category):
    reference = ReferenceBody(
        category=category,
        code="SKU-1",
        name="Product",
        attributes={"effective_from": date(2026, 10, 1).isoformat()},
    )
    assert reference.attributes == {"effective_from": "2026-10-01"}


@pytest.mark.parametrize("category", ["Product", "Item", "Store"])
def test_erp_owned_product_and_store_categories_are_supported_in_sync_batches(category):
    assert category in VALID_CATEGORIES
    assert validate_import_categories([category]) == {category}


def test_unknown_foundation_category_is_rejected_from_sync_batches():
    with pytest.raises(HTTPException, match="supported Foundation categories"):
        validate_import_categories(["Unknown"])


@pytest.mark.parametrize("category", ["Register", "Cashier"])
def test_operator_reference_requires_an_effective_start_date(category):
    with pytest.raises(ValidationError, match="require an effective_from date"):
        ReferenceBody(category=category, code="ID-1", name="Reference")
    reference = ReferenceBody(
        category=category,
        code="ID-1",
        name="Reference",
        attributes={"effective_from": " 2026-10-01 ", "effective_to": "2026-12-31"},
    )
    assert reference.attributes == {
        "effective_from": "2026-10-01",
        "effective_to": "2026-12-31",
    }
