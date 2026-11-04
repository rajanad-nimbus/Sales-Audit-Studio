"""Versioned, preview-first exchange of source admission and scheduler settings."""

import hashlib
import json
import uuid
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from model_base import utcnow
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.ingest import source_settings
from apps.ingest.models import SourceSetting
from apps.security.authentication import require_role
from apps.store_days.freshness import invalidate_configuration

router = APIRouter(prefix="/api/ingest/sources/package", tags=["Source settings"])

SourceName = Literal[
    "POS", "OMS", "POSControl", "OMSControl", "Processor", "Bank", "ERP", "Shopify"
]
CONFIG_FIELDS = (
    "enabled",
    "in_daily_batch",
    "manual_sync",
    "require_day_close",
    "expected_delivery_count",
    "sync_frequency",
    "sync_time",
    "sync_weekday",
    "sync_timezone",
    "store_day_cutoff_time",
    "store_day_cutoff_timezone",
)


class SourceSettingEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_system: SourceName
    enabled: bool
    in_daily_batch: bool
    manual_sync: bool
    require_day_close: bool = False
    expected_delivery_count: int | None = Field(default=None, ge=1, le=10000)
    sync_frequency: Literal["daily", "weekly"] | None = None
    sync_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    sync_weekday: int | None = Field(default=None, ge=0, le=6)
    sync_timezone: str | None = Field(default=None, min_length=1, max_length=64)
    store_day_cutoff_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    store_day_cutoff_timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("sync_timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError("sync_timezone must be an IANA time zone") from error
        return value

    @model_validator(mode="after")
    def validate_source_constraints(self):
        if self.source_system in {"OMS", "OMSControl"} and self.in_daily_batch:
            raise ValueError(
                "OMS sources cannot join the daily batch until a connector is configured"
            )
        if self.source_system != "POS" and self.require_day_close:
            raise ValueError("The Day Close requirement applies only to POS")
        if self.source_system != "POS" and self.expected_delivery_count is not None:
            raise ValueError("Expected delivery count applies only to POS")
        if self.expected_delivery_count is not None and not self.require_day_close:
            raise ValueError("Expected delivery count requires POS Day Close")
        schedule = (self.sync_frequency, self.sync_time, self.sync_weekday, self.sync_timezone)
        cutoff = (self.store_day_cutoff_time, self.store_day_cutoff_timezone)
        if self.source_system != "Shopify" and any(value is not None for value in schedule):
            raise ValueError("Only Shopify supports a source pull schedule")
        if self.source_system not in {"Shopify", "OMS"} and any(
            value is not None for value in cutoff
        ):
            raise ValueError("Only online Shopify and OMS sources support a Store Day cutoff")
        if (cutoff[0] is None) != (cutoff[1] is None):
            raise ValueError("A Store Day cutoff needs both a time and timezone")
        if cutoff[1] is not None:
            try:
                ZoneInfo(cutoff[1])
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError("Store Day cutoff timezone must be an IANA time zone") from error
        if self.sync_frequency is None:
            if any(value is not None for value in schedule[1:]):
                raise ValueError(
                    "Schedule time, weekday, and timezone require a schedule frequency"
                )
        elif not self.sync_time or not self.sync_timezone:
            raise ValueError("A Shopify schedule needs a time and timezone")
        elif self.sync_frequency == "weekly" and self.sync_weekday is None:
            raise ValueError("A weekly Shopify schedule needs a weekday")
        elif self.sync_frequency == "daily" and self.sync_weekday is not None:
            raise ValueError("A daily Shopify schedule must not include a weekday")
        return self


class SourceSettingsPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["zetsa.source-settings"]
    version: Literal[1]
    sources: list[SourceSettingEntry] = Field(min_length=1, max_length=len(source_settings.SOURCES))

    @field_validator("sources")
    @classmethod
    def unique_sources(cls, values: list[SourceSettingEntry]):
        names = [row.source_system for row in values]
        if len(names) != len(set(names)):
            raise ValueError("Each source system may appear only once")
        return values


class PackageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package: SourceSettingsPackage


class PackageApplyRequest(PackageRequest):
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return normalized


def _entry_config(source: str, values: dict) -> dict:
    return {"source_system": source, **{key: values.get(key) for key in CONFIG_FIELDS}}


def _current_config(source: str, row: SourceSetting | None) -> dict:
    return _entry_config(source, source_settings.effective(source, row))


def _package_config(
    package: SourceSettingsPackage, current: dict[str, dict] | None = None
) -> list[dict]:
    configs = []
    for entry in package.sources:
        config = entry.model_dump()
        if "expected_delivery_count" not in entry.model_fields_set and current is not None:
            config["expected_delivery_count"] = current[entry.source_system][
                "expected_delivery_count"
            ]
        configs.append(config)
    return configs


def _preview(
    package: SourceSettingsPackage,
    current: dict[str, dict],
    present_sources: set[str],
) -> dict:
    proposed = _package_config(package, current)
    rows = []
    counts = {"create": 0, "update": 0, "unchanged": 0}
    for index, entry in enumerate(proposed, start=1):
        existing = current[entry["source_system"]]
        action = "Unchanged" if entry == existing else "Update"
        if action == "Update" and entry["source_system"] not in present_sources:
            action = "Create"
        counts[action.lower()] += 1
        rows.append({"row": index, **entry, "current": existing, "action": action})

    token_data = {
        "package": sorted(proposed, key=lambda item: item["source_system"]),
        "current": {
            key: current[key] for key in sorted({item["source_system"] for item in proposed})
        },
    }
    token = hashlib.sha256(
        json.dumps(token_data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "valid": True,
        "preview_token": token,
        "counts": counts,
        "rows": rows,
        "errors": [],
    }


async def _read_current(db: AsyncSession, sources: list[str] | None = None):
    names = sorted(sources or source_settings.SOURCES)
    found = (
        (await db.execute(select(SourceSetting).where(SourceSetting.source_system.in_(names))))
        .scalars()
        .all()
    )
    rows = {row.source_system: row for row in found}
    return {source: _current_config(source, row) for source, row in rows.items()}, rows


async def _locked_current(db: AsyncSession, sources: list[str]):
    rows = {}
    for source in sorted(sources):
        rows[source] = await source_settings.lock_source_settings(db, source)
    configs = {source: _current_config(source, row) for source, row in rows.items()}
    return configs, rows


@router.get("")
async def export_source_settings_package(
    db: AsyncSession = Depends(get_db), _: dict = Depends(require_role("it", "finance"))
):
    configs, _ = await _read_current(db)
    configs = {
        source: _current_config(source, None) for source in source_settings.SOURCES
    } | configs
    return {
        "format": "zetsa.source-settings",
        "version": 1,
        "sources": [configs[name] for name in source_settings.SOURCES],
    }


@router.post("/preview")
async def preview_source_settings_package(
    body: PackageRequest,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it")),
):
    names = [entry.source_system for entry in body.package.sources]
    configs, rows = await _read_current(db, names)
    configs = {source: _current_config(source, None) for source in names} | configs
    return _preview(body.package, configs, set(rows))


@router.post("/apply")
async def apply_source_settings_package(
    body: PackageApplyRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
):
    names = [entry.source_system for entry in body.package.sources]
    configs, rows = await _locked_current(db, names)
    proposed = _package_config(body.package, configs)
    plan = _preview(
        body.package, configs, {source for source, row in rows.items() if row is not None}
    )
    if plan["preview_token"] != body.preview_token:
        raise HTTPException(
            status_code=409,
            detail="Source settings changed after preview. Preview the package again.",
        )

    actor = user.get("user") or "ontology.user"
    counts = {"created": 0, "updated": 0, "unchanged": 0}
    now = utcnow()
    invalidate_pos_configuration = False
    for config in proposed:
        source = config["source_system"]
        existing_values = configs[source]
        existing_row = rows[source]
        if existing_values == config:
            counts["unchanged"] += 1
            continue
        action = "updated" if existing_row is not None else "created"
        counts[action] += 1
        before = existing_values
        if existing_row is None:
            existing_row = SourceSetting(source_system=source)
            db.add(existing_row)
        for key in CONFIG_FIELDS:
            setattr(existing_row, key, config[key])
        existing_row.updated_by = actor
        existing_row.updated_at = now
        schedule_fields = ("sync_frequency", "sync_time", "sync_weekday", "sync_timezone")
        if source == "Shopify" and any(config[key] != before[key] for key in schedule_fields):
            existing_row.last_scheduled_run_at = now
            existing_row.last_scheduled_status = None
            existing_row.last_scheduled_message = None
        if source == "POS" and (
            config["require_day_close"] != before["require_day_close"]
            or config["expected_delivery_count"] != before["expected_delivery_count"]
        ):
            invalidate_pos_configuration = True
        db.add(
            AuditEvent(
                id=str(uuid.uuid4()),
                event_type="SOURCE_SETTING_PACKAGE_APPLIED",
                actor=actor,
                object_type="SourceSetting",
                object_id=source,
                action_description=f"Source settings package applied: {body.reason}",
                before_state=before,
                after_state=config,
            )
        )

    if invalidate_pos_configuration:
        await invalidate_configuration(
            db,
            actor=actor,
            reason="POS Day Close requirement changed via source settings package",
        )
    await db.commit()
    return counts
