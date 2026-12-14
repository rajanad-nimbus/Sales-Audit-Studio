"""Readable names for audit totals.

A total's code (CASHO, OVRSHT_B ...) stays its identity: RTLOG TOTAL records, combined formulas, rules and exports
match on it. Screens lead with a short, meaningful label instead and show the cleaned full description beside it.
Labels are derived from the description, so totals added later get one too; the overrides cover codes whose
description is unclear, misleading or not phrased like the rest.
"""

import re

_CATEGORY_SUFFIX = re.compile(r"\s*\[[^\]]*\]\s*$")
_PART_SUFFIX = re.compile(r"\s*\(part (\d+)\)\s*$", re.IGNORECASE)
_SPACES = re.compile(r"\s+")

_TYPOS = (
    (re.compile(r"\beccommerce\b", re.IGNORECASE), "e-commerce"),
    (re.compile(r"\bHurrican\b"), "Hurricane"),
    (re.compile(r"^Workbook OVRSHT_S:\s*"), ""),
        (
        re.compile(r"POS Declared total for POS Declared total for", re.IGNORECASE),
        "POS Declared total for",
    ),
    (re.compile(r"\bEbay\b"), "eBay"),
    (re.compile(r"\bGiftCard\b"), "Gift card"),
    (re.compile(r"\bStoreCredit\b"), "Store credit"),
)

_CALCULATED = re.compile(r"^Calculated total (?:of|for) (.+)$", re.IGNORECASE)
_DECLARED = re.compile(r"^POS declared total (?:of|for) (.+)$", re.IGNORECASE)
_OVER_SHORT = re.compile(r"^Over/short (?:total )?for (.+)$", re.IGNORECASE)

# Subjects whose description reads badly once the "total for" wording is removed.
_SUBJECTS = {
    "CASHTOTAL": "All cash",
    "CHECK": "Checks",
    "MCVISADBT": "Mastercard and Visa debit",
    "GIFTCRDU": "Gift card/MCR",
    "STRTRAVEL": "Store travel",
    "SALESCL": "Store sales clearing",
    "REMSLESCL": "E-commerce sales clearing",
    "POSTAGEXP": "Outlet postage expense (not in use)",
    "AMEX": "American Express",
}

_LABELS = {
    "OVRSHT_S": "POS sales net of returns",
    "OVRSHT_B": "Over/short: accountable for",
    "OVRSHT_POS": "Over/short: accounted for",
    "SLSTAXACC": "Store sales tax",
    "SLSTXAMZN": "Amazon sales tax",
    "SLSTXEBAY": "eBay sales tax",
    "GCSLTTL": "Gift card and MCR sales and issues",
    "REMSLSCL": "E-commerce sales clearing",
    "REMSALESCL": "E-commerce register sales",
    "POSTAGEXP": "Outlet postage expense (not in use)",
    "SALESCLAS": "Store sales, all stores (merchandise only)",
    "SLSCLBSI": "BSI store sales (merchandise only)",
    "SLSCLOUT": "Outlet store sales (merchandise only)",
    "REMSLSBSI": "BSI remote sales (merchandise only)",
    "REMSLSOUT": "Outlet remote sales (merchandise only)",
    "REMNMOUT": "Outlet remote non-merchandise sales",
    "REMNMSBSI": "BSI remote non-merchandise sales",
    "GFTCRDSL": "Gift card and MCR sales",
    "VIRTGCSL": "Virtual gift card sales",
    "MCRCASHED": "MCR cashed",
    "STRTRAVEL": "Store travel expenses",
    "SHIPAMZN": "Amazon shipping fees",
    "SHIPEBAY": "eBay shipping fees",
    "SHIPWLMT": "Walmart shipping fees",
    "RETURNS": "Returns other than POS returns",
    "WEBCAT2RET": "Web and catalog returns taken in store",
    "RTNRETURN": "Returns with the RTN allowance code",
    "RPMPROMO": "Promotions",
    "CANCEL": "Cancelled transactions",
    "ORPHAN": "Orphaned transactions",
}

_DESCRIPTIONS = {
    "OVRSHT_B": "What the store is accountable for: every Accountable For total added together. It is one "
    "side of over/short, not a difference; add Over/short: accounted for to get the store's over/short.",
    "OVRSHT_POS": "What the store accounted for: every POS-declared (Accounted For) total, subtracted. It is "
    "one side of over/short; add Over/short: accountable for to get the store's over/short.",
    "OVRSHT_S": "Net of POS sales and returns. Kept because the system requires a total with this code; it is not "
    "an over/short figure.",
}


def _clean(text: str) -> str:
    text = _SPACES.sub(" ", text or "").strip()
    for pattern, replacement in _TYPOS:
        text = pattern.sub(replacement, text)
    return text


def _sentence(text: str) -> str:
    """Capitalize the first letter, leaving brand names such as eBay alone."""
    if not text or (len(text) > 1 and text[1].isupper()):
        return text
    return text[:1].upper() + text[1:]


def _subject(text: str) -> str:
    text = re.sub(r"\s+tender$", "", text.strip(), flags=re.IGNORECASE)
    return _sentence(text)


def _base_code(name: str) -> tuple[str, str | None]:
    """OVRSHT_B_2 -> ("OVRSHT_B", "2"); other codes are returned unchanged."""
    match = re.fullmatch(r"(OVRSHT_B|OVRSHT_POS|REMSLSCL)_(\d+)", name)
    return (match.group(1), match.group(2)) if match else (name, None)


def total_description(name: str, description: str | None) -> str:
    """The full description, without the workbook's [category] suffix and obvious typos."""
    base, part = _base_code(name)
    if base in _DESCRIPTIONS:
        text = _DESCRIPTIONS[base]
        return f"{text} Part {part}." if part else text
    text = _clean(description or "")
    text = _CATEGORY_SUFFIX.sub("", _PART_SUFFIX.sub("", text))
    text = _sentence(text.rstrip(" ."))
    if part:
        text = f"{text} (part {part})"
    return text or name


def total_label(name: str, description: str | None) -> str:
    """A short, meaningful name for a total, such as "Cash over/short" for CASHO."""
    base, part = _base_code(name)
    label = _LABELS.get(base)
    if label is None:
        label = _derived_label(base, description)
    return f"{label}, part {part}" if part else label


def _derived_label(name: str, description: str | None) -> str:
    text = _clean(description or "")
    text = _PART_SUFFIX.sub("", _CATEGORY_SUFFIX.sub("", text)).rstrip(" .")
    for pattern, suffix, strip in (
        (_CALCULATED, " (calculated)", ""),
        (_DECLARED, " (declared)", "P"),
        (_OVER_SHORT, " over/short", "O"),
    ):
        match = pattern.match(text)
        if match:
            root = name[: -len(strip)] if strip and name.endswith(strip) else name
            subject = _SUBJECTS.get(root) or _subject(match.group(1))
            return f"{subject}{suffix}"
    return _sentence(text) or name


def total_short_code(name: str, description: str | None) -> str:
    """The label as a readable short form, each word joined by _: "Cash over/short" -> CASH_OVER_SHORT."""
    words = re.findall(
        r"[A-Za-z0-9]+", total_label(name, description).replace("-commerce", "commerce")
    )
    return "_".join(word.upper() for word in words if word.lower() != "part") or name


CONFIGURED_PREFIX = "Configured: "


def label_fields(total_name: str, description: str | None = None, code: str | None = None) -> dict:
    """The code, label and cleaned description an API row carries for a total.

    total_name is the stored name ("Configured: CASHO", or a built-in such as "POS Net"); code is the definition's
    name when the row is joined to one. Built-in totals have no definition and keep their name as the label.
    """
    code = code or total_name.removeprefix(CONFIGURED_PREFIX)
    if description is None and not total_name.startswith(CONFIGURED_PREFIX) and code == total_name:
        return {"code": None, "short_code": None, "label": total_name, "display_description": None}
    return {
        "code": code,
        "short_code": total_short_code(code, description),
        "label": total_label(code, description),
        "display_description": total_description(code, description) if description else None,
    }
