"""Bank and store ACH adjustment ledger for next-day settlement review."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cash.bank_routes import consolidating_mappings, replace_consolidating_mappings
from apps.cash.models import (
    ACHAdjustment,
    ACHStoreEstimate,
    ACHTransferConfiguration,
)
from apps.csv_export import csv_row
from apps.ingest.manifests import validate_business_date
from apps.security import scope
from apps.security.authentication import require_role
from apps.store_days.models import StoreDay
from apps.store_days.readiness import holding_back, readiness
from apps.totals.currency import validate_currency

router = APIRouter(prefix="/api/ach", tags=["ACH"])
MAX_ACH_EXPORT = 50_000


class ACHEstimateBody(BaseModel):
    store_id: str = Field(min_length=1, max_length=50)
    business_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    currency: str = Field(default="USD", min_length=3, max_length=3)
    estimated_deposit: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    today_estimated_adjustment: Decimal | None = Field(
        default=None, max_digits=15, decimal_places=2
    )
    rationale: str = Field(min_length=3, max_length=500)

    @field_validator("business_date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        try:
            return validate_business_date(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("store_id", "rationale")
    @classmethod
    def normalize_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value

    @field_validator("currency")
    @classmethod
    def valid_currency_code(cls, value: str) -> str:
        return validate_currency(value)


class ACHBankMapping(BaseModel):
    store_id: str = Field(min_length=1, max_length=50)
    bank_id: str = Field(min_length=1, max_length=50)
    bank_name: str = Field(min_length=1, max_length=100)
    consolidating_account: str = Field(min_length=1, max_length=100)
    partner_country: str = Field(min_length=2, max_length=2)
    partner_currency: str = Field(min_length=3, max_length=3)
    rdfi_account_type: Literal["Checking", "Savings"]

    @field_validator("store_id", "bank_id", "bank_name", "consolidating_account")
    @classmethod
    def normalize_bank_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value

    @field_validator("partner_country")
    @classmethod
    def normalize_country(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise ValueError("Use a two-letter partner country code")
        return value

    @field_validator("partner_currency")
    @classmethod
    def validate_partner_currency(cls, value: str) -> str:
        return validate_currency(value)


class ACHConfigurationBody(BaseModel):
    revision: int = Field(ge=0)
    originator_name: str = Field(min_length=1, max_length=100)
    originator_id: str = Field(min_length=1, max_length=20)
    banks: list[ACHBankMapping] = Field(max_length=500)
    enabled: bool = False

    @field_validator("originator_name", "originator_id")
    @classmethod
    def normalize_originator(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value

    @field_validator("banks")
    @classmethod
    def unique_banks(cls, value: list[ACHBankMapping]) -> list[ACHBankMapping]:
        ids = [bank.store_id for bank in value]
        if len(ids) != len(set(ids)):
            raise ValueError("Each store must have one ACH consolidating bank mapping")
        return value


def _mask_secret(value: str | None) -> str | None:
    return f"••••{value[-4:]}" if value else None


def ach_configuration_view(row: ACHTransferConfiguration | None, banks: list[dict]) -> dict:
    if row is None:
        return {
            "revision": 0,
            "enabled": False,
            "configured": False,
            "originator_name": None,
            "originator_id": None,
            "banks": banks,
        }
    return {
        "revision": row.revision,
        "enabled": row.enabled,
        "configured": bool(row.originator_name and row.originator_id and banks),
        "originator_name": row.originator_name,
        "originator_id": row.originator_id,
        "banks": banks,
    }


@router.get("/transfer-readiness")
async def transfer_readiness(
    business_date: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Preview audited store-day eligibility for ACH; does not calculate or create a bank file."""
    try:
        business_date = validate_business_date(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    query = select(StoreDay).where(StoreDay.business_date == business_date)
    if store_id:
        if scope.scoped(user):
            scope.require_store(user, store_id)
        query = query.where(StoreDay.store_id == store_id)
    query = scope.restrict(query, user, StoreDay.store_id)
    days = (await db.execute(query.order_by(StoreDay.store_id))).scalars().all()
    views = await readiness(db, days)
    items = []
    for day in days:
        view = views[day.id]
        blockers = holding_back(view)
        # Export-system error-pending statuses are eligible to preview, per Oracle's saexpach
        # Store Day selection. They remain visibly classified; this endpoint never releases funds.
        items.append(
            {
                "store_id": day.store_id,
                "business_date": day.business_date,
                "store_day_status": day.status,
                "audit_status": view["audit"]["audit_status"],
                "ingest_state": view["ingest"]["state"],
                "audit_state": view["audit"]["state"],
                "audited": view["audit"]["audited"],
                "eligible_for_review": (
                    view["ingest"]["state"] == "Complete"
                    and view["audit"]["audit_status"]
                    in {"Audited", "HQ Errors Pending", "Store Errors Pending"}
                ),
                "blockers": blockers,
            }
        )
    configuration = (
        await db.execute(
            select(ACHTransferConfiguration).where(ACHTransferConfiguration.id == "default")
        )
    ).scalar_one_or_none()
    estimate_rows = (
        (
            await db.execute(
                select(ACHStoreEstimate)
                .where(ACHStoreEstimate.business_date == business_date)
                .order_by(ACHStoreEstimate.store_id, ACHStoreEstimate.version.desc())
            )
        )
        .scalars()
        .all()
    )
    estimates = {}
    for estimate in estimate_rows:
        estimates.setdefault(estimate.store_id, estimate)
    store_adjustments = (
        await db.execute(
            select(
                ACHAdjustment.store_id,
                ACHAdjustment.currency,
                func.sum(ACHAdjustment.adjustment_amount),
            )
            .where(
                ACHAdjustment.record_type == "Store",
                ACHAdjustment.business_date == business_date,
                ACHAdjustment.status == "Active",
                ACHAdjustment.store_id.is_not(None),
            )
            .group_by(ACHAdjustment.store_id, ACHAdjustment.currency)
        )
    ).all()
    adjustment_totals = {(store, currency): amount for store, currency, amount in store_adjustments}
    bank_map = {bank["store_id"]: bank for bank in await consolidating_mappings(db)}
    for item in items:
        estimate = estimates.get(item["store_id"])
        item["estimated_deposit"] = estimate.estimated_deposit if estimate else None
        item["estimate_currency"] = estimate.currency if estimate else None
        item["estimate_version"] = estimate.version if estimate else None
        item["estimate_rationale"] = estimate.rationale if estimate else None
        item["today_estimated_adjustment"] = (
            estimate.today_estimated_adjustment if estimate else None
        )
        item["store_adjustments"] = [
            {"currency": currency, "amount": amount}
            for (store, currency), amount in adjustment_totals.items()
            if store == item["store_id"]
        ]
        item["bank_mapping"] = bank_map.get(item["store_id"])
        adjustment_currency_conflict = bool(
            estimate
            and any(
                store == item["store_id"] and currency != estimate.currency
                for store, currency in adjustment_totals
            )
        )
        if (
            estimate
            and estimate.today_estimated_adjustment is not None
            and item["eligible_for_review"]
            and not adjustment_currency_conflict
        ):
            manual_adjustment = adjustment_totals.get((item["store_id"], estimate.currency), 0)
            item["transfer_amount"] = (
                estimate.estimated_deposit + estimate.today_estimated_adjustment + manual_adjustment
            )
            item["transfer_amount_status"] = "Calculated from configured local-currency inputs"
        else:
            item["transfer_amount"] = None
            item["transfer_amount_status"] = (
                "Today's estimated-deposit adjustment is missing"
                if estimate and estimate.today_estimated_adjustment is None
                else "Store adjustment currency does not match the estimate"
                if adjustment_currency_conflict
                else "Unavailable until an estimate and eligible Store Day are present"
            )
    file_blockers = []
    if not estimates:
        file_blockers.append(
            "No reviewed next-day deposit estimates are configured for this business date."
        )
    if any(item["eligible_for_review"] and item.get("estimated_deposit") is None for item in items):
        file_blockers.append(
            "One or more eligible stores lack an explicit Finance deposit estimate."
        )
    if any(
        item["eligible_for_review"]
        and item.get("estimated_deposit") is not None
        and item.get("today_estimated_adjustment") is None
        for item in items
    ):
        file_blockers.append(
            "One or more eligible stores lack today's estimated-deposit adjustment."
        )
    if (
        configuration is None
        or not configuration.enabled
        or not configuration.originator_name
        or not configuration.originator_id
    ):
        file_blockers.append("ACH originator metadata is not configured and enabled.")
    if any(not item.get("bank_mapping") for item in items if item["eligible_for_review"]):
        file_blockers.append("One or more eligible stores lack a consolidating bank mapping.")
    if any(
        store in estimates and currency != estimates[store].currency
        for (store, currency) in adjustment_totals
    ):
        file_blockers.append(
            "Store adjustments include a currency without a matching estimate; currency conversion is not configured."
        )
    file_blockers.append(
        "Protected originator and RDFI account/routing credentials must be supplied by the deployment secret manager."
    )
    return {
        "business_date": business_date,
        "settlement_date": (date.fromisoformat(business_date) + timedelta(days=1)).isoformat(),
        "transfer_file_created": False,
        "file_blockers": file_blockers,
        "items": items,
    }


@router.get("/transfer-configuration")
async def get_transfer_configuration(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    row = (
        await db.execute(
            select(ACHTransferConfiguration).where(ACHTransferConfiguration.id == "default")
        )
    ).scalar_one_or_none()
    return ach_configuration_view(row, await consolidating_mappings(db))


@router.put("/transfer-configuration")
async def put_transfer_configuration(
    body: ACHConfigurationBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("it")),
):
    row = (
        await db.execute(
            select(ACHTransferConfiguration)
            .where(ACHTransferConfiguration.id == "default")
            .with_for_update()
        )
    ).scalar_one_or_none()
    current_revision = row.revision if row else 0
    if body.revision != current_revision:
        raise HTTPException(
            status_code=409, detail="ACH configuration changed. Reload before saving."
        )
    before = ach_configuration_view(row, await consolidating_mappings(db))
    if row is None:
        row = ACHTransferConfiguration(id="default", revision=1, banks=[])
        db.add(row)
    else:
        row.revision += 1
    row.originator_name = body.originator_name
    row.originator_id = body.originator_id
    row.enabled = body.enabled
    row.updated_by = user.get("user") or "ontology.user"
    row.updated_at = datetime.now(UTC)
    await replace_consolidating_mappings(db, body.banks, row.updated_by)
    row.banks = await consolidating_mappings(db)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_TRANSFER_CONFIGURATION_UPDATED",
            actor=row.updated_by,
            object_type="ACHTransferConfiguration",
            object_id="default",
            action_description="ACH transfer metadata updated; bank account credentials remain in the deployment secret manager",
            before_state=before,
            after_state=ach_configuration_view(row, row.banks),
        )
    )
    await db.commit()
    await db.refresh(row)
    return ach_configuration_view(row, await consolidating_mappings(db))


@router.post("/estimates", status_code=201)
async def record_transfer_estimate(
    body: ACHEstimateBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    scope.require_store(user, body.store_id)
    day = (
        await db.execute(
            select(StoreDay).where(
                StoreDay.store_id == body.store_id,
                StoreDay.business_date == body.business_date,
            )
        )
    ).scalar_one_or_none()
    if day is None:
        raise HTTPException(status_code=404, detail="Store Day not found for the estimate date")
    latest = (
        await db.execute(
            select(ACHStoreEstimate)
            .where(
                ACHStoreEstimate.store_id == body.store_id,
                ACHStoreEstimate.business_date == body.business_date,
            )
            .order_by(ACHStoreEstimate.version.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    row = ACHStoreEstimate(
        id=str(uuid.uuid4()),
        store_id=body.store_id,
        business_date=body.business_date,
        currency=body.currency,
        estimated_deposit=body.estimated_deposit,
        today_estimated_adjustment=body.today_estimated_adjustment,
        rationale=body.rationale,
        version=(latest.version + 1) if latest else 1,
        created_by=user.get("user") or "ontology.user",
    )
    db.add(row)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_TRANSFER_ESTIMATE_RECORDED",
            actor=row.created_by,
            object_type="ACHStoreEstimate",
            object_id=row.id,
            action_description=f"ACH next-day deposit estimate recorded for {body.store_id}/{body.business_date}",
            after_state={
                "store_id": body.store_id,
                "business_date": body.business_date,
                "currency": body.currency,
                "estimated_deposit": str(body.estimated_deposit),
                "today_estimated_adjustment": (
                    str(body.today_estimated_adjustment)
                    if body.today_estimated_adjustment is not None
                    else None
                ),
                "rationale": body.rationale,
                "version": row.version,
            },
        )
    )
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "store_id": row.store_id,
        "business_date": row.business_date,
        "currency": row.currency,
        "estimated_deposit": row.estimated_deposit,
        "today_estimated_adjustment": row.today_estimated_adjustment,
        "rationale": row.rationale,
        "version": row.version,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


class ACHAdjustmentBody(BaseModel):
    record_type: Literal["Bank", "Store"]
    store_id: str | None = Field(default=None, max_length=50)
    bank_id: str = Field(min_length=1, max_length=50)
    account_reference: str = Field(min_length=1, max_length=100)
    business_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    currency: str = Field(default="USD", min_length=3, max_length=3)
    adjustment_amount: Decimal = Field(max_digits=15, decimal_places=2)
    note: str = Field(min_length=1, max_length=500)

    @field_validator("business_date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        try:
            return validate_business_date(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("store_id", "account_reference")
    @classmethod
    def normalize_optional(cls, value: str | None) -> str | None:
        normalized = value.strip() if value is not None else None
        if value is not None and not normalized:
            raise ValueError("Value cannot be blank")
        return normalized

    @field_validator("bank_id", "note")
    @classmethod
    def normalize_required(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        return value

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc


def view(row: ACHAdjustment) -> dict:
    return {
        "id": row.id,
        "record_type": row.record_type,
        "store_id": row.store_id,
        "bank_id": row.bank_id,
        "account_reference": row.account_reference,
        "business_date": row.business_date,
        "currency": row.currency,
        "adjustment_amount": row.adjustment_amount,
        "note": row.note,
        "status": row.status,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "reversed_by": row.reversed_by,
        "reversed_at": row.reversed_at,
    }


class ACHAdjustmentUpdateBody(ACHAdjustmentBody):
    pass


@router.get("/adjustments")
async def list_adjustments(
    record_type: Annotated[Literal["Bank", "Store"] | None, Query()] = None,
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    bank_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    business_date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    status: Annotated[Literal["Active", "Reversed"] | None, Query()] = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
    format: Literal["json", "csv"] = "json",
):
    if scope.scoped(user) and record_type == "Bank":
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    filters = []
    if record_type:
        filters.append(ACHAdjustment.record_type == record_type)
    if store_id:
        filters.append(ACHAdjustment.store_id == store_id)
    if bank_id:
        filters.append(ACHAdjustment.bank_id == bank_id)
    if business_date:
        try:
            validate_business_date(business_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        filters.append(ACHAdjustment.business_date == business_date)
    if status:
        filters.append(ACHAdjustment.status == status)
    query = scope.restrict(select(ACHAdjustment).where(*filters), user, ACHAdjustment.store_id)
    ordering = (
        ACHAdjustment.business_date.desc(),
        ACHAdjustment.created_at.desc(),
        ACHAdjustment.id,
    )
    if format == "csv":
        total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
        if total > MAX_ACH_EXPORT:
            raise HTTPException(
                status_code=413,
                detail=f"Export contains {total:,} ACH adjustments; limit is {MAX_ACH_EXPORT:,}. Narrow the filters.",
            )
        columns = (
            "record_type",
            "store_id",
            "bank_id",
            "account_reference",
            "business_date",
            "currency",
            "adjustment_amount",
            "note",
            "status",
            "created_by",
            "created_at",
            "reversed_by",
            "reversed_at",
        )

        async def generate():
            yield csv_row(columns)
            result = await db.stream(query.order_by(*ordering).execution_options(yield_per=1000))
            try:
                async for row in result.scalars():
                    item = view(row)
                    yield csv_row(item[column] for column in columns)
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="ach-adjustments.csv"'},
        )
    rows = (
        (await db.execute(query.order_by(*ordering).offset(skip).limit(limit + 1))).scalars().all()
    )
    return {"items": [view(row) for row in rows[:limit]], "has_more": len(rows) > limit}


@router.get("/settlement-summary")
async def settlement_summary(
    record_type: Annotated[Literal["Bank", "Store"], Query()],
    business_date: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
    store_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    bank_id: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    """Group active manual adjustments by their next-day settlement destination."""
    try:
        business_date = validate_business_date(business_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if record_type == "Bank" and scope.scoped(user):
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    if record_type == "Bank" and store_id:
        raise HTTPException(
            status_code=422, detail="Bank ACH summaries cannot be filtered by store"
        )

    filters = [
        ACHAdjustment.record_type == record_type,
        ACHAdjustment.business_date == business_date,
        ACHAdjustment.status == "Active",
    ]
    if store_id:
        filters.append(ACHAdjustment.store_id == store_id)
    if bank_id:
        filters.append(ACHAdjustment.bank_id == bank_id)
    query = (
        select(
            ACHAdjustment.bank_id,
            ACHAdjustment.store_id,
            ACHAdjustment.account_reference,
            ACHAdjustment.currency,
            func.sum(ACHAdjustment.adjustment_amount),
            func.count(ACHAdjustment.id),
        )
        .where(*filters)
        .group_by(
            ACHAdjustment.bank_id,
            ACHAdjustment.store_id,
            ACHAdjustment.account_reference,
            ACHAdjustment.currency,
        )
        .order_by(
            ACHAdjustment.store_id,
            ACHAdjustment.bank_id,
            ACHAdjustment.account_reference,
            ACHAdjustment.currency,
        )
    )
    query = scope.restrict(query, user, ACHAdjustment.store_id)
    rows = (await db.execute(query)).all()
    settlement_date = (date.fromisoformat(business_date) + timedelta(days=1)).isoformat()
    return {
        "record_type": record_type,
        "business_date": business_date,
        "settlement_date": settlement_date,
        "items": [
            {
                "bank_id": bank_id,
                "store_id": store,
                "account_reference": account_reference,
                "currency": currency,
                "net_adjustment": amount,
                "active_adjustments": count,
            }
            for bank_id, store, account_reference, currency, amount, count in rows
        ],
    }


@router.post("/adjustments", status_code=201)
async def add_adjustment(
    body: ACHAdjustmentBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    if scope.scoped(user) and body.record_type == "Bank":
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    if body.record_type == "Store" and not body.store_id:
        raise HTTPException(status_code=422, detail="A store is required for a store adjustment")
    if body.record_type == "Store":
        scope.require_store(user, body.store_id)
    if body.record_type == "Bank" and body.store_id:
        raise HTTPException(
            status_code=422, detail="A bank adjustment cannot be assigned to a store"
        )
    row = ACHAdjustment(
        id=str(uuid.uuid4()), **body.model_dump(), created_by=user.get("user") or "ontology.user"
    )
    db.add(row)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_ADJUSTMENT_ADDED",
            actor=row.created_by,
            object_type="ACHAdjustment",
            object_id=row.id,
            action_description=f"{row.record_type} ACH adjustment added for {row.bank_id}/{row.business_date}",
            after_state={
                **body.model_dump(mode="json"),
                "adjustment_amount": str(body.adjustment_amount),
            },
        )
    )
    await db.commit()
    await db.refresh(row)
    return view(row)


@router.put("/adjustments/{adjustment_id}")
async def update_adjustment(
    adjustment_id: str,
    body: ACHAdjustmentUpdateBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    row = (
        await db.execute(
            select(ACHAdjustment).where(ACHAdjustment.id == adjustment_id).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="ACH adjustment not found")
    if row.status != "Active":
        raise HTTPException(status_code=409, detail="Only active ACH adjustments can be edited")
    if scope.scoped(user) and row.record_type == "Bank":
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    if row.record_type == "Store":
        scope.require_store(user, row.store_id)
    if body.record_type != row.record_type:
        raise HTTPException(status_code=422, detail="Adjustment type cannot be changed")
    if scope.scoped(user) and body.store_id != row.store_id:
        scope.require_store(user, body.store_id)
    before = view(row)
    for field, value in body.model_dump().items():
        setattr(row, field, value)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_ADJUSTMENT_UPDATED",
            actor=user.get("user") or "ontology.user",
            object_type="ACHAdjustment",
            object_id=row.id,
            action_description="ACH adjustment updated",
            before_state={
                key: value.isoformat()
                if isinstance(value, datetime)
                else str(value)
                if isinstance(value, Decimal)
                else value
                for key, value in before.items()
            },
            after_state={**body.model_dump(mode="json"), "status": row.status},
        )
    )
    await db.commit()
    await db.refresh(row)
    return view(row)


@router.delete("/adjustments/{adjustment_id}")
async def delete_adjustment(
    adjustment_id: str,
    reason: Annotated[str, Query(min_length=3, max_length=500)],
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    row = (
        await db.execute(
            select(ACHAdjustment).where(ACHAdjustment.id == adjustment_id).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="ACH adjustment not found")
    if row.status != "Active":
        raise HTTPException(status_code=409, detail="Only active ACH adjustments can be deleted")
    if scope.scoped(user) and row.record_type == "Bank":
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    if row.record_type == "Store":
        scope.require_store(user, row.store_id)
    reason = reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Reason must contain at least three characters")
    actor = user.get("user") or "ontology.user"
    before = view(row)
    row.status = "Deleted"
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_ADJUSTMENT_DELETED",
            actor=actor,
            object_type="ACHAdjustment",
            object_id=row.id,
            action_description=f"ACH adjustment deleted: {reason}",
            before_state={
                key: value.isoformat()
                if isinstance(value, datetime)
                else str(value)
                if isinstance(value, Decimal)
                else value
                for key, value in before.items()
            },
            after_state={"status": "Deleted", "reason": reason},
        )
    )
    await db.commit()
    await db.refresh(row)
    return view(row)


@router.post("/adjustments/{adjustment_id}/reverse")
async def reverse_adjustment(
    adjustment_id: str,
    reason: Annotated[str, Query(min_length=3, max_length=500)],
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance")),
):
    row = (
        await db.execute(
            select(ACHAdjustment).where(ACHAdjustment.id == adjustment_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="ACH adjustment not found")
    if scope.scoped(user) and row.record_type == "Bank":
        raise HTTPException(status_code=403, detail="Bank-wide ACH records require HQ access")
    if row.record_type == "Store":
        scope.require_store(user, row.store_id)
    if row.status != "Active":
        raise HTTPException(status_code=409, detail="ACH adjustment has already been reversed")
    reason = reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Reason must contain at least three characters")
    actor = user.get("user") or "ontology.user"
    row.status = "Reversed"
    row.reversed_by = actor
    row.reversed_at = datetime.now(UTC)
    db.add(
        AuditEvent(
            id=str(uuid.uuid4()),
            event_type="ACH_ADJUSTMENT_REVERSED",
            actor=actor,
            object_type="ACHAdjustment",
            object_id=row.id,
            action_description=f"ACH adjustment reversed: {reason}",
            before_state={"status": "Active", "adjustment_amount": str(row.adjustment_amount)},
            after_state={"status": "Reversed", "reason": reason},
        )
    )
    await db.commit()
    await db.refresh(row)
    return view(row)
