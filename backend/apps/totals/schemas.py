"""Validated API request contracts for audit total definitions."""

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from apps.cash.bank_lookup import BANK_TOKENS, unknown_bank_tokens
from apps.totals.identifiers import derive_total_id
from apps.totals.sources import normalize_source_system

REALM_FIELDS = {
    "Transaction": {
        "business_date": "text",
        "transaction_type": "text",
        "transaction_subtype": "text",
        "source_lineage": "text",
        "currency": "text",
        "signed_amount": "number",
        "quantity": "number",
        "register_id": "text",
        "store_area": "number",
        "cashier_id": "text",
        "salesperson_id": "text",
        "channel_id": "text",
        "tender_type": "text",
        "detail_status": "text",
        "return_reason": "text",
        "transaction_number": "text",
    },
    "Line": {
        "item_code": "text",
        "voucher_kind": "text",
        "item_type": "text",
        "item_status": "text",
        "item_voucher_kind": "text",
        "quantity": "number",
        "unit_price": "number",
        "gross_amount": "number",
        "net_retail": "number",
        "tax_code": "text",
        "tax_amount": "number",
        "return_reason": "text",
    },
    "Tax": {
        "tax_code": "text",
        "tax_name": "text",
        "rate": "number",
        "taxable_amount": "number",
        "tax_amount": "number",
    },
    "Tender": {
        "tender_type": "text",
        "client_tender_code": "text",
        "amount": "number",
        "reference": "text",
        "authorization": "text",
    },
    "Discount": {
        "kind": "text",
        "code": "text",
        "description": "text",
        "amount": "number",
    },
}
TOTAL_REALMS = ("Transaction", "Line", "Tax", "Tender", "Discount")
TOTAL_DETAIL_REALMS = TOTAL_REALMS[1:]


class ActivationBody(BaseModel):
    """Activation must name the impact preview the approver reviewed."""

    impact_fingerprint: str = Field(min_length=64, max_length=64)


class TotalDefinitionGroupBody(BaseModel):
    """Related worksheets that must be reviewed and activated together."""

    definition_ids: list[str] = Field(min_length=2, max_length=20)

    @field_validator("definition_ids")
    @classmethod
    def unique_definition_ids(cls, value: list[str]) -> list[str]:
        if any(not identifier.strip() for identifier in value) or len(set(value)) != len(value):
            raise ValueError("Choose distinct total-definition drafts")
        return value


class TotalDefinitionGroupActivationBody(TotalDefinitionGroupBody):
    """Draft group and the impact report the editor reviewed."""

    impact_fingerprint: str = Field(min_length=64, max_length=64)


class ReturnBody(BaseModel):
    """Why a reviewer sent a submitted revision back to Worksheet."""

    rationale: str = Field(min_length=1, max_length=2000)

    @field_validator("rationale")
    @classmethod
    def strip_rationale(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A reason is required")
        return value.strip()


class TotalRestrictionBody(BaseModel):
    """A bounded condition on an allowlisted transaction realm."""

    realm: Literal["Transaction", "Line", "Tax", "Tender", "Discount"]
    field: str = Field(min_length=1, max_length=40)
    operator: Literal[
        "eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "not_in", "is_empty", "not_empty"
    ]
    value: str | None = Field(default=None, max_length=2000)  # a list restriction holds many values

    @model_validator(mode="after")
    def validate_restriction(self):
        available = REALM_FIELDS[self.realm]
        if self.field not in available:
            raise ValueError(f"Field {self.field} is not available in the {self.realm} realm")
        if self.operator in {"gt", "gte", "lt", "lte"} and available[self.field] != "number":
            raise ValueError("Ordered comparisons are supported only for numeric fields")
        if self.operator in {"in", "not_in"} and available[self.field] != "text":
            raise ValueError("List comparisons are supported only for text fields")
        if self.operator in {"is_empty", "not_empty"}:
            if self.value not in (None, ""):
                raise ValueError("Empty checks do not take a comparison value")
            return self
        if self.value is None or not self.value.strip():
            raise ValueError("This comparison requires a value")
        if available[self.field] == "number":
            try:
                number = Decimal(self.value)
            except InvalidOperation as exc:
                raise ValueError("Enter a valid numeric comparison value") from exc
            if not number.is_finite():
                raise ValueError("Enter a finite numeric comparison value")
        return self


class TotalParameterBody(BaseModel):
    """The field summed or counted from a selected total realm."""

    realm: Literal["Transaction", "Line", "Tax", "Tender", "Discount"]
    field: str = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_parameter(self):
        if self.field not in REALM_FIELDS[self.realm]:
            raise ValueError(f"Field {self.field} is not available in the {self.realm} realm")
        return self


class TotalRollupBody(BaseModel):
    """A selected field that subdivides calculated totals for analysis."""

    realm: Literal["Transaction", "Line", "Tax", "Tender", "Discount"]
    field: str = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_rollup(self):
        if self.field not in REALM_FIELDS[self.realm]:
            raise ValueError(f"Field {self.field} is not available in the {self.realm} realm")
        return self


class TotalRealmJoinBody(BaseModel):
    """One approved detail-to-transaction relationship in a raw total."""

    parent_realm: Literal["Transaction"] = "Transaction"
    child_realm: Literal["Line", "Tax", "Tender", "Discount"]


class TotalUsageBody(BaseModel):
    """Destination that receives a calculated total with optional UAR references."""

    destination_id: str = Field(min_length=1, max_length=36)
    uar_usage_type: Literal["Lottery", "Bank Deposit", "Money Order", "Credit Card"] | None = None
    uar_reference_1: str | None = Field(default=None, max_length=100)
    uar_reference_2: str | None = Field(default=None, max_length=100)
    uar_reference_3: str | None = Field(default=None, max_length=100)

    @field_validator("uar_reference_1", "uar_reference_2", "uar_reference_3")
    @classmethod
    def normalize_uar_reference(cls, value: str | None) -> str | None:
        value = value.strip() if value else None
        unknown = unknown_bank_tokens(value)
        if unknown:
            raise ValueError(
                f"Unknown reference token {unknown[0]}. Use {', '.join(BANK_TOKENS)} or plain text."
            )
        return value or None


class TotalDefinitionBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    total_id: str | None = Field(default=None, min_length=1, max_length=10)
    total_id_explicit: bool = Field(default=False, exclude=True, repr=False)
    aggregation: str = Field(default="Sum", max_length=16)
    measure: str = Field(default="Amount", max_length=16)
    source_system: str | None = Field(default=None, max_length=50)
    transaction_types: list[str] = Field(default_factory=list, max_length=100)
    tender_type: str | None = Field(default=None, max_length=50)
    level: str = Field(default="Store", max_length=24)
    active: bool = True
    revision: int | None = None
    description: str | None = Field(default=None, max_length=5000)
    start_date: str | None = Field(default=None, max_length=10)
    end_date: str | None = Field(default=None, max_length=10)
    category: str = Field(default="Miscellaneous", max_length=50)
    reporting_category: str | None = Field(default=None, max_length=50)
    over_short_group: str | None = Field(default=None, max_length=32)
    over_short_operator: str | None = Field(default=None, max_length=8)
    calculation_basis: str = Field(default="Raw", max_length=32)
    status: str = Field(default="Worksheet", max_length=24)
    corresponds_to_rtlog: bool = False
    store_override_allowed: bool = False
    hq_override_allowed: bool = False
    system_calculated: bool = True
    created_with_wizard: bool = True
    required_by_system: bool = False
    display_group: int = Field(default=0, ge=0, le=2**31 - 1)
    realms: list[Literal["Transaction", "Line", "Tax", "Tender", "Discount"]] = Field(
        default_factory=list, max_length=5
    )
    joins: list[TotalRealmJoinBody] = Field(default_factory=list, max_length=4)
    parameters: list[TotalParameterBody] = Field(default_factory=list, max_length=1)
    rollups: list[TotalRollupBody] = Field(default_factory=list, max_length=3)
    restrictions: list[TotalRestrictionBody] = Field(default_factory=list, max_length=100)
    combined_total_ids: list[str] = Field(default_factory=list, max_length=20)
    combined_total_operators: list[str] = Field(default_factory=list, max_length=20)
    combined_operator: str | None = Field(default=None, max_length=1)
    location_traits: list[str] = Field(default_factory=list, max_length=100)
    usages: list[TotalUsageBody] = Field(default_factory=list, max_length=100)
    report_usages: list[Literal["flash_totals", "flash_sales_ytd"]] = Field(
        default_factory=list, max_length=2
    )
    sql_statement: str | None = Field(default=None, max_length=10000)

    @model_validator(mode="before")
    @classmethod
    def record_total_id_presence(cls, values):
        if isinstance(values, dict):
            values = dict(values)
            values["total_id_explicit"] = values.get("total_id") is not None
        return values

    @field_validator("source_system")
    @classmethod
    def validate_source_system(cls, value: str | None) -> str | None:
        return normalize_source_system(value)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Total name cannot be blank")
        return normalized

    @field_validator("total_id")
    @classmethod
    def normalize_total_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if not normalized or not re.fullmatch(r"[A-Z0-9]{1,10}", normalized):
            raise ValueError("Total ID must contain 1 to 10 letters or numbers")
        return normalized

    @field_validator("location_traits")
    @classmethod
    def validate_location_traits(cls, values: list[str]) -> list[str]:
        if any(not value.strip() or value != value.strip() for value in values) or len(
            set(values)
        ) != len(values):
            raise ValueError(
                "Location traits must be distinct non-empty codes without surrounding whitespace"
            )
        return values

    @model_validator(mode="after")
    def enforce_metadata_size(self):
        self.reporting_category = (
            self.reporting_category or self.category
        ).strip() or self.category
        if self.total_id is None:
            self.total_id = derive_total_id(self.name)
        if self.calculation_basis == "Combined":
            if self.restrictions or self.parameters or self.realms or self.joins:
                raise ValueError("Combined totals use components and cannot define data realms")
        else:
            referenced_realms = {
                "Transaction",
                *(item.realm for item in self.parameters),
                *(item.realm for item in self.restrictions),
                *(item.realm for item in self.rollups),
            }
            if len(set(self.realms)) != len(self.realms):
                raise ValueError("Data realms must be unique")
            if self.realms and not referenced_realms.issubset(self.realms):
                missing = sorted(referenced_realms - set(self.realms))
                raise ValueError(
                    f"Select each realm used by a parameter, restriction, or roll-up: {', '.join(missing)}"
                )
            selected_realms = set(self.realms) or referenced_realms
            if "Transaction" not in selected_realms:
                raise ValueError("The Transaction realm is required as the base realm")
            self.realms = [realm for realm in TOTAL_REALMS if realm in selected_realms]
            expected_joins = [
                {"parent_realm": "Transaction", "child_realm": realm}
                for realm in TOTAL_DETAIL_REALMS
                if realm in selected_realms
            ]
            provided_joins = [item.model_dump() for item in self.joins]
            if provided_joins and provided_joins != expected_joins:
                raise ValueError("Detail realms must use their approved Transaction join paths")
            self.joins = [TotalRealmJoinBody.model_validate(item) for item in expected_joins]
        if self.parameters and self.measure != "Amount":
            raise ValueError("Select Amount measure when choosing a realm parameter")
        rollup_fields = [(item.realm, item.field) for item in self.rollups]
        if len(set(rollup_fields)) != len(rollup_fields):
            raise ValueError("Roll-up fields must be unique")
        usage_destinations = [item.destination_id for item in self.usages]
        if len(set(usage_destinations)) != len(usage_destinations):
            raise ValueError("Export destinations must be unique in total usages")
        if len(set(self.report_usages)) != len(self.report_usages):
            raise ValueError("Report usages must be unique")
        if self.calculation_basis != "Combined":
            measure_realm = self.parameters[0].realm if self.parameters else "Transaction"
            if any(item.realm not in {"Transaction", measure_realm} for item in self.rollups):
                raise ValueError("Roll-ups must use the measure realm or its transaction header")
        if self.aggregation == "Sum" and self.parameters:
            parameter = self.parameters[0]
            if REALM_FIELDS[parameter.realm][parameter.field] != "number":
                raise ValueError("Sum requires a numeric realm parameter")
        metadata = {
            "transaction_types": self.transaction_types,
            "realms": self.realms,
            "joins": [join.model_dump() for join in self.joins],
            "parameters": [parameter.model_dump() for parameter in self.parameters],
            "rollups": [rollup.model_dump() for rollup in self.rollups],
            "usages": [usage.model_dump() for usage in self.usages],
            "report_usages": self.report_usages,
            "restrictions": [restriction.model_dump() for restriction in self.restrictions],
            "combined_total_ids": self.combined_total_ids,
            "combined_total_operators": self.combined_total_operators,
            "location_traits": self.location_traits,
        }
        if (
            len(json.dumps(metadata, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            > 256 * 1024
        ):
            raise ValueError("Total-definition metadata exceeds the 256 KiB limit")
        return self
