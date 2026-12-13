"""Retail foundation data used by Sales Audit controls."""

import csv
import hashlib
import io
import json
import logging
import re
import uuid
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from model_base import utcnow
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import (
    FoundationImportRun,
    FoundationReference,
    StoreLocationTrait,
)
from apps.controls.foundation.partners import partner_id_uniqueness_errors
from apps.controls.foundation.product_effectivity import ITEM_LEVELS, PRODUCT_REFERENCE_CATEGORIES
from apps.controls.foundation.tenders import normalize_attributes
from apps.csv_export import csv_row
from apps.database_errors import violates_unique_constraint
from apps.security.authentication import require_role
from apps.store_days.freshness import (
    invalidate_configuration_locked,
    invalidate_product_days,
    lock_configuration,
)

router = APIRouter(prefix="/api/foundation", tags=["Retail foundation data"])
logger = logging.getLogger(__name__)
VALID_CATEGORIES = {
    "Store",
    "Register",
    "Cashier",
    "Tender",
    "Item",
    "Product",
    "BankAccount",
    "GLAccount",
    "TaxCode",
    "BusinessCalendar",
    "ReferenceField",
    "Partner",
    "Supplier",
    "Warehouse",
    "InventoryStatus",
    "SalesAuditCode",
    "Currency",
    "SalesAuditErrorSystem",
    "StoreDay",
    "StorePOS",
    "StoreBanner",
    "SalesAuditVariableUPC",
    "SalesAuditPromotion",
}
REFERENCE_FIELD_LEVELS = {"Transaction", "Customer", "Item", "Tender"}
REFERENCE_FIELD_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
FOUNDATION_EXPORT_LIMIT = 50_000


# Oracle's sales audit guide names these templates but does not publish their workbook
# schemas. These CSVs are explicit Sales Audit Studio contracts mapped to supported domains.
MANAGE_DATA_TEMPLATES = {
    "Error Codes": {
        "filename": "error-codes-zetsa.csv",
        "headers": ("code", "description", "family", "impact", "active"),
        "supported": False,
        "note": "Use the Sales Audit error catalog JSON package; its governed fields differ from this reference CSV.",
    },
    "Reference Fields": {
        "filename": "reference-fields-zetsa.csv",
        "headers": ("category", "code", "name", "active", "attr_level", "attr_description"),
        "supported": True,
        "categories": ["ReferenceField"],
        "note": "Sales Audit Studio reference-field definition CSV; level is Transaction, Customer, Item, or Tender.",
    },
    "Currency Rounding Rules": {
        "filename": "currency-rounding-rules-legacy.csv",
        "headers": ("currency", "rounding_rule", "decimal_places", "active"),
        "supported": False,
        "note": "Legacy template only. Currency rounding rules are not applied by current audits.",
    },
    "Store Data": {
        "filename": "store-data-zetsa.csv",
        "headers": ("category", "code", "name", "active", "attributes_json"),
        "supported": False,
        "note": "Store records are ERP-owned and are maintained through a reviewed sync batch.",
    },
}


@router.get("/manage-data/templates")
async def list_manage_data_templates(
    _: dict = Depends(require_role("finance", "it")),
):
    """List the guide-named template choices with their Sales Audit Studio compatibility boundary."""
    return {
        "items": [
            {
                "name": name,
                "filename": definition["filename"],
                "headers": list(definition["headers"]),
                "supported": definition["supported"],
                "note": definition["note"],
            }
            for name, definition in MANAGE_DATA_TEMPLATES.items()
        ]
    }


@router.get("/manage-data/templates/{template_name}/csv")
async def download_manage_data_template(
    template_name: str,
    _: dict = Depends(require_role("finance", "it")),
):
    """Download a Sales Audit Studio CSV starter under each Oracle guide template label."""
    definition = MANAGE_DATA_TEMPLATES.get(template_name)
    if definition is None:
        raise HTTPException(status_code=404, detail="Unknown Manage Data template")
    content = csv_row(definition["headers"])
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{definition["filename"]}"'},
    )


def store_trait_rows(store_id: str, attributes: dict, active: bool) -> list[StoreLocationTrait]:
    traits = (
        attributes.get("location_traits", []) if active and isinstance(attributes, dict) else []
    )
    return [
        StoreLocationTrait(id=str(uuid.uuid4()), store_id=store_id, location_trait=trait)
        for trait in sorted(set(traits))
    ]


class ReferenceBody(BaseModel):
    category: str = Field(min_length=1, max_length=50)
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=255)
    active: bool = True
    attributes: dict = Field(default_factory=dict)

    @field_validator("category", "code", "name", mode="before")
    @classmethod
    def normalize_required_text(cls, value):
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("Value cannot be blank")
        return normalized

    @model_validator(mode="after")
    def validate_tender_attributes(self):
        """Tender attributes are checked the same way here as on the Tender types screen."""
        if self.category == "Tender":
            self.attributes = normalize_attributes(self.attributes)
        return self

    @model_validator(mode="after")
    def validate_reference_effective_dates(self):
        if self.category not in {*PRODUCT_REFERENCE_CATEGORIES, "Register", "Cashier"}:
            return self
        attributes = dict(self.attributes)
        effective_from = attributes.get("effective_from")
        effective_to = attributes.get("effective_to")
        if isinstance(effective_from, str):
            effective_from = effective_from.strip()
        if isinstance(effective_to, str):
            effective_to = effective_to.strip()
        if self.category in {"Register", "Cashier"} and not effective_from:
            raise ValueError(f"{self.category} references require an effective_from date")
        if effective_to and not effective_from:
            raise ValueError("Effective to requires effective from")
        try:
            start = date.fromisoformat(effective_from) if effective_from else None
            end = date.fromisoformat(effective_to) if effective_to else None
        except (TypeError, ValueError) as exc:
            raise ValueError("Effective dates must use YYYY-MM-DD") from exc
        if (effective_from and start is None) or (effective_to and end is None):
            raise ValueError("Effective dates must use YYYY-MM-DD")
        if start and end and end < start:
            raise ValueError("Effective to must be on or after effective from")
        if start:
            attributes["effective_from"] = start.isoformat()
        if end:
            attributes["effective_to"] = end.isoformat()
        self.attributes = attributes
        return self

    @model_validator(mode="after")
    def validate_item_hierarchy(self):
        """Style -> SKU -> Barcode: item_level and tran_level are 1-3; items below a Style name a parent."""
        if self.category not in PRODUCT_REFERENCE_CATEGORIES:
            return self
        attributes = dict(self.attributes)
        keys = ("item_level", "tran_level")
        given = [attributes.get(key) not in (None, "") for key in keys]
        if not any(given) and not str(attributes.get("item_parent") or "").strip():
            return self
        if not all(given):
            raise ValueError("Item hierarchy needs both item_level and tran_level")
        try:
            level, tran = (int(str(attributes[key]).strip()) for key in keys)
        except ValueError:
            raise ValueError("item_level and tran_level must be 1, 2 or 3") from None
        if level not in ITEM_LEVELS or tran not in ITEM_LEVELS:
            raise ValueError("item_level and tran_level must be 1, 2 or 3")
        parent = str(attributes.get("item_parent") or "").strip()
        if level > 1 and not parent:
            raise ValueError("Items below level 1 need an item_parent")
        if parent == self.code:
            raise ValueError("An item cannot be its own item_parent")
        attributes.update(item_level=level, tran_level=tran)
        if parent:
            attributes["item_parent"] = parent
        else:
            attributes.pop("item_parent", None)
        self.attributes = attributes
        return self

    @model_validator(mode="after")
    def validate_store_timezone(self):
        if self.category != "Store" or "iana_timezone" not in self.attributes:
            return self
        timezone = self.attributes["iana_timezone"]
        if not isinstance(timezone, str) or not timezone.strip():
            raise ValueError("Store iana_timezone must be a valid IANA timezone")
        timezone = timezone.strip()
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Store iana_timezone must be a valid IANA timezone") from None
        self.attributes = {**self.attributes, "iana_timezone": timezone}
        return self

    @model_validator(mode="after")
    def validate_reference_field_attributes(self):
        if self.category != "ReferenceField":
            return self
        if self.code not in {
            "reference_1",
            "reference_2",
            "reference_3",
            "reference_4",
        } and not REFERENCE_FIELD_CODE.fullmatch(self.code):
            raise ValueError(
                "ReferenceField code must be an uppercase letter followed by uppercase letters, digits, or underscores"
            )
        level = self.attributes.get("level")
        if not isinstance(level, str) or level not in REFERENCE_FIELD_LEVELS:
            raise ValueError(
                "ReferenceField attributes.level must be Transaction, Customer, Item, or Tender"
            )
        return self

    @model_validator(mode="after")
    def normalize_store_location_traits(self):
        """Keep Store traits in the canonical shape consumed by total calculation."""
        if self.category != "Store" or "location_traits" not in self.attributes:
            return self
        traits = self.attributes["location_traits"]
        if not isinstance(traits, list) or len(traits) > 100:
            raise ValueError("Store location_traits must be a list of at most 100 nonblank strings")
        normalized_traits = []
        for trait in traits:
            if not isinstance(trait, str) or not trait.strip():
                raise ValueError("Store location_traits must contain only nonblank strings")
            normalized_traits.append(trait.strip())
        normalized_traits = sorted(set(normalized_traits))
        self.attributes = {**self.attributes, "location_traits": normalized_traits}
        return self

    @model_validator(mode="after")
    def normalize_store_area(self):
        """A store's area is a whole number the area-limited totals compare against."""
        if self.category != "Store" or self.attributes.get("area") in (None, ""):
            return self
        area = self.attributes["area"]
        if isinstance(area, bool) or not (
            isinstance(area, int) or (isinstance(area, str) and area.strip().isdigit())
        ):
            raise ValueError("Store area must be a whole number")
        number = int(area)
        if not 0 <= number <= 99999:
            raise ValueError("Store area must be between 0 and 99999")
        self.attributes = {**self.attributes, "area": number}
        return self

    @model_validator(mode="after")
    def validate_business_calendar(self):
        if self.category != "BusinessCalendar":
            return self
        attributes = dict(self.attributes)
        business_date = attributes.get("business_date")
        try:
            normalized_date = date.fromisoformat(business_date).isoformat()
        except (TypeError, ValueError) as exc:
            raise ValueError("BusinessCalendar business_date must use YYYY-MM-DD") from exc
        store_id = attributes.get("store_id")
        if store_id is not None:
            if not isinstance(store_id, str) or not store_id.strip() or len(store_id.strip()) > 100:
                raise ValueError("BusinessCalendar store_id must be a nonblank store code")
            store_id = store_id.strip()
        is_open = attributes.get("is_open")
        if isinstance(is_open, str) and is_open.strip().lower() in {"true", "false"}:
            is_open = is_open.strip().lower() == "true"
        if not isinstance(is_open, bool):
            raise ValueError("BusinessCalendar is_open must be true or false")
        expected_code = f"{store_id}|{normalized_date}" if store_id else normalized_date
        if self.code.strip() != expected_code:
            raise ValueError(
                "BusinessCalendar code must be YYYY-MM-DD for company entries or STORE|YYYY-MM-DD"
            )
        self.code = expected_code
        self.attributes = {
            **attributes,
            "business_date": normalized_date,
            "store_id": store_id,
            "is_open": is_open,
        }
        return self


class OnlineStoreBody(BaseModel):
    online_store: bool
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return normalized


class StoreSalesImportsBody(BaseModel):
    systems: list[Literal["POS", "OMS"]] = Field(max_length=2)
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("systems")
    @classmethod
    def normalize_systems(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("Expected sales imports cannot contain duplicate systems")
        return sorted(values)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return normalized


class StoreExpectedPosRegistersBody(BaseModel):
    registers: list[str] = Field(max_length=250)
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("registers")
    @classmethod
    def normalize_registers(cls, values: list[str]) -> list[str]:
        normalized = []
        for value in values:
            register = value.strip()
            if not register or len(register) > 100:
                raise ValueError(
                    "Expected POS register IDs must be nonblank and at most 100 characters"
                )
            normalized.append(register)
        if len(normalized) != len(set(normalized)):
            raise ValueError("Expected POS registers cannot contain duplicates")
        return sorted(normalized)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return normalized


class FoundationImportBody(BaseModel):
    csv_text: str = Field(min_length=1, max_length=2_000_000)
    categories: list[str] = Field(min_length=1, max_length=len(VALID_CATEGORIES))
    file_name: str = Field(min_length=1, max_length=255)
    process_name: str | None = Field(default=None, max_length=100)
    template_name: str | None = Field(default=None, max_length=100)


class FoundationImportApplyBody(FoundationImportBody):
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$")
    run_id: str = Field(min_length=36, max_length=36)


async def require_calendar_store(db: AsyncSession, body: ReferenceBody) -> None:
    if body.category != "BusinessCalendar" or not body.attributes.get("store_id"):
        return
    exists = await db.scalar(
        select(FoundationReference.id).where(
            FoundationReference.category == "Store",
            FoundationReference.code == body.attributes["store_id"],
        )
    )
    if exists is None:
        raise HTTPException(
            status_code=422,
            detail="BusinessCalendar store_id must reference a Foundation Store",
        )


def parse_foundation_csv(
    csv_text: str, allowed_categories: set[str]
) -> tuple[list[dict], list[dict]]:
    """Parse a bounded foundation CSV and collect row errors without writing partial data."""
    reader = csv.DictReader(io.StringIO(csv_text))
    headers = reader.fieldnames or []
    normalized_headers = [header.strip().lower() for header in headers]
    required = {"category", "code", "name"}
    supported = required | {"active", "attributes_json", "category"}
    if allowed_categories == {"GLAccount"} and {"code", "name"} <= set(normalized_headers):
        required = {"code", "name"}
        supported = required | {"active", "attributes_json", "category"}
    elif allowed_categories == {"ReferenceField"} and {"code", "name"} <= set(normalized_headers):
        required = {"code", "name", "attr_level"}
        supported = required | {"active", "attr_description", "category"}
    if (
        not headers
        or len(set(normalized_headers)) != len(normalized_headers)
        or not required <= set(normalized_headers)
        or {header for header in normalized_headers if not header.startswith("attr_")} - supported
        or any(header == "attr_" for header in normalized_headers)
    ):
        return [], [
            {
                "row": 1,
                "message": (
                    "CSV headers must match the selected Foundation category contract and may "
                    "include active, attr_<name> columns (one per attribute), or attributes_json"
                ),
            }
        ]
    reader.fieldnames = normalized_headers
    normalized: list[dict] = []
    errors: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row_number, raw in enumerate(reader, start=2):
        if not raw or not any(
            value and value.strip() for value in raw.values() if isinstance(value, str)
        ):
            continue
        if None in raw:
            errors.append({"row": row_number, "message": "Row has more values than the header"})
            continue
        attributes_text = raw.get("attributes_json") or ""
        try:
            attributes = json.loads(attributes_text) if attributes_text.strip() else {}
            if not isinstance(attributes, dict):
                raise ValueError("attributes_json must contain a JSON object")
            # One plain column per attribute (attr_gl_account) so nobody has to type JSON.
            for header in normalized_headers:
                if header.startswith("attr_"):
                    value = (raw.get(header) or "").strip()
                    if value:
                        attributes[header.removeprefix("attr_")] = value
            attributes.setdefault("source", "ERP")
            active_text = (raw.get("active") or "true").strip().lower()
            if active_text not in {"true", "false", "1", "0", "yes", "no"}:
                raise ValueError("active must be true or false")
            candidate = ReferenceBody.model_validate(
                {
                    "category": raw.get("category") or next(iter(allowed_categories))
                    if len(allowed_categories) == 1
                    else raw.get("category"),
                    "code": raw.get("code"),
                    "name": raw.get("name"),
                    "active": active_text in {"true", "1", "yes"},
                    "attributes": attributes,
                }
            )
            if candidate.category not in allowed_categories:
                raise ValueError(f"category {candidate.category} is not part of this import")
        except (ValueError, ValidationError) as exc:
            message = (
                "; ".join(
                    f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
                    for issue in exc.errors()
                )
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            errors.append({"row": row_number, "message": message})
            continue
        key = (candidate.category, candidate.code)
        if key in seen:
            errors.append(
                {
                    "row": row_number,
                    "message": f"Duplicate {candidate.category} code {candidate.code} in file",
                }
            )
            continue
        seen.add(key)
        normalized.append(candidate.model_dump())
        if len(normalized) > 500:
            errors.append(
                {"row": row_number, "message": "A file may contain at most 500 data rows"}
            )
            break
    if not normalized and not errors:
        errors.append({"row": 1, "message": "CSV contains no data rows"})
    return normalized, errors


async def preview_foundation_rows(db: AsyncSession, rows: list[dict]) -> tuple[list[dict], str]:
    """Describe an import and fingerprint the current values it would change."""
    keys = {(row["category"], row["code"]) for row in rows}
    categories = {category for category, _ in keys}
    codes = {code for _, code in keys}
    existing = (
        (
            await db.execute(
                select(FoundationReference).where(
                    FoundationReference.category.in_(categories),
                    FoundationReference.code.in_(codes),
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {(row.category, row.code): row for row in existing}
    preview = []
    snapshot = []
    for row in rows:
        found = by_key.get((row["category"], row["code"]))
        snapshot.append(
            {
                "input": row,
                "existing": None
                if found is None
                else {
                    "id": found.id,
                    "name": found.name,
                    "active": found.active,
                    "attributes": found.attributes or {},
                    "updated_at": found.updated_at.isoformat() if found.updated_at else None,
                },
            }
        )
        if found is None:
            action = "Create"
        elif (
            found.name == row["name"]
            and found.active == row["active"]
            and (found.attributes or {}) == row["attributes"]
        ):
            action = "Unchanged"
        else:
            action = "Update"
        preview.append(
            {
                "category": row["category"],
                "code": row["code"],
                "name": row["name"],
                "active": row["active"],
                "attributes": row["attributes"],
                "level": row["attributes"].get("level")
                if row["category"] == "ReferenceField"
                else None,
                "action": action,
            }
        )
    token = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return preview, token


def view(row: FoundationReference):
    return {
        "id": row.id,
        "category": row.category,
        "code": row.code,
        "name": row.name,
        "active": row.active,
        "attributes": row.attributes,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def _is_duplicate_reference_code(exc: IntegrityError) -> bool:
    return violates_unique_constraint(
        exc,
        constraint_names={"uq_foundation_reference_category_code"},
        sqlite_messages={
            "UNIQUE constraint failed: foundation_references.category, foundation_references.code"
        },
    )


def validate_import_categories(categories: list[str]) -> set[str]:
    selected = set(categories)
    if len(selected) != len(categories) or not selected:
        raise HTTPException(
            status_code=422, detail="Choose one or more distinct foundation categories"
        )
    if selected - VALID_CATEGORIES:
        raise HTTPException(
            status_code=422, detail="Choose supported Foundation categories for the sync batch"
        )
    return selected


def foundation_import_run_view(run: FoundationImportRun) -> dict:
    return {
        "id": run.id,
        "process_name": run.process_name,
        "file_name": run.file_name,
        "categories": run.categories,
        "template_name": run.template_name,
        "status": run.status,
        "rows_total": run.rows_total,
        "created": run.created_count,
        "updated": run.updated_count,
        "unchanged": run.unchanged_count,
        "errors": run.errors or [],
        "error": run.error,
        "uploaded_by": run.uploaded_by,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }


@router.post("/import/preview")
async def preview_reference_import(
    body: FoundationImportBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    template_name = (body.template_name or "").strip()
    process_name = (body.process_name or body.file_name).strip()
    file_name = body.file_name.strip()
    if not process_name or not file_name:
        raise HTTPException(status_code=422, detail="Process name and file name cannot be blank")
    if template_name and template_name not in MANAGE_DATA_TEMPLATES:
        raise HTTPException(status_code=422, detail="Unsupported Manage Data template")
    if (
        template_name in MANAGE_DATA_TEMPLATES
        and not MANAGE_DATA_TEMPLATES[template_name]["supported"]
    ):
        error = "This template is reference-only in Sales Audit Studio; use the linked governed configuration workflow."
        run = FoundationImportRun(
            id=str(uuid.uuid4()),
            process_name=process_name,
            file_name=file_name,
            categories=body.categories,
            template_name=template_name or None,
            status="Validation failed",
            rows_total=0,
            errors=[{"row": 1, "message": error}],
            uploaded_by=user.get("user") or "ontology.user",
            finished_at=utcnow(),
        )
        db.add(run)
        await db.commit()
        return {"valid": False, "errors": run.errors, "rows": [], "counts": {}, "run_id": run.id}
    if template_name == "Reference Fields":
        expected = MANAGE_DATA_TEMPLATES[template_name]["categories"]
        if body.categories != expected:
            raise HTTPException(
                status_code=422,
                detail=f"{template_name} template must be imported from its matching Foundation category.",
            )
    categories = validate_import_categories(body.categories)
    rows, errors = parse_foundation_csv(body.csv_text, categories)
    if not errors:
        errors.extend(await partner_id_uniqueness_errors(db, rows))
    run = FoundationImportRun(
        id=str(uuid.uuid4()),
        process_name=process_name,
        file_name=file_name,
        categories=sorted(categories),
        template_name=template_name or None,
        status="Validation failed" if errors else "Previewed",
        rows_total=len(rows) + len({item["row"] for item in errors if item["row"] > 1}),
        errors=errors or None,
        uploaded_by=user.get("user") or "ontology.user",
        finished_at=utcnow() if errors else None,
    )
    db.add(run)
    if errors:
        await db.commit()
        return {
            "valid": False,
            "errors": errors,
            "rows": [],
            "counts": {},
            "run_id": run.id,
        }
    preview, preview_token = await preview_foundation_rows(db, rows)
    counts = {
        action.lower(): sum(row["action"] == action for row in preview)
        for action in ("Create", "Update", "Unchanged")
    }
    await db.commit()
    return {
        "valid": True,
        "errors": [],
        "rows": preview,
        "counts": counts,
        "preview_token": preview_token,
        "run_id": run.id,
    }


@router.get("/import/runs")
async def list_foundation_import_runs(
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, max_length=32),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    filters = _foundation_import_run_filters(q, status)
    total = await db.scalar(select(func.count()).select_from(FoundationImportRun).where(*filters))
    rows = (
        (
            await db.execute(
                select(FoundationImportRun)
                .where(*filters)
                .order_by(FoundationImportRun.started_at.desc(), FoundationImportRun.id.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [foundation_import_run_view(row) for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def _foundation_import_run_filters(q: str | None, status: str | None) -> list:
    filters = []
    normalized_status = (status or "").strip()
    if normalized_status:
        allowed_statuses = {"Previewed", "Validation failed", "Succeeded", "Stale", "Failed"}
        if normalized_status not in allowed_statuses:
            raise HTTPException(status_code=422, detail="Unsupported import process status")
        filters.append(FoundationImportRun.status == normalized_status)
    normalized_query = (q or "").strip()
    if normalized_query:
        filters.append(
            or_(
                func.lower(FoundationImportRun.process_name).contains(
                    normalized_query.lower(), autoescape=True
                ),
                func.lower(FoundationImportRun.file_name).contains(
                    normalized_query.lower(), autoescape=True
                ),
                func.lower(FoundationImportRun.uploaded_by).contains(
                    normalized_query.lower(), autoescape=True
                ),
                func.lower(FoundationImportRun.id).contains(
                    normalized_query.lower(), autoescape=True
                ),
            )
        )
    return filters


@router.get("/import/runs.csv")
async def export_foundation_import_runs(
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, max_length=32),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    filters = _foundation_import_run_filters(q, status)
    total = await db.scalar(select(func.count()).select_from(FoundationImportRun).where(*filters))
    row_limit = 50_000
    columns = (
        "process_id",
        "process_name",
        "file_name",
        "categories",
        "template_name",
        "status",
        "rows_total",
        "created",
        "updated",
        "unchanged",
        "issues",
        "error",
        "uploaded_by",
        "started_at",
        "finished_at",
    )

    async def generate():
        yield csv_row(columns)
        result = await db.stream(
            select(FoundationImportRun)
            .where(*filters)
            .order_by(FoundationImportRun.started_at.desc(), FoundationImportRun.id.desc())
            .limit(row_limit)
            .execution_options(yield_per=1000)
        )
        try:
            async for run in result.scalars():
                yield csv_row(
                    (
                        run.id,
                        run.process_name,
                        run.file_name,
                        ", ".join(run.categories or []),
                        run.template_name,
                        run.status,
                        run.rows_total,
                        run.created_count,
                        run.updated_count,
                        run.unchanged_count,
                        json.dumps(run.errors or [], ensure_ascii=False),
                        run.error,
                        run.uploaded_by,
                        run.started_at,
                        run.finished_at,
                    )
                )
        finally:
            await result.close()

    return StreamingResponse(
        generate(),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=foundation-import-runs.csv",
            "X-Foundation-Import-Truncated": "true" if total > row_limit else "false",
        },
    )


@router.post("/import")
async def import_references(
    body: FoundationImportApplyBody,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    categories = validate_import_categories(body.categories)
    rows, errors = parse_foundation_csv(body.csv_text, categories)
    if errors:
        raise HTTPException(
            status_code=422, detail={"message": "CSV validation failed", "errors": errors}
        )

    await lock_configuration(db, exclusive=True)
    run = await db.get(FoundationImportRun, body.run_id)
    actor = user.get("user") or "ontology.user"
    if run is None or run.uploaded_by != actor:
        raise HTTPException(status_code=404, detail="Foundation import process not found")
    if (
        run.status != "Previewed"
        or run.categories != sorted(categories)
        or run.template_name != (body.template_name or None)
    ):
        raise HTTPException(
            status_code=409,
            detail="This import process is no longer ready to apply. Preview the file again.",
        )
    _current_preview, current_token = await preview_foundation_rows(db, rows)
    if current_token != body.preview_token:
        run.status = "Stale"
        run.error = "Foundation data changed after this preview."
        run.finished_at = utcnow()
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail="Foundation data changed after this preview. Preview the file again before applying it.",
        )
    partner_errors = await partner_id_uniqueness_errors(db, rows)
    if partner_errors:
        run.status = "Validation failed"
        run.errors = partner_errors
        run.error = "Partner IDs are not unique across partner types."
        run.finished_at = utcnow()
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail={"message": run.error, "errors": partner_errors},
        )
    codes = {row["code"] for row in rows}
    existing = (
        (
            await db.execute(
                select(FoundationReference).where(
                    FoundationReference.category.in_(categories),
                    FoundationReference.code.in_(codes),
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {(row.category, row.code): row for row in existing}
    created = updated = unchanged = 0
    changed_store_traits: dict[str, list[StoreLocationTrait]] = {}
    changed_product_codes: set[str] = set()
    for item in rows:
        row = by_key.get((item["category"], item["code"]))
        if row is None:
            row = FoundationReference(
                id=str(uuid.uuid4()),
                category=item["category"],
                code=item["code"],
                name=item["name"],
                active=item["active"],
                attributes=item["attributes"],
                updated_by=actor,
            )
            db.add(row)
            created += 1
            if item["category"] == "Store":
                changed_store_traits[row.code] = store_trait_rows(
                    row.code, item["attributes"], item["active"]
                )
            if item["category"] in PRODUCT_REFERENCE_CATEGORIES:
                changed_product_codes.add(row.code)
        elif (
            row.name == item["name"]
            and row.active == item["active"]
            and (row.attributes or {}) == item["attributes"]
        ):
            unchanged += 1
        else:
            row.name = item["name"]
            row.active = item["active"]
            row.attributes = item["attributes"]
            row.updated_by = actor
            row.updated_at = utcnow()
            updated += 1
            if row.category == "Store":
                changed_store_traits[row.code] = store_trait_rows(
                    row.code, row.attributes, row.active
                )
            if row.category in PRODUCT_REFERENCE_CATEGORIES:
                changed_product_codes.add(row.code)
    changed_store_ids = sorted(changed_store_traits)
    for offset in range(0, len(changed_store_ids), 500):
        store_ids = changed_store_ids[offset : offset + 500]
        await db.execute(
            delete(StoreLocationTrait).where(StoreLocationTrait.store_id.in_(store_ids))
        )
        for store_id in store_ids:
            db.add_all(changed_store_traits[store_id])
    affected_product_days = await invalidate_product_days(db, changed_product_codes, actor)
    if changed_store_traits:
        await invalidate_configuration_locked(
            db,
            actor=actor,
            reason="ERP foundation batch changed Store data",
            stores=set(changed_store_traits),
        )
    run.status = "Succeeded"
    run.rows_total = len(rows)
    run.created_count = created
    run.updated_count = updated
    run.unchanged_count = unchanged
    run.finished_at = utcnow()
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        failed_run = await db.get(FoundationImportRun, body.run_id)
        if failed_run is not None:
            failed_run.status = "Failed"
            failed_run.error = "The database rejected one or more reference changes."
            failed_run.finished_at = utcnow()
            await db.commit()
        if _is_duplicate_reference_code(exc):
            raise HTTPException(
                status_code=409,
                detail="A reference changed while the import was being applied. Preview the file again.",
            ) from exc
        raise
    audit_handoff = None
    if affected_product_days:
        try:
            from apps.ingest.auto_audit import reconcile_after_import

            audit_handoff = await reconcile_after_import(
                db,
                "Foundation",
                [],
                extra_scopes={
                    (business_date, store_id)
                    for store_id, business_date in affected_product_days
                },
            )
        except Exception:
            # The ERP batch has already committed. Do not make a successful sync look
            # retryable just because its follow-up audit job could not be enqueued.
            await db.rollback()
            logger.exception(
                "Foundation sync applied but audit handoff failed for %s affected Store Days",
                len(affected_product_days),
            )
            audit_handoff = {
                "enabled": True,
                "error": "Audit follow-up could not be scheduled. Review affected Store Days manually.",
            }
    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "affected_store_days": len(affected_product_days),
        "audit_handoff": audit_handoff,
    }


@router.get("/location-traits")
async def list_location_traits(
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    """Return active store location-trait codes for rule and total authoring."""
    traits: set[str] = set()
    offset = 0
    page_size = 500
    while offset < 50_000:
        rows = (
            (
                await db.execute(
                    select(FoundationReference.attributes)
                    .where(
                        FoundationReference.category == "Store",
                        FoundationReference.active.is_(True),
                    )
                    .order_by(FoundationReference.code, FoundationReference.id)
                    .offset(offset)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        for attributes in rows:
            values = attributes.get("location_traits", []) if isinstance(attributes, dict) else []
            if isinstance(values, list):
                traits.update(
                    value.strip() for value in values if isinstance(value, str) and value.strip()
                )
        offset += len(rows)
        if len(rows) < page_size:
            break
    if offset >= 50_000 and await db.scalar(
        select(FoundationReference.id)
        .where(
            FoundationReference.category == "Store",
            FoundationReference.active.is_(True),
        )
        .offset(50_000)
        .limit(1)
    ):
        raise HTTPException(
            status_code=409,
            detail="Location trait catalog exceeds the 50,000-store lookup limit",
        )
    return {"items": sorted(traits)}


@router.get("")
async def list_references(
    category: str | None = Query(default=None, max_length=50),
    categories: str | None = Query(default=None, max_length=500),
    q: str | None = Query(default=None, max_length=100),
    format: Literal["json", "csv"] = "json",
    limit: int = Query(default=200, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role("finance", "it")),
):
    """Return a bounded page and category counts for the Foundation Data screen."""
    selected = {value.strip() for value in (categories or "").split(",") if value.strip()}
    if category:
        selected.add(category)
    if selected - VALID_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unsupported foundation category")

    filters = []
    if selected:
        filters.append(FoundationReference.category.in_(selected))
    normalized_query = (q or "").strip()
    if normalized_query:
        filters.append(
            or_(
                func.lower(FoundationReference.code).contains(
                    normalized_query.lower(), autoescape=True
                ),
                func.lower(FoundationReference.name).contains(
                    normalized_query.lower(), autoescape=True
                ),
            )
        )

    if format == "csv":
        columns = ("category", "code", "name", "active", "attributes_json")
        total = await db.scalar(
            select(func.count()).select_from(FoundationReference).where(*filters)
        )

        async def generate():
            yield csv_row(columns)
            result = await db.stream(
                select(FoundationReference)
                .where(*filters)
                .order_by(
                    FoundationReference.category,
                    FoundationReference.code,
                    FoundationReference.id,
                )
                .limit(FOUNDATION_EXPORT_LIMIT)
                .execution_options(yield_per=1000)
            )
            try:
                async for row in result.scalars():
                    yield csv_row(
                        (
                            row.category,
                            row.code,
                            row.name,
                            str(row.active).lower(),
                            json.dumps(row.attributes or {}, ensure_ascii=False, sort_keys=True),
                        )
                    )
            finally:
                await result.close()

        return StreamingResponse(
            generate(),
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=foundation-data.csv",
                "X-Foundation-Truncated": str(total > FOUNDATION_EXPORT_LIMIT).lower(),
            },
        )

    total = (
        await db.execute(select(func.count()).select_from(FoundationReference).where(*filters))
    ).scalar_one()
    category_counts = dict(
        (
            await db.execute(
                select(FoundationReference.category, func.count()).group_by(
                    FoundationReference.category
                )
            )
        ).all()
    )
    rows = (
        (
            await db.execute(
                select(FoundationReference)
                .where(*filters)
                .order_by(
                    FoundationReference.category, FoundationReference.code, FoundationReference.id
                )
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [view(row) for row in rows],
        "total": total,
        "category_counts": category_counts,
    }


@router.put("/{reference_id}/online-store")
async def update_online_store(
    reference_id: str,
    body: OnlineStoreBody,
    user: dict = Depends(require_role("it", "admin")),
):
    raise HTTPException(
        status_code=405,
        detail="Store records are ERP-owned. Submit changes through a reviewed sync batch.",
    )


@router.put("/{reference_id}/sales-audit-imports")
async def update_store_sales_audit_imports(
    reference_id: str,
    body: StoreSalesImportsBody,
    user: dict = Depends(require_role("it", "admin")),
):
    raise HTTPException(
        status_code=405,
        detail="Store records are ERP-owned. Submit changes through a reviewed sync batch.",
    )


@router.put("/{reference_id}/expected-pos-registers")
async def update_store_expected_pos_registers(
    reference_id: str,
    body: StoreExpectedPosRegistersBody,
    user: dict = Depends(require_role("it", "admin")),
):
    raise HTTPException(
        status_code=405,
        detail="Store records are ERP-owned. Submit changes through a reviewed sync batch.",
    )


@router.post("")
async def create_reference(
    body: ReferenceBody,
    _: dict = Depends(require_role("finance", "it")),
):
    raise HTTPException(
        status_code=405,
        detail="Foundation records are ERP-owned. Submit changes through a reviewed sync batch.",
    )


@router.put("/{reference_id}")
async def update_reference(
    reference_id: str,
    body: ReferenceBody,
    _: dict = Depends(require_role("finance", "it")),
):
    raise HTTPException(
        status_code=405,
        detail="Foundation records are ERP-owned. Submit changes through a reviewed sync batch.",
    )
