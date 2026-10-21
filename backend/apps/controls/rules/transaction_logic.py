"""Shared, allowlisted condition evaluation for transaction audit rules."""

from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, false, func, or_

from apps.transactions.models import CanonicalTransaction


def sql_condition(condition: dict):
    """Compile a validated condition to a parameterized SQL predicate."""
    column = getattr(CanonicalTransaction, condition["field"])
    operator = condition["operator"]
    value = condition.get("value")
    numeric = condition["field"] in {
        "signed_amount",
        "quantity",
        "line_no",
        "unit_price",
        "original_unit_price",
        "gross_amount",
        "discount_amount",
        "tax_amount",
        "amount",
        "rate",
        "taxable_amount",
    }
    if operator == "is_empty":
        expression = column.is_(None) if numeric else or_(column.is_(None), column == "")
    elif operator == "not_empty":
        expression = column.is_not(None) if numeric else and_(column.is_not(None), column != "")
    elif numeric:
        number = Decimal(value)
        expression = {
            "eq": column == number,
            "ne": or_(column.is_(None), column != number),
            "gt": column > number,
            "gte": column >= number,
            "lt": column < number,
            "lte": column <= number,
        }[operator]
    else:
        expression = {
            "eq": column == value,
            "ne": or_(column.is_(None), column != value),
            "contains": func.lower(column).contains(value.casefold(), autoescape=True),
        }[operator]
    return func.coalesce(expression, false())


def comma_list(value: str) -> set[str]:
    """A comma-separated list of exact values, such as the registers a total includes."""
    return {part.strip() for part in value.split(",") if part.strip()}


def condition_matches(
    condition: dict,
    transaction,
    *,
    store_local_intake_date: date | None = None,
    discount_total: Decimal | None = None,
) -> bool:
    """Evaluate one validated field predicate without executing retailer-provided code."""
    field = condition["field"]
    operator = condition["operator"]
    actual = discount_total if field == "discount_total" else getattr(transaction, field, None)
    if field == "client_tender_code" and actual is None:
        actual = getattr(transaction, "effective_client_tender_code", None)
    expected = condition.get("value")
    if operator == "gt_transaction_amount":
        try:
            return actual is not None and abs(Decimal(str(actual))) > abs(
                Decimal(str(transaction.signed_amount))
            )
        except (InvalidOperation, ValueError, AttributeError):
            return False
    if operator == "after_store_local_intake_date":
        if actual is None or store_local_intake_date is None:
            return False
        try:
            return date.fromisoformat(str(actual)) > store_local_intake_date
        except ValueError:
            return False
    if operator == "is_empty":
        return actual is None or not str(actual).strip()
    if operator == "not_empty":
        return actual is not None and bool(str(actual).strip())
    if actual is None:
        return operator in {"ne", "not_in"}
    if field in {
        "signed_amount",
        "quantity",
        "line_no",
        "unit_price",
        "original_unit_price",
        "gross_amount",
        "discount_amount",
        "net_retail",
        "tax_amount",
        "amount",
        "rate",
        "taxable_amount",
        "store_area",
    }:
        try:
            actual_value, expected_value = Decimal(str(actual)), Decimal(str(expected))
        except (InvalidOperation, ValueError):
            return False
        return {
            "eq": actual_value == expected_value,
            "ne": actual_value != expected_value,
            "gt": actual_value > expected_value,
            "gte": actual_value >= expected_value,
            "lt": actual_value < expected_value,
            "lte": actual_value <= expected_value,
        }.get(operator, False)
    actual_text = str(actual)
    expected_text = str(expected)
    return {
        "eq": actual_text == expected_text,
        "ne": actual_text != expected_text,
        "contains": expected_text.casefold() in actual_text.casefold(),
        "in": actual_text in comma_list(expected_text),
        "not_in": actual_text not in comma_list(expected_text),
    }.get(operator, False)
