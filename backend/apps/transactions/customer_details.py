"""Standard customer contact and address details carried by a transaction."""

import re
from datetime import date

from apps.security.sensitive_data import mask_pan_value, redact_sensitive_fields

CUSTOMER_DETAIL_LIMITS = {
    "name": 255,
    "work_phone": 50,
    "home_phone": 50,
    "email": 255,
    "birthdate": 10,
    "address_line_1": 255,
    "address_line_2": 255,
    "city": 100,
    "state": 100,
    "postal_code": 30,
    "country": 100,
}
CUSTOMER_DETAIL_KEYS = frozenset(CUSTOMER_DETAIL_LIMITS)


def normalize_customer_details(value: object) -> dict[str, str] | None:
    """Validate the supported ReSA customer fields and omit blank entries."""
    if value in (None, {}):
        return None
    if not isinstance(value, dict) or set(value) - CUSTOMER_DETAIL_LIMITS.keys():
        raise ValueError("customer_details contains unsupported fields")
    details: dict[str, str] = {}
    for field, max_length in CUSTOMER_DETAIL_LIMITS.items():
        raw = value.get(field)
        if raw is None or raw == "":
            continue
        if not isinstance(raw, str) or raw != raw.strip() or len(raw) > max_length:
            raise ValueError(f"{field} must be trimmed text of at most {max_length} characters")
        if field == "birthdate":
            try:
                if date.fromisoformat(raw).isoformat() != raw:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("birthdate must use YYYY-MM-DD") from exc
        details[field] = raw
    return details or None


def redact_customer_details(value: object, mask_character: str = "•") -> dict[str, str] | None:
    """Remove payment credentials/PANs from supported customer detail values."""
    details = normalize_customer_details(value)
    if not details:
        return None
    safe = redact_sensitive_fields(details, mask_character)
    return {key: mask_pan_value(item, mask_character) for key, item in safe.items()}


def mask_customer_detail_payload(value: object) -> object:
    """Hide the customer-details object in source previews unless a privileged projection is used."""
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            if re.sub(r"[^a-z0-9]", "", str(key).lower()) == "customerdetails" and isinstance(item, dict):
                masked[key] = {name: "••••" if raw not in (None, "") else raw for name, raw in item.items()}
            else:
                masked[key] = mask_customer_detail_payload(item)
        return masked
    if isinstance(value, list):
        return [mask_customer_detail_payload(item) for item in value]
    return value


def mask_customer_details_preview(text: str) -> str:
    """Fail closed when a truncated source preview contains a customer details object."""
    return re.sub(
        r'("customer_details"\s*:\s*)\{.*',
        r'\1"[REDACTED]"',
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
