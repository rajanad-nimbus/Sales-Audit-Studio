"""Defaults and readers for persisted retailer-wide system options."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.system.models import SystemOption

EXPORT_UNIT_KEY = "export_unit_of_work"
EXPORT_UNITS = ("Transaction", "Store Day")
STORE_DAY_ORDER_KEY = "store_days_worked_in_order"
BACKDATED_TRANSACTION_DAYS_KEY = "max_backdated_transaction_days"
DUPLICATE_MISSING_CHECKS_KEY = "duplicate_missing_transaction_checks"
AUTO_AUDIT_AFTER_IMPORT_KEY = "automatic_audit_after_import"
AUTO_STORE_DAY_CLOSE_KEY = "automatic_store_day_close"
CARD_SECURITY_LEVEL_KEY = "credit_card_security_level"
CARD_SECURITY_LEVELS = ("Restricted Access", "Block")
CARD_NUMBER_MASK_KEY = "credit_card_number_mask"
DEFAULT_CARD_NUMBER_MASK = "•"
FUEL_ITEMS_INCLUDED_KEY = "fuel_items_included_in_audit"
FUEL_DEPARTMENT_KEY = "fuel_department"
INVENTORY_RESERVATION_LAYAWAY_KEY = "inventory_reservation_for_layaway"
INVENTORY_RESERVATION_FROM_SIM_KEY = "inventory_reservation_from_sim"
WORKSTATION_TRANSACTION_NUMBER_KEY = "wkstation_tran_append_ind"
PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY = "partner_id_unique_across_types"
DEFAULT_CHAIN_KEY = "default_chain"
BALANCING_LEVEL_KEY = "balancing_level"
BALANCING_LEVELS = ("Store", "Register", "Cashier")
CREATE_STORE_DAY_PRIOR_KEY = "create_store_day_prior"
CREATE_STORE_DAY_PRIOR_VALUES = (1, 2)
SASTDYCR_COMMIT_INTERVAL_KEY = "sastdycr_commit_interval"
DEFAULT_SASTDYCR_COMMIT_INTERVAL = 1
MAX_SASTDYCR_COMMIT_INTERVAL = 100_000
AUDIT_PIPELINE_KEY = "audit_pipeline"
AUDIT_PIPELINES = ("current", "jobs")
# Cutover proof: docs/wayfinder/audit-scale/cutover-proof.md. Set "current" to roll back.
DEFAULT_AUDIT_PIPELINE = "jobs"


def valid_card_number_mask(value: str) -> bool:
    """Accept one visible, non-whitespace character that cannot be mistaken for a digit."""
    return len(value) == 1 and value.isprintable() and not value.isspace() and not value.isdigit()


async def export_unit_of_work(db: AsyncSession) -> str:
    value = await db.scalar(select(SystemOption.value).where(SystemOption.key == EXPORT_UNIT_KEY))
    return value if value in EXPORT_UNITS else "Store Day"


async def store_days_worked_in_order(db: AsyncSession) -> bool:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == STORE_DAY_ORDER_KEY)
    )
    return value == "true"


async def max_backdated_transaction_days(db: AsyncSession) -> int | None:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == BACKDATED_TRANSACTION_DAYS_KEY)
    )
    if value is None or value == "unlimited":
        return None
    try:
        days = int(value)
    except ValueError:
        return None
    return days if 0 <= days <= 3650 else None


async def duplicate_missing_transaction_checks_enabled(db: AsyncSession) -> bool:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == DUPLICATE_MISSING_CHECKS_KEY)
    )
    return value != "false"


async def automatic_audit_after_import_enabled(db: AsyncSession) -> bool:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == AUTO_AUDIT_AFTER_IMPORT_KEY)
    )
    return value == "true"


async def automatic_store_day_close_enabled(db: AsyncSession) -> bool:
    """Whether the store-day agent signs off and closes clean store days. On unless turned off."""
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == AUTO_STORE_DAY_CLOSE_KEY)
    )
    return value != "false"


async def credit_card_security_level(db: AsyncSession) -> str:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == CARD_SECURITY_LEVEL_KEY)
    )
    return value if value in CARD_SECURITY_LEVELS else "Restricted Access"


async def credit_card_number_mask(db: AsyncSession) -> str:
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == CARD_NUMBER_MASK_KEY)
    )
    return value if value and valid_card_number_mask(value) else DEFAULT_CARD_NUMBER_MASK


async def fuel_merchandise_policy(db: AsyncSession) -> tuple[bool, str | None]:
    """Whether line-level audit totals include the configured RTLOG fuel department.

    Inclusion defaults to true to preserve existing calculations until a retailer configures
    the department and explicitly opts out of auditing its merchandise.
    """
    values = dict(
        (
            await db.execute(
                select(SystemOption.key, SystemOption.value).where(
                    SystemOption.key.in_((FUEL_ITEMS_INCLUDED_KEY, FUEL_DEPARTMENT_KEY))
                )
            )
        ).all()
    )
    included = values.get(FUEL_ITEMS_INCLUDED_KEY) != "false"
    department = values.get(FUEL_DEPARTMENT_KEY)
    department = department.strip().upper() if department and department.strip() else None
    return included, department


async def inventory_reservation_policy(db: AsyncSession) -> tuple[bool, bool]:
    """Oracle defaults: reserve layaway, and Let the sales audit system generate in-store order files."""
    values = dict(
        (
            await db.execute(
                select(SystemOption.key, SystemOption.value).where(
                    SystemOption.key.in_(
                        (INVENTORY_RESERVATION_LAYAWAY_KEY, INVENTORY_RESERVATION_FROM_SIM_KEY)
                    )
                )
            )
        ).all()
    )
    layaway = values.get(INVENTORY_RESERVATION_LAYAWAY_KEY) != "false"
    from_sim = values.get(INVENTORY_RESERVATION_FROM_SIM_KEY) == "true"
    return layaway, from_sim


async def workstation_transaction_number_enabled(db: AsyncSession) -> bool:
    """Whether RTLOG transaction numbers carry a 3 digit workstation prefix (Oracle)."""
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == WORKSTATION_TRANSACTION_NUMBER_KEY)
    )
    return value == "true"


async def partner_id_unique_across_types_enabled(db: AsyncSession) -> bool:
    """Whether configured Oracle partner IDs must be unique across partner types."""
    value = await db.scalar(
        select(SystemOption.value).where(
            SystemOption.key == PARTNER_ID_UNIQUE_ACROSS_TYPES_KEY
        )
    )
    return value == "true"


async def default_chain(db: AsyncSession) -> str | None:
    """Configured primary chain used when source or manually created transactions omit it."""
    value = await db.scalar(select(SystemOption.value).where(SystemOption.key == DEFAULT_CHAIN_KEY))
    normalized = value.strip() if value else ""
    return normalized or None


async def balancing_level(db: AsyncSession) -> str:
    """Configured Oracle system level used by totals defined at Balancing level."""
    value = await db.scalar(select(SystemOption.value).where(SystemOption.key == BALANCING_LEVEL_KEY))
    return value if value in BALANCING_LEVELS else "Store"


async def create_store_day_prior(db: AsyncSession) -> int:
    """Oracle's online Store Day lead setting; default to one day in advance."""
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == CREATE_STORE_DAY_PRIOR_KEY)
    )
    try:
        days = int(value) if value is not None else 1
    except ValueError:
        return 1
    return days if days in CREATE_STORE_DAY_PRIOR_VALUES else 1


async def sastdycr_commit_interval(db: AsyncSession) -> int:
    """Stores committed per expected-day batch checkpoint; default is explicitly one."""
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == SASTDYCR_COMMIT_INTERVAL_KEY)
    )
    try:
        interval = int(value) if value is not None else DEFAULT_SASTDYCR_COMMIT_INTERVAL
    except ValueError:
        return DEFAULT_SASTDYCR_COMMIT_INTERVAL
    if interval < 1 or interval > MAX_SASTDYCR_COMMIT_INTERVAL:
        return DEFAULT_SASTDYCR_COMMIT_INTERVAL
    return interval


async def audit_pipeline(db: AsyncSession) -> str:
    """Which audit pipeline runs store-day work: "current" (in-process) or "jobs" (workers)."""
    value = await db.scalar(
        select(SystemOption.value).where(SystemOption.key == AUDIT_PIPELINE_KEY)
    )
    return value if value in AUDIT_PIPELINES else DEFAULT_AUDIT_PIPELINE
