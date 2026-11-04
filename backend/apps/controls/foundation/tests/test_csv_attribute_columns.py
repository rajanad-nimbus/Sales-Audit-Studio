"""Foundation CSV imports accept one plain column per attribute instead of JSON."""

from apps.controls.foundation.routes import parse_foundation_csv


def test_attr_columns_become_attributes_without_typing_json():
    rows, errors = parse_foundation_csv(
        "category,code,name,attr_gl_account,attr_region\r\nTaxCode,T1,Sales tax,4000,\r\n",
        {"TaxCode"},
    )

    assert errors == []
    assert rows[0]["attributes"] == {"gl_account": "4000", "source": "ERP"}


def test_attr_columns_override_legacy_json_for_the_same_attribute():
    rows, errors = parse_foundation_csv(
        'category,code,name,attributes_json,attr_gl_account\r\nTaxCode,T1,Tax,"{""gl_account"": ""1"", ""x"": ""y""}",4000\r\n',
        {"TaxCode"},
    )

    assert errors == []
    assert rows[0]["attributes"] == {"gl_account": "4000", "x": "y", "source": "ERP"}


def test_store_sync_csv_accepts_and_validates_the_erp_timezone_column():
    rows, errors = parse_foundation_csv(
        "category,code,name,active,attr_iana_timezone\r\n"
        "Store,S1,Store 1,true,America/Los_Angeles\r\n",
        {"Store"},
    )

    assert errors == []
    assert rows[0]["attributes"]["iana_timezone"] == "America/Los_Angeles"

    invalid, errors = parse_foundation_csv(
        "category,code,name,active,attr_iana_timezone\r\nStore,S1,Store 1,true,Not/A_Timezone\r\n",
        {"Store"},
    )
    assert invalid == []
    assert errors[0]["row"] == 2
    assert "valid IANA timezone" in errors[0]["message"]


def test_unknown_columns_are_still_rejected():
    rows, errors = parse_foundation_csv(
        "category,code,name,colour\r\nTaxCode,T1,Tax,red\r\n", {"TaxCode"}
    )

    assert rows == []
    assert "attr_<name>" in errors[0]["message"]


def test_reference_field_csv_import_requires_and_preserves_its_level():
    rows, errors = parse_foundation_csv(
        "category,code,name,attr_level\r\nReferenceField,LOYALTY_ID,Loyalty number,Customer\r\n",
        {"ReferenceField"},
    )

    assert errors == []
    assert rows[0]["attributes"] == {"level": "Customer", "source": "ERP"}

    invalid, errors = parse_foundation_csv(
        "category,code,name,attr_level\r\nReferenceField,LOYALTY_ID,Loyalty number,Register\r\n",
        {"ReferenceField"},
    )
    assert invalid == []
    assert errors[0]["row"] == 2
    assert "Transaction, Customer, Item, or Tender" in errors[0]["message"]
