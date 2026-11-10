"""Validated request contracts for downstream export operations."""

from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, Field, field_validator, model_validator


class DestIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: str = Field(min_length=1, max_length=20)
    format: str = Field(default="json", min_length=1, max_length=10)
    target_application: Literal["generic", "ReIM", "SalesAudit", "RMS", "SIM", "UAR"] = "generic"
    uar_usage_type: Literal["Lottery", "Bank Deposit", "Money Order", "Credit Card"] | None = None
    url: AnyHttpUrl | None = Field(default=None, max_length=2048)
    secret: str | None = Field(default=None, max_length=4096)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("name cannot be blank")
        return normalized

    @model_validator(mode="after")
    def require_webhook_secret(self):
        if self.kind == "webhook" and (self.secret is None or len(self.secret.strip()) < 32):
            raise ValueError("A webhook needs a signing secret of at least 32 characters")
        if self.target_application == "UAR":
            if self.kind != "file" or self.format != "csv":
                raise ValueError("UAR destinations require CSV file delivery")
            if self.uar_usage_type is None:
                raise ValueError("UAR destinations require a UAR usage type")
        elif self.target_application == "SalesAudit":
            if self.kind != "file" or self.format != "xml":
                raise ValueError("Sales audit destinations require XML file delivery")
            if self.uar_usage_type is not None:
                raise ValueError("UAR usage type is only valid for a UAR destination")
        elif self.target_application == "SIM":
            if self.kind != "file" or self.format != "flat":
                raise ValueError("SIM destinations require flat-file delivery")
            if self.uar_usage_type is not None:
                raise ValueError("UAR usage type is only valid for a UAR destination")
        elif self.uar_usage_type is not None:
            raise ValueError("UAR usage type is only valid for a UAR destination")
        return self


class RunIn(BaseModel):
    destination_id: str = Field(min_length=1, max_length=36)
    dataset: str = Field(min_length=1, max_length=30)
    dry_run: bool = False
    scope: str = Field(default="all", min_length=1, max_length=20)


class FailedExportResolution(BaseModel):
    outcome: Literal["received", "not_received"]
    evidence: str = Field(min_length=1, max_length=2000)


class InterruptedExportRecovery(BaseModel):
    worker_stopped: bool
    evidence: str = Field(min_length=1, max_length=2000)


class AckIn(BaseModel):
    reference: str | None = Field(default=None, max_length=255)
