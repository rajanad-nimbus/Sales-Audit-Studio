"""Oracle Universal Account Reconciliation total export selection."""

from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import String, cast, false, not_, select

from apps.cash.bank_lookup import consolidating_mappings, expand_bank_tokens, has_bank_tokens
from apps.controls.foundation.models import FoundationReference
from apps.exports.eligibility import store_day_export_invalid
from apps.exports.models import ExportBatch, ExportDestination, ExportItem
from apps.store_days.models import AuditTotal, StoreDay
from apps.totals.models import AuditTotalDefinition

DATASET = "uar_totals"
MAX_BATCH = 5000
UAR_USAGE_TYPES = ("Lottery", "Bank Deposit", "Money Order", "Credit Card")


async def build_uar_totals(
    db,
    destination: ExportDestination,
    scope: str = "all",
    *,
    lock_days: bool = False,
    store_ids: list[str] | set[str] | None = None,
) -> tuple[list[dict], list[tuple], None, None]:
    """Build current, mapped UAR totals for one configured file usage type."""
    config = destination.config or {}
    usage_type = config.get("uar_usage_type")
    if config.get("target_application") != "UAR" or usage_type not in UAR_USAGE_TYPES:
        raise HTTPException(
            status_code=422,
            detail="Configure this destination for a supported Oracle UAR usage type first.",
        )

    definitions = (
        await db.execute(
            select(AuditTotalDefinition.id, AuditTotalDefinition.usages).where(
                AuditTotalDefinition.usages.is_not(None)
            )
        )
    ).all()
    usage_by_definition: dict[str, dict] = {}
    allowed_ids: list[str] = []
    for definition_id, usages in definitions:
        if not isinstance(usages, list) or not usages:
            continue
        for usage in usages:
            if (
                isinstance(usage, dict)
                and usage.get("destination_id") == destination.id
                and usage.get("uar_usage_type") == usage_type
            ):
                allowed_ids.append(definition_id)
                usage_by_definition[definition_id] = usage
                break

    if not allowed_ids:
        return [], [], None, None

    version = "v" + cast(StoreDay.audit_version, String)
    reserved = (
        select(ExportItem.id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.object_id == AuditTotal.id,
            ExportItem.object_version == version,
        )
        .exists()
    )
    previously_exported = (
        select(ExportItem.id)
        .join(ExportBatch, ExportBatch.id == ExportItem.batch_id)
        .where(
            ExportItem.destination_id == destination.id,
            ExportItem.dataset == DATASET,
            ExportItem.state == "Delivered",
            ExportBatch.status.in_(("Sent", "Acknowledged")),
            ExportItem.store_id == StoreDay.store_id,
            ExportItem.business_date == StoreDay.business_date,
        )
        .exists()
    )
    query = (
        select(StoreDay, AuditTotal, previously_exported.label("backpost"))
        .join(
            AuditTotal,
            (AuditTotal.store_day_id == StoreDay.id)
            & (AuditTotal.audit_version == StoreDay.audit_version),
        )
        .where(
            StoreDay.status == "Closed",
            StoreDay.totals_stale.is_(False),
            AuditTotal.definition_id.is_not(None),
            not_(reserved),
            AuditTotal.definition_id.in_(allowed_ids),
            not_(
                store_day_export_invalid(
                    db, destination.name, StoreDay.store_id, StoreDay.business_date
                )
            ),
        )
    )
    if store_ids is not None:
        query = query.where(StoreDay.store_id.in_(store_ids) if store_ids else false())
    if scope == "current":
        query = query.where(not_(previously_exported))
    elif scope == "backposts":
        query = query.where(previously_exported)
    if lock_days:
        query = query.with_for_update(of=StoreDay, skip_locked=True)

    selected = (
        await db.execute(
            query.order_by(StoreDay.business_date, StoreDay.store_id, AuditTotal.id).limit(
                MAX_BATCH + 1
            )
        )
    ).all()
    if len(selected) > MAX_BATCH:
        raise HTTPException(
            status_code=413,
            detail=f"UAR export exceeds {MAX_BATCH:,} total rows; narrow the selection.",
        )
    if not selected:
        return [], [], None, None

    stores = {day.store_id for day, _total, _backpost in selected}
    store_refs = (
        await db.execute(
            select(FoundationReference.code, FoundationReference.attributes).where(
                FoundationReference.category == "Store",
                FoundationReference.code.in_(stores),
            )
        )
    ).all()
    state_by_store = {}
    for store_id, attributes in store_refs:
        attributes = attributes if isinstance(attributes, dict) else {}
        state_by_store[store_id] = str(
            attributes.get("state_code")
            or attributes.get("province_code")
            or attributes.get("state")
            or attributes.get("province")
            or ""
        )

    currency_set = {total.currency for _day, total, _backpost in selected}
    if len(currency_set) > 1:
        raise HTTPException(
            status_code=422,
            detail=(
                "UAR file rows do not carry currency. Export one currency per destination; "
                "convert totals through an approved process first."
            ),
        )

    bank_by_store = {
        mapping["store_id"]: mapping for mapping in await consolidating_mappings(db, stores)
    }

    def reference(usage: dict, field: str, store_id: str) -> str:
        text = usage.get(field) or ""
        if not has_bank_tokens(text):
            return text
        mapping = bank_by_store.get(store_id)
        if mapping is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Store {store_id} has no consolidating bank account, which this UAR "
                    "reference needs. Add it under Foundation data, Bank stores."
                ),
            )
        return expand_bank_tokens(text, mapping)

    records: list[dict] = []
    items: list[tuple] = []
    sequence_by_day: dict[str, int] = defaultdict(int)
    for day, total, is_backpost in selected:
        sequence_by_day[day.id] += 1
        usage = usage_by_definition.get(total.definition_id or "", {})
        records.append(
            {
                "store_id": day.store_id,
                "business_date": day.business_date,
                "audit_version": day.audit_version,
                "amount": str(total.calculated_amount),
                "total_code": "1" if total.calculated_amount < 0 else "2",
                "reference_1": reference(usage, "uar_reference_1", day.store_id),
                "total_sequence": sequence_by_day[day.id],
                "reference_2": reference(usage, "uar_reference_2", day.store_id),
                "reference_3": reference(usage, "uar_reference_3", day.store_id),
                "state": state_by_store.get(day.store_id, ""),
                "account": total.total_name,
                "currency": total.currency,
                "backpost": is_backpost,
            }
        )
        items.append(
            (
                total.id,
                f"v{day.audit_version}",
                {
                    "record_ref": f"{day.store_id}/{day.business_date}/{total.total_name}",
                    "store_id": day.store_id,
                    "business_date": day.business_date,
                    "backpost": is_backpost,
                },
            )
        )
    return records, items, None, None
