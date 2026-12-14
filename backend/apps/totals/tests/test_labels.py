import pytest

from apps.totals.client_totals import CLIENT_TOTALS
from apps.totals.labels import label_fields, total_description, total_label, total_short_code
from apps.totals.standard import STANDARD_TOTALS


@pytest.mark.parametrize(
    ("code", "description", "label"),
    [
        ("CASH", "Calculated total for Cash tender", "Cash (calculated)"),
        ("CASHP", "POS Declared total for Cash tender", "Cash (declared)"),
        ("CASHO", "Over/Short for Cash tender [Tender Type]", "Cash over/short"),
        (
            "CASHTOTALO",
            "Over/Short  total for All Cash transactions [Tender Type]",
            "All cash over/short",
        ),
        ("EBAYO", "Over/short for eBay tender [Tender Type]", "eBay over/short"),
        ("SLSTXEBAYO", "Over/Short for Ebay Sales Tax [Tax]", "eBay Sales Tax over/short"),
        (
            "OVRSHT_B",
            "Balance-level Over/Short  [Over/Short]",
            "Over/short: accountable for",
        ),
        (
            "OVRSHT_B_2",
            "Balance-level Over/Short [Over/Short] (part 2)",
            "Over/short: accountable for, part 2",
        ),
        ("OVRSHT_S", "Store-level over/short", "POS sales net of returns"),
        ("SLSTAXACC", "Total Tax by Store [Tax]", "Store sales tax"),
        ("MYTOTAL", "Gift wrap remote sales", "Gift wrap remote sales"),
    ],
)
def test_labels_are_short_and_meaningful(code, description, label):
    assert total_label(code, description) == label


def test_description_drops_the_category_suffix_and_typos():
    assert (
        total_description("CASHO", "Over/Short for Cash tender [Tender Type]")
        == "Over/Short for Cash tender"
    )
    assert total_description("REMSLSCL", "Sales for eccommerce") == "Sales for e-commerce"
    assert total_description(
        "OVRSHT_POS_1", "Workbook OVRSHT_S: POS declared side [Over/Short] (part 1)"
    ).endswith("Part 1.")
    accounted = total_description(
        "OVRSHT_POS", "Workbook OVRSHT_S: POS declared side of over/short. Store-level Over/Short [Over/Short]"
    )
    assert accounted.startswith("What the store accounted for") and "not a difference" not in accounted
    assert "not a difference" in total_description("OVRSHT_B", "Balance-level Over/Short [Over/Short]")
    assert "not an over/short figure" in total_description("OVRSHT_S", "Store-level over/short")


def test_every_installed_total_gets_a_label_without_workbook_wording():
    for total in STANDARD_TOTALS + CLIENT_TOTALS:
        label = total_label(total["name"], total["description"])
        assert label and label != total["name"]
        assert "[" not in label and "Calculated total" not in label and "POS Declared" not in label


def test_row_fields_keep_the_code_and_leave_built_in_totals_alone():
    assert label_fields(
        "Configured: CASHO", "Over/Short for Cash tender [Tender Type]", "CASHO"
    ) == {
        "code": "CASHO",
        "short_code": "CASH_OVER_SHORT",
        "label": "Cash over/short",
        "display_description": "Over/Short for Cash tender",
    }
    assert label_fields("POS Net") == {
        "code": None,
        "short_code": None,
        "label": "POS Net",
        "display_description": None,
    }


@pytest.mark.parametrize(
    ("code", "description", "short_code"),
    [
        ("CASHO", "Over/Short for Cash tender [Tender Type]", "CASH_OVER_SHORT"),
        ("CASHP", "POS Declared total for Cash tender", "CASH_DECLARED"),
        ("CASH", "Calculated total for Cash tender", "CASH_CALCULATED"),
        (
            "OVRSHT_B_2",
            "Balance-level Over/Short [Over/Short] (part 2)",
            "OVER_SHORT_ACCOUNTABLE_FOR_2",
        ),
        ("REMSLSCL", "Sales for eccommerce", "ECOMMERCE_SALES_CLEARING"),
    ],
)
def test_short_codes_join_readable_words_with_underscores(code, description, short_code):
    assert total_short_code(code, description) == short_code


def test_short_codes_are_unique_across_installed_totals():
    totals = STANDARD_TOTALS + CLIENT_TOTALS
    codes = [total_short_code(total["name"], total["description"]) for total in totals]
    duplicates = {code for code in codes if codes.count(code) > 1}
    assert not duplicates
