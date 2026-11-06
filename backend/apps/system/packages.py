"""Versioned, preview-first promotion of operational system options."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from model_base import utcnow
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.controls.foundation.partners import duplicate_partner_ids
from apps.security.authentication import require_role
from apps.store_days.freshness import lock_configuration
from apps.system.models import SystemOption
from apps.system.options import (
    AUTO_AUDIT_AFTER_IMPORT_KEY,
    AUTO_STORE_DAY_CLOSE_KEY,
    BACKDATED_TRANSACTION_DAYS_KEY,
    BALANCING_LEVEL_KEY,
    CARD_NUMBER_MASK_KEY,
    CARD_SECURITY_LEVEL_KEY,
    CREATE_STORE_DAY_PRIOR_KEY,
    DEFAULT_CARD_NUMBER_MASK,
    DEFAULT_CHAIN_KEY,
    DUPLICATE_MISSING_CHECKS_KEY,
    EXPORT_UNIT_KEY,
    FUEL_DEPARTMENT_KEY,
    FUEL_ITEMS_INCLUDED_KEY,
    INVENTORY_RESERVATION_FROM_SIM_KEY,
    INVENTORY_RESERVATION_LAYAWAY_KEY,
    PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY,
    SASTDYCR_COMMIT_INTERVAL_KEY,
    STORE_DAY_ORDER_KEY,
    WORKSTATION_TRANSACTION_NUMBER_KEY,
    automatic_audit_after_import_enabled,
    automatic_store_day_close_enabled,
    create_store_day_prior,
    credit_card_number_mask,
    credit_card_security_level,
    duplicate_missing_transaction_checks_enabled,
    export_unit_of_work,
    fuel_merchandise_policy,
    inventory_reservation_policy,
    max_backdated_transaction_days,
    partner_id_unique_across_types_enabled,
    sastdycr_commit_interval,
    store_days_worked_in_order,
    valid_card_number_mask,
    workstation_transaction_number_enabled,
)
from apps.system.options import (
    balancing_level as configured_balancing_level,
)
from apps.system.options import (
    default_chain as configured_default_chain,
)
from apps.totals.calculation import DRAFT_STATUS, PENDING_APPROVAL_STATUS
from apps.totals.models import AuditTotalDefinition

router = APIRouter(prefix="/api/system-options/package", tags=["System options"])


async def balancing_level_errors(db: AsyncSession, level: str) -> list[dict[str, str]]:
    """Require Oracle's system-required Over/Short total for register/cashier balancing."""
    if level == "Store":
        return []

    today = datetime.now(UTC).date().isoformat()
    latest = (
        select(
            AuditTotalDefinition.name,
            func.max(AuditTotalDefinition.revision).label("revision"),
        )
        .where(
            AuditTotalDefinition.name == "OVRSHT_B",
            AuditTotalDefinition.status.not_in((DRAFT_STATUS, PENDING_APPROVAL_STATUS)),
            (AuditTotalDefinition.start_date.is_(None))
            | (AuditTotalDefinition.start_date <= today),
            (AuditTotalDefinition.end_date.is_(None))
            | (AuditTotalDefinition.end_date >= today),
        )
        .group_by(AuditTotalDefinition.name)
        .subquery()
    )
    definition = (
        await db.execute(
            select(AuditTotalDefinition)
            .join(
                latest,
                (AuditTotalDefinition.name == latest.c.name)
                & (AuditTotalDefinition.revision == latest.c.revision),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if (
        definition is not None
        and definition.active
        and definition.status == "Active"
        and definition.required_by_system
    ):
        return []
    return [
        {
            "message": (
                "An effective active OVRSHT_B total is required before using Register or Cashier "
                "system balancing."
            )
        }
    ]


class SystemOptionsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    export_unit_of_work: Literal["Transaction", "Store Day"] = "Store Day"
    store_days_worked_in_order: bool = False
    max_backdated_transaction_days: int | None = Field(default=None, ge=0, le=3650)
    duplicate_missing_transaction_checks: bool = True
    automatic_audit_after_import: bool = False
    automatic_store_day_close: bool = True
    card_security_level: Literal["Restricted Access", "Block"] = "Restricted Access"
    card_number_mask: str = Field(default=DEFAULT_CARD_NUMBER_MASK, min_length=1, max_length=1)
    fuel_items_included: bool = True
    fuel_department: str | None = Field(default=None, max_length=100)
    inventory_reservation_for_layaway: bool = True
    inventory_reservation_from_sim: bool = False
    transaction_number_appended_with_workstation_id: bool = False
    partner_id_unique_across_types: bool | None = None
    default_chain: str | None = Field(default=None, max_length=100)
    balancing_level: Literal["Store", "Register", "Cashier"] = "Store"
    create_store_day_prior: Literal[1, 2] = 1
    sastdycr_commit_interval: int = Field(default=1, ge=1, le=100_000)

    @field_validator("card_number_mask")
    @classmethod
    def validate_mask(cls, value: str) -> str:
        if not valid_card_number_mask(value):
            raise ValueError("Card number mask must be one printable, non-digit character")
        return value

    @field_validator("fuel_department")
    @classmethod
    def normalize_fuel_department(cls, value: str | None) -> str | None:
        normalized = value.strip().upper() if value else None
        return normalized or None

    @field_validator("default_chain")
    @classmethod
    def normalize_default_chain(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @model_validator(mode="after")
    def require_department_when_excluding_fuel(self):
        if not self.fuel_items_included and not self.fuel_department:
            raise ValueError("Configure a fuel department before excluding fuel merchandise")
        return self


class SystemOptionsPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["zetsa.system-options"]
    version: Literal[1]
    options: SystemOptionsConfig


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package: SystemOptionsPackage


class ApplyRequest(PreviewRequest):
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("reason")
    @classmethod
    def valid_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return normalized


def _config_values(config: SystemOptionsConfig) -> dict[str, str]:
    values = {
        EXPORT_UNIT_KEY: config.export_unit_of_work,
        STORE_DAY_ORDER_KEY: str(config.store_days_worked_in_order).lower(),
        BACKDATED_TRANSACTION_DAYS_KEY: (
            str(config.max_backdated_transaction_days)
            if config.max_backdated_transaction_days is not None
            else "unlimited"
        ),
        DUPLICATE_MISSING_CHECKS_KEY: str(config.duplicate_missing_transaction_checks).lower(),
        AUTO_AUDIT_AFTER_IMPORT_KEY: str(config.automatic_audit_after_import).lower(),
        AUTO_STORE_DAY_CLOSE_KEY: str(config.automatic_store_day_close).lower(),
        CARD_SECURITY_LEVEL_KEY: config.card_security_level,
        CARD_NUMBER_MASK_KEY: config.card_number_mask,
        FUEL_ITEMS_INCLUDED_KEY: str(config.fuel_items_included).lower(),
        FUEL_DEPARTMENT_KEY: config.fuel_department or "",
        INVENTORY_RESERVATION_LAYAWAY_KEY: str(config.inventory_reservation_for_layaway).lower(),
        INVENTORY_RESERVATION_FROM_SIM_KEY: str(config.inventory_reservation_from_sim).lower(),
        WORKSTATION_TRANSACTION_NUMBER_KEY: str(
            config.transaction_number_appended_with_workstation_id
        ).lower(),
        DEFAULT_CHAIN_KEY: config.default_chain or "",
        CREATE_STORE_DAY_PRIOR_KEY: str(config.create_store_day_prior),
        SASTDYCR_COMMIT_INTERVAL_KEY: str(config.sastdycr_commit_interval),
    }
    if "balancing_level" in config.model_fields_set:
        values[BALANCING_LEVEL_KEY] = config.balancing_level
    if config.partner_id_unique_across_types is not None:
        values[PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY] = str(
            config.partner_id_unique_across_types
        ).lower()
    return values


async def _current_config(db: AsyncSession, *, lock: bool = False) -> dict:
    if lock:
        await db.execute(select(SystemOption).with_for_update())
    fuel_included, fuel_department = await fuel_merchandise_policy(db)
    reserve_layaway, reservation_from_sim = await inventory_reservation_policy(db)
    workstation_transaction_number = await workstation_transaction_number_enabled(db)
    return SystemOptionsConfig(
        export_unit_of_work=await export_unit_of_work(db),
        store_days_worked_in_order=await store_days_worked_in_order(db),
        max_backdated_transaction_days=await max_backdated_transaction_days(db),
        duplicate_missing_transaction_checks=await duplicate_missing_transaction_checks_enabled(db),
        automatic_audit_after_import=await automatic_audit_after_import_enabled(db),
        automatic_store_day_close=await automatic_store_day_close_enabled(db),
        card_security_level=await credit_card_security_level(db),
        card_number_mask=await credit_card_number_mask(db),
        fuel_items_included=fuel_included,
        fuel_department=fuel_department,
        inventory_reservation_for_layaway=reserve_layaway,
        inventory_reservation_from_sim=reservation_from_sim,
        transaction_number_appended_with_workstation_id=workstation_transaction_number,
        partner_id_unique_across_types=await partner_id_unique_across_types_enabled(db),
        default_chain=await configured_default_chain(db),
        balancing_level=await configured_balancing_level(db),
        create_store_day_prior=await create_store_day_prior(db),
        sastdycr_commit_interval=await sastdycr_commit_interval(db),
    ).model_dump(mode="json")


def _preview(package: SystemOptionsPackage, current: dict) -> dict:
    proposed = {**current, **package.options.model_dump(mode="json", exclude_unset=True)}
    fields = (
        ("export_unit_of_work", "Export unit of work"),
        ("store_days_worked_in_order", "Store days worked in order"),
        ("max_backdated_transaction_days", "Maximum backdated age in days"),
        ("duplicate_missing_transaction_checks", "Duplicate and missing checks"),
        ("automatic_audit_after_import", "Audit after standalone import"),
        ("automatic_store_day_close", "Automatic store-day close"),
        ("card_security_level", "Payment card ingestion policy"),
        ("card_number_mask", "Card number mask character"),
        ("fuel_items_included", "Include fuel merchandise in line audit totals"),
        ("fuel_department", "Fuel merchandise department"),
        ("inventory_reservation_for_layaway", "Reserve layaway inventory"),
        ("inventory_reservation_from_sim", "Use SIM for customer order inventory reservation"),
        (
            "transaction_number_appended_with_workstation_id",
            "Transaction number includes workstation ID",
        ),
        ("partner_id_unique_across_types", "Partner ID unique across partner types"),
        ("default_chain", "Default chain for transactions"),
        ("balancing_level", "System balancing level"),
        ("create_store_day_prior", "Online Store Day creation lead (days)"),
        ("sastdycr_commit_interval", "Expected Store Day commit interval (stores)"),
    )
    changes = [
        {"key": key, "label": label, "current": current[key], "proposed": proposed[key]}
        for key, label in fields
        if current[key] != proposed[key]
    ]
    payload = {
        "package": package.model_dump(mode="json"),
        "current": current,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        "valid": True,
        "preview_token": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "changed": bool(changes),
        "current": current,
        "proposed": proposed,
        "changes": changes,
    }


@router.get("")
async def export_system_options_package(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it", "admin")),
):
    await lock_configuration(db)
    return {
        "format": "zetsa.system-options",
        "version": 1,
        "options": await _current_config(db),
    }


@router.post("/preview")
async def preview_system_options_package(
    body: PreviewRequest,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("it", "admin")),
):
    await lock_configuration(db)
    preview = _preview(body.package, await _current_config(db))
    if body.package.options.partner_id_unique_across_types is True:
        duplicates = await duplicate_partner_ids(db)
        if duplicates:
            preview["valid"] = False
            preview.setdefault("errors", []).append(
                {
                    "message": "Resolve duplicate Oracle Partner IDs before enabling this option.",
                    "duplicates": duplicates,
                }
            )
    level_errors = await balancing_level_errors(db, preview["proposed"]["balancing_level"])
    if level_errors:
        preview["valid"] = False
        preview.setdefault("errors", []).extend(level_errors)
    return preview


@router.post("/apply")
async def apply_system_options_package(
    body: ApplyRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it", "admin")),
):
    await lock_configuration(db, exclusive=True)
    current = await _current_config(db, lock=True)
    preview = _preview(body.package, current)
    if preview["preview_token"] != body.preview_token:
        raise HTTPException(
            status_code=409,
            detail="System options changed after preview. Preview the package again.",
        )
    if not preview["changed"]:
        return {"changed": False}

    if body.package.options.partner_id_unique_across_types is True:
        duplicates = await duplicate_partner_ids(db)
        if duplicates:
            raise HTTPException(
                status_code=409,
                detail="Resolve duplicate Oracle Partner IDs before enabling this option.",
            )

    level_errors = await balancing_level_errors(
        db, preview["proposed"]["balancing_level"]
    )
    if level_errors:
        raise HTTPException(status_code=409, detail=level_errors[0]["message"])

    actor = user.get("user") or "ontology.user"
    now = utcnow()
    before_values = _config_values(SystemOptionsConfig(**current))
    for key, value in _config_values(SystemOptionsConfig(**preview["proposed"])).items():
        if before_values[key] == value:
            continue
        option = await db.get(SystemOption, key)
        if option is None:
            option = SystemOption(key=key, value=value)
            db.add(option)
        option.value = value
        option.updated_by = actor
        option.updated_at = now

    after = {
        **preview["proposed"],
        "partner_id_unique_across_types": bool(
            preview["proposed"].get("partner_id_unique_across_types", False)
        ),
    }
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="SYSTEM_OPTIONS_PACKAGE_APPLIED",
            actor=actor,
            object_type="SystemOptionsPackage",
            object_id="system-options",
            action_description=f"System options package applied: {body.reason}",
            before_state=current,
            after_state=after,
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="System options changed during promotion. Preview the package again.",
        ) from exc
    return {"changed": True, "options": after}
