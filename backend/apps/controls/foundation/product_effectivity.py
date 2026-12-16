"""Date range checks for Product references used by Sales Audit."""

from datetime import date

PRODUCT_REFERENCE_CATEGORIES = ("Product", "Item")


def preferred_product_references(rows):
    """Index Product references, preferring the generic Product category over legacy Item rows."""
    references = {}
    for row in rows:
        current = references.get(row.code)
        if current is None or row.category == "Product":
            references[row.code] = row
    return references


def reference_validity(attributes: dict | None, business_date: str) -> tuple[bool, str]:
    """Return (valid_on_day, evidence_state) for a reference's recorded date range.

    Legacy references without dates remain usable by current transaction rules, but
    they do not prove historical validity for a later-created Product.
    """
    attributes = attributes if isinstance(attributes, dict) else {}
    start = attributes.get("effective_from")
    end = attributes.get("effective_to")
    if not start and not end:
        return True, "not_recorded"
    try:
        day = date.fromisoformat(business_date)
        start_day = date.fromisoformat(start) if start else None
        end_day = date.fromisoformat(end) if end else None
    except (TypeError, ValueError):
        return False, "invalid"
    if start_day is None or (end_day is not None and end_day < start_day):
        return False, "invalid"
    return (start_day <= day and (end_day is None or day <= end_day)), "recorded"


def product_validity(attributes: dict | None, business_date: str) -> tuple[bool, str]:
    """Compatibility name for Product validity checks."""
    return reference_validity(attributes, business_date)


# Item hierarchy, as in the merchandising system: Style (above transaction level) ->
# SKU (the transaction-level item a sale is recorded against) -> Barcode (below it).
# A Product records it with item_level, tran_level and item_parent; a Product without
# levels is a flat catalog entry and counts as a SKU.
STYLE, SKU, BARCODE = "Style", "SKU", "Barcode"
ITEM_LEVELS = (1, 2, 3)


def item_levels(attributes: dict | None) -> tuple[int, int] | None:
    """(item_level, tran_level) when both are recorded as 1-3, otherwise None."""
    attributes = attributes if isinstance(attributes, dict) else {}
    try:
        level, tran = int(attributes.get("item_level")), int(attributes.get("tran_level"))
    except (TypeError, ValueError):
        return None
    return (level, tran) if level in ITEM_LEVELS and tran in ITEM_LEVELS else None


def item_role(attributes: dict | None) -> str:
    """Style, SKU or Barcode for a Product's place in the item hierarchy."""
    levels = item_levels(attributes)
    if levels is None or levels[0] == levels[1]:
        return SKU
    return STYLE if levels[0] < levels[1] else BARCODE


def not_sellable_reason(reference) -> str | None:
    """Why a Product cannot stand on a transaction line, or None for a SKU."""
    role = item_role(reference.attributes)
    if role == STYLE:
        return f"{reference.code} is a style. Choose one of its SKUs."
    if role == BARCODE:
        parent = str((reference.attributes or {}).get("item_parent") or "").strip()
        return f"{reference.code} is a barcode. Choose its SKU{f' {parent}' if parent else ''}."
    return None


def item_check(catalog: dict, code: str, business_date: str) -> str | None:
    """Why a sold code fails the item check, in reviewer words, or None when it passes."""
    if not code.strip():
        return "No item code was sent"
    sku, role = resolve_transaction_item(catalog, code, business_date)
    if sku is not None:
        return None
    if role == STYLE:
        return "Sold as a style; sales must be recorded against one of its SKUs"
    if role == BARCODE:
        return "Barcode with no active SKU above it in the item hierarchy"
    if code in catalog:
        return "Item is inactive or not valid on this business date"
    return "Item is not in the item catalog"


def resolve_transaction_item(
    catalog: dict, code: str, business_date: str
) -> tuple[str | None, str]:
    """Map a sold code to its transaction-level SKU.

    Returns (sku_code, role): the code itself for a SKU, the parent SKU for a Barcode,
    and None for a Style or for a code with no active, in-date SKU behind it.
    """

    def usable(reference):
        return (
            reference is not None
            and reference.active
            and product_validity(reference.attributes, business_date)[0]
        )

    reference = catalog.get(code)
    if not usable(reference):
        return None, ""
    role = item_role(reference.attributes)
    if role != BARCODE:
        return (code if role == SKU else None), role
    seen = {code}
    for _ in ITEM_LEVELS:
        parent = str((reference.attributes or {}).get("item_parent") or "").strip()
        if not parent or parent in seen:
            break
        seen.add(parent)
        reference = catalog.get(parent)
        if not usable(reference):
            break
        parent_role = item_role(reference.attributes)
        if parent_role == SKU:
            return parent, BARCODE
        if parent_role == STYLE:
            break
    return None, BARCODE
