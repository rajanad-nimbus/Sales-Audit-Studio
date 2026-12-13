"""Selectable sales audit reference-data extracts supported by Sales Audit Studio source mappings."""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.foundation.models import FoundationReference
from apps.exports.models import ExportDestination, ExportItem

DATASET_TENDERS = "sagetref_tenders"
DATASET_STORE_DAYS = "sagetref_store_days"
DATASET_STORE_POS = "sagetref_store_pos"
DATASET_STORE_BANNERS = "sagetref_store_banners"
STORE_DAY_FIELDS = (
    ("store", "Store", "oracle_store_number", 10, True),
    ("business_date", "StoreDay", None, 8, False),
    ("store_day_sequence", "StoreDay", "oracle_store_day_sequence", 20, True),
    ("day", "StoreDay", "oracle_day", 3, True),
    ("generated_transaction_number", "StoreDay", "oracle_generated_transaction_number", 6, False),
    ("pos_data_expected", "StoreDay", "oracle_pos_data_expected", 1, False),
    ("currency_decimal_places", "StoreDay", "oracle_currency_decimal_places", 1, True),
    ("currency_code", "StoreDay", "oracle_currency_code", 3, False),
    ("country_id", "StoreDay", "oracle_country_id", 3, False),
    ("vat_include_indicator", "StoreDay", "oracle_vat_include_indicator", 1, False),
)
REFERENCE_FILES = {
    "sagetref_promotions": (
        "SalesAuditPromotion",
        "promotion",
        (
            ("promotion_id", "oracle_promotion_id", 10, True),
            ("component_id", "oracle_component_id", 10, True),
        ),
    ),
    "sagetref_variable_upcs": (
        "SalesAuditVariableUPC",
        "variable_upc",
        (
            ("format_id", "oracle_format_id", 1, False),
            ("format_description", "oracle_format_description", 20, False),
            ("prefix_length", "oracle_prefix_length", 1, True),
            ("begin_item_digit", "oracle_begin_item_digit", 2, True),
            ("begin_variable_digit", "oracle_begin_variable_digit", 2, True),
            ("check_digit", "oracle_check_digit", 2, True),
            ("default_prefix", "oracle_default_prefix", 1, True),
            ("prefix", "oracle_prefix", 1, True),
        ),
    ),
    "sagetref_codes": (
        "SalesAuditCode",
        "code",
        (
            ("code_type", "oracle_code_type", 4, False),
            ("code", "oracle_code_id", 6, False),
            ("code_sequence", "oracle_code_sequence", 4, True),
        ),
    ),
    "sagetref_currencies": (
        "Currency",
        "currency",
        (("currency_code", "oracle_currency_code", 1, False),),
    ),
    "sagetref_partners": (
        "Partner",
        "partner",
        (
            ("partner_type", "oracle_partner_type", 6, False),
            ("partner_id", "oracle_partner_id", 10, False),
        ),
    ),
    "sagetref_suppliers": (
        "Supplier",
        "supplier",
        (
            ("supplier_id", "oracle_supplier_id", 10, True),
            ("supplier_status", "oracle_supplier_status", 1, False),
        ),
    ),
    "sagetref_warehouses": (
        "Warehouse",
        "warehouse",
        (("warehouse_id", "oracle_warehouse_id", 10, True),),
    ),
    "sagetref_inventory_statuses": (
        "InventoryStatus",
        "inventory_status",
        (("inventory_status", "oracle_inventory_status", 10, False),),
    ),
    "sagetref_errors": (
        "SalesAuditErrorSystem",
        "error",
        (
            ("error_code", "oracle_error_code", 25, False),
            ("system_code", "oracle_system_code", 6, False),
            ("error_description", "description", 255, False),
            ("recommended_solution", "recommended_solution", 255, False),
        ),
    ),
}


async def build_sagetref_tenders(
    db: AsyncSession, destination: ExportDestination
) -> tuple[list[dict], list[tuple], None, None]:
    """Build Oracle IntCon000123 rows from explicitly mapped active tender references."""
    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Sales audit SAGETREF tender references require a sales audit flat-file destination.",
        )

    tenders = list(
        (
            await db.scalars(
                select(FoundationReference)
                .where(
                    FoundationReference.category == "Tender",
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        ).all()
    )
    records: list[dict] = []
    seen_codes: set[str] = set()
    for tender in tenders:
        attributes = tender.attributes if isinstance(tender.attributes, dict) else {}
        code = str(attributes.get("oracle_non_merch_code") or "").strip()
        if not code:
            raise HTTPException(
                status_code=422,
                detail=f"Tender '{tender.code}' has no Oracle non-merchant code mapping.",
            )
        if len(code) > 6 or any(ord(char) < 32 or ord(char) > 126 for char in code):
            raise HTTPException(
                status_code=422,
                detail=f"Tender '{tender.code}' Oracle non-merchant code must be printable and at most 6 characters.",
            )
        if code in seen_codes:
            raise HTTPException(
                status_code=422,
                detail=f"Duplicate Oracle non-merchant code '{code}' is mapped to multiple tenders.",
            )
        seen_codes.add(code)
        records.append({"non_merch_code": code})
    if not records:
        return [], [], None, None
    snapshot_version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"{DATASET_TENDERS}:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == DATASET_TENDERS,
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(
        item.state == "Pending" and item.object_version != snapshot_version for item in previous
    ):
        raise HTTPException(
            status_code=409,
            detail="A previous sales audit tender reference snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == snapshot_version for item in previous):
        return [], [], None, None
    items = [(snapshot_id, snapshot_version, {"record_ref": "SAGETREF/TenderTypes"})]
    return records, items, None, None


async def build_sagetref_store_days(db: AsyncSession, destination: ExportDestination):
    """Build Oracle IntCon000118 rows from explicit store and lifecycle mappings."""
    from datetime import date

    from apps.store_days.models import StoreDay

    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Sales audit Store/Day references require a sales audit flat-file destination.",
        )
    stores = {
        row.code: row
        for row in (
            await db.scalars(
                select(FoundationReference).where(
                    FoundationReference.category == "Store",
                    FoundationReference.active.is_(True),
                )
            )
        ).all()
    }
    store_day_mappings = {
        row.code: row
        for row in (
            await db.scalars(
                select(FoundationReference).where(
                    FoundationReference.category == "StoreDay",
                    FoundationReference.active.is_(True),
                )
            )
        ).all()
    }
    days = list(
        (
            await db.scalars(select(StoreDay).order_by(StoreDay.store_id, StoreDay.business_date))
        ).all()
    )
    records: list[dict] = []
    seen_sequences: set[str] = set()
    for day_row in days:
        store_row = stores.get(day_row.store_id)
        if store_row is None:
            raise HTTPException(
                status_code=422,
                detail=f"Store '{day_row.store_id}' has no active Foundation mapping for sales audit Store/Day export.",
            )
        attributes = store_row.attributes if isinstance(store_row.attributes, dict) else {}
        day_mapping = store_day_mappings.get(f"{day_row.store_id}|{day_row.business_date}")
        day_attributes = (
            day_mapping.attributes
            if day_mapping and isinstance(day_mapping.attributes, dict)
            else {}
        )
        record: dict[str, str] = {}
        for field_name, mapping_category, attribute, width, numeric in STORE_DAY_FIELDS:
            if field_name == "business_date":
                try:
                    value = date.fromisoformat(day_row.business_date).strftime("%Y%m%d")
                except ValueError:
                    raise HTTPException(
                        status_code=422, detail="Store Day has an invalid business date."
                    ) from None
            else:
                source_attributes = attributes if mapping_category == "Store" else day_attributes
                value = str(source_attributes.get(attribute) or "").strip()
                if not value:
                    raise HTTPException(
                        status_code=422,
                        detail=f"{'Store' if mapping_category == 'Store' else 'Store Day'} '{day_row.store_id}/{day_row.business_date}' is missing {attribute} for sales audit Store/Day export.",
                    )
            if len(value) > width or any(ord(char) < 32 or ord(char) > 126 for char in value):
                raise HTTPException(
                    status_code=422,
                    detail=f"Store/Day field {field_name} must be printable and at most {width} characters.",
                )
            if numeric and not value.isdigit():
                raise HTTPException(
                    status_code=422,
                    detail=f"Store/Day field {field_name} must contain digits only.",
                )
            if field_name in {"pos_data_expected", "vat_include_indicator"} and value not in {
                "Y",
                "N",
            }:
                raise HTTPException(
                    status_code=422, detail=f"Store/Day field {field_name} must be Y or N."
                )
            record[field_name] = value
        sequence = record["store_day_sequence"]
        if sequence in seen_sequences:
            raise HTTPException(
                status_code=422, detail="Duplicate Oracle Store Day sequence mapping."
            )
        seen_sequences.add(sequence)
        records.append(record)
    if not records:
        return [], [], None, None
    version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"{DATASET_STORE_DAYS}:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == DATASET_STORE_DAYS,
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(item.state == "Pending" and item.object_version != version for item in previous):
        raise HTTPException(
            status_code=409,
            detail="A previous sales audit Store/Day snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == version for item in previous):
        return [], [], None, None
    return records, [(snapshot_id, version, {"record_ref": "SAGETREF/StoreDay"})], None, None


async def build_sagetref_store_pos(db: AsyncSession, destination: ExportDestination):
    """Build Oracle IntCon000122 rows from explicit Store/POS mappings."""
    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Sales audit Store/POS references require a sales audit flat-file destination.",
        )
    stores = {
        row.code: row
        for row in (
            await db.scalars(
                select(FoundationReference).where(
                    FoundationReference.category == "Store",
                    FoundationReference.active.is_(True),
                )
            )
        ).all()
    }
    mappings = list(
        (
            await db.scalars(
                select(FoundationReference)
                .where(
                    FoundationReference.category == "StorePOS",
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        ).all()
    )
    records: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for mapping in mappings:
        if "|" not in mapping.code:
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' must use STORE_CODE|SOURCE_POS_TYPE.",
            )
        store_code, source_pos_type = mapping.code.split("|", 1)
        store = stores.get(store_code)
        if store is None:
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' has no active Store reference.",
            )
        store_attributes = store.attributes if isinstance(store.attributes, dict) else {}
        store_number = str(store_attributes.get("oracle_store_number") or "").strip()
        attributes = mapping.attributes if isinstance(mapping.attributes, dict) else {}
        pos_type = str(attributes.get("oracle_pos_type") or "").strip()
        if not store_number:
            raise HTTPException(
                status_code=422,
                detail=f"Store '{store_code}' has no oracle_store_number mapping.",
            )
        if not pos_type:
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' has no oracle_pos_type mapping.",
            )
        start_number = str(attributes.get("oracle_start_transaction_number") or "").strip()
        end_number = str(attributes.get("oracle_end_transaction_number") or "").strip()
        if not start_number or not end_number:
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' requires Oracle start and end transaction numbers.",
            )
        if len(store_number) > 10 or not store_number.isdigit():
            raise HTTPException(
                status_code=422,
                detail=f"Store '{store_code}' oracle_store_number must contain up to 10 digits.",
            )
        if len(pos_type) > 6 or any(ord(char) < 32 or ord(char) > 126 for char in pos_type):
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' oracle_pos_type must be printable and at most 6 characters.",
            )
        if any(len(value) > 10 or not value.isdigit() for value in (start_number, end_number)):
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' transaction number bounds must contain up to 10 digits.",
            )
        if int(start_number) > int(end_number):
            raise HTTPException(
                status_code=422,
                detail=f"Store/POS mapping '{mapping.code}' start transaction number exceeds its end number.",
            )
        key = (store_number, pos_type)
        if key in seen:
            raise HTTPException(status_code=422, detail="Duplicate Oracle Store/POS mapping.")
        seen.add(key)
        records.append(
            {
                "store": store_number,
                "pos_type": pos_type,
                "start_transaction_number": start_number,
                "end_transaction_number": end_number,
            }
        )
    if not records:
        return [], [], None, None
    version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"{DATASET_STORE_POS}:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == DATASET_STORE_POS,
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(item.state == "Pending" and item.object_version != version for item in previous):
        raise HTTPException(
            status_code=409,
            detail="A previous sales audit Store/POS snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == version for item in previous):
        return [], [], None, None
    return (
        records,
        [(snapshot_id, version, {"record_ref": "SAGETREF/StorePOS"})],
        None,
        None,
    )


async def build_sagetref_store_banners(db: AsyncSession, destination: ExportDestination):
    """Build Oracle IntCon000128 rows from explicit Store/Banner mappings."""
    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Sales audit Store/Banner references require a sales audit flat-file destination.",
        )
    stores = {
        row.code: row
        for row in (
            await db.scalars(
                select(FoundationReference).where(
                    FoundationReference.category == "Store",
                    FoundationReference.active.is_(True),
                )
            )
        ).all()
    }
    mappings = list(
        (
            await db.scalars(
                select(FoundationReference)
                .where(
                    FoundationReference.category == "StoreBanner",
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        ).all()
    )
    records: list[dict[str, str]] = []
    seen_stores: set[str] = set()
    for mapping in mappings:
        store = stores.get(mapping.code)
        if store is None:
            raise HTTPException(
                status_code=422,
                detail=f"Store/Banner mapping '{mapping.code}' has no active Store reference.",
            )
        store_attributes = store.attributes if isinstance(store.attributes, dict) else {}
        store_number = str(store_attributes.get("oracle_store_number") or "").strip()
        attributes = mapping.attributes if isinstance(mapping.attributes, dict) else {}
        banner_id = str(attributes.get("oracle_banner_id") or "").strip()
        if not store_number:
            raise HTTPException(
                status_code=422,
                detail=f"Store '{mapping.code}' has no oracle_store_number mapping.",
            )
        if not banner_id:
            raise HTTPException(
                status_code=422,
                detail=f"Store/Banner mapping '{mapping.code}' has no oracle_banner_id mapping.",
            )
        if len(store_number) > 10 or not store_number.isdigit():
            raise HTTPException(
                status_code=422,
                detail=f"Store '{mapping.code}' oracle_store_number must contain up to 10 digits.",
            )
        if len(banner_id) > 4 or not banner_id.isdigit():
            raise HTTPException(
                status_code=422,
                detail=f"Store/Banner mapping '{mapping.code}' oracle_banner_id must contain up to 4 digits.",
            )
        if store_number in seen_stores:
            raise HTTPException(status_code=422, detail="Duplicate Oracle Store/Banner mapping.")
        seen_stores.add(store_number)
        records.append({"store": store_number, "banner_id": banner_id})
    if not records:
        return [], [], None, None
    version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"{DATASET_STORE_BANNERS}:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == DATASET_STORE_BANNERS,
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(item.state == "Pending" and item.object_version != version for item in previous):
        raise HTTPException(
            status_code=409,
            detail="A previous sales audit Store/Banner snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == version for item in previous):
        return [], [], None, None
    return (
        records,
        [(snapshot_id, version, {"record_ref": "SAGETREF/StoreBanner"})],
        None,
        None,
    )


async def build_sagetref_reference(db: AsyncSession, destination: ExportDestination, dataset: str):
    """Build a documented sales audit reference subfile from explicit Foundation mappings."""
    if dataset not in REFERENCE_FILES:
        raise HTTPException(status_code=422, detail="Unsupported SAGETREF reference dataset.")
    if (
        destination.kind != "file"
        or destination.format != "flat"
        or (destination.config or {}).get("target_application") != "SalesAudit"
    ):
        raise HTTPException(
            status_code=422,
            detail="Sales audit reference files require a sales audit flat-file destination.",
        )
    if dataset == "sagetref_errors":
        return await build_sagetref_errors(db, destination)
    category, file_name, fields = REFERENCE_FILES[dataset]
    rows = list(
        (
            await db.scalars(
                select(FoundationReference)
                .where(
                    FoundationReference.category == category,
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        ).all()
    )
    records = []
    seen = set()
    for row in rows:
        attributes = row.attributes if isinstance(row.attributes, dict) else {}
        record = {}
        for field_name, attribute, width, numeric in fields:
            value = str(attributes.get(attribute) or "").strip()
            if not value:
                raise HTTPException(
                    status_code=422,
                    detail=f"{category} '{row.code}' has no {attribute} mapping.",
                )
            if len(value) > width or any(ord(char) < 32 or ord(char) > 126 for char in value):
                raise HTTPException(
                    status_code=422,
                    detail=f"{category} '{row.code}' {attribute} must be printable and at most {width} characters.",
                )
            if numeric and not value.isdigit():
                raise HTTPException(
                    status_code=422,
                    detail=f"{category} '{row.code}' {attribute} must contain digits only.",
                )
            record[field_name] = value
        values = tuple(record.values())
        key = (
            values[:2]
            if dataset in {"sagetref_codes", "sagetref_partners", "sagetref_promotions"}
            else values
        )
        if dataset not in {"sagetref_codes", "sagetref_partners", "sagetref_promotions"}:
            key = values[:1]
        if key in seen:
            raise HTTPException(
                status_code=422,
                detail=f"Duplicate Oracle {file_name} reference mapping is configured.",
            )
        seen.add(key)
        records.append(record)
    if not records:
        return [], [], None, None
    snapshot_version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"{dataset}:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == dataset,
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(
        item.state == "Pending" and item.object_version != snapshot_version for item in previous
    ):
        raise HTTPException(
            status_code=409,
            detail=f"A previous sales audit {file_name} snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == snapshot_version for item in previous):
        return [], [], None, None
    return (
        records,
        [(snapshot_id, snapshot_version, {"record_ref": f"SAGETREF/{file_name}"})],
        None,
        None,
    )


async def build_sagetref_errors(db: AsyncSession, destination: ExportDestination):
    """Join active audit errors to explicit Oracle error/system-code mappings."""
    from apps.totals.models import SalesAuditErrorDefinition

    definitions = list(
        (
            await db.scalars(
                select(SalesAuditErrorDefinition)
                .where(SalesAuditErrorDefinition.active.is_(True))
                .order_by(SalesAuditErrorDefinition.code)
            )
        ).all()
    )
    mapping_rows = list(
        (
            await db.scalars(
                select(FoundationReference)
                .where(
                    FoundationReference.category == "SalesAuditErrorSystem",
                    FoundationReference.active.is_(True),
                )
                .order_by(FoundationReference.code)
            )
        ).all()
    )
    definitions_by_code = {row.code: row for row in definitions}
    systems_by_error: dict[str, set[str]] = {}
    for mapping in mapping_rows:
        attributes = mapping.attributes if isinstance(mapping.attributes, dict) else {}
        error_code = str(attributes.get("oracle_error_code") or "").strip()
        system_code = str(attributes.get("oracle_system_code") or "").strip()
        if not error_code or not system_code:
            raise HTTPException(
                status_code=422,
                detail=f"Sales audit error-system mapping '{mapping.code}' requires oracle_error_code and oracle_system_code.",
            )
        if (
            len(error_code) > 25
            or len(system_code) > 6
            or any(ord(char) < 32 or ord(char) > 126 for char in error_code + system_code)
        ):
            raise HTTPException(
                status_code=422,
                detail=f"Sales audit error-system mapping '{mapping.code}' exceeds the documented error or system code width.",
            )
        if error_code not in definitions_by_code:
            raise HTTPException(
                status_code=422,
                detail=f"Sales audit error-system mapping '{mapping.code}' refers to an unknown or inactive error '{error_code}'.",
            )
        systems = systems_by_error.setdefault(error_code, set())
        if system_code in systems:
            raise HTTPException(
                status_code=422,
                detail=f"Duplicate sales audit system code '{system_code}' is mapped to error '{error_code}'.",
            )
        systems.add(system_code)

    records = []
    for error_code, definition in definitions_by_code.items():
        systems = systems_by_error.get(error_code, set())
        if not systems:
            raise HTTPException(
                status_code=422,
                detail=f"Active audit error '{error_code}' has no Oracle system-code mapping.",
            )
        description = str(definition.description or "")
        solution = str(definition.recommended_solution or "")
        error_fields = (error_code, description, solution)
        if (
            len(error_code) > 25
            or len(description) > 255
            or len(solution) > 255
            or any(
                ord(char) < 32 or ord(char) > 126
                for field_value in error_fields
                for char in field_value
            )
        ):
            raise HTTPException(
                status_code=422,
                detail=f"Active audit error '{error_code}' has a non-printable value or exceeds an Oracle SAGETREF error-file field width.",
            )
        for system_code in sorted(systems):
            records.append(
                {
                    "error_code": error_code,
                    "system_code": system_code,
                    "error_description": description,
                    "recommended_solution": solution,
                }
            )
    if not records:
        return [], [], None, None
    snapshot_version = hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:40]
    snapshot_id = f"sagetref_errors:{destination.id}"
    previous = list(
        (
            await db.scalars(
                select(ExportItem).where(
                    ExportItem.destination_id == destination.id,
                    ExportItem.dataset == "sagetref_errors",
                    ExportItem.object_id == snapshot_id,
                )
            )
        ).all()
    )
    if any(
        item.state == "Pending" and item.object_version != snapshot_version for item in previous
    ):
        raise HTTPException(
            status_code=409,
            detail="A previous sales audit error reference snapshot is unresolved; reconcile it before exporting a changed snapshot.",
        )
    if any(item.object_version == snapshot_version for item in previous):
        return [], [], None, None
    return (
        records,
        [(snapshot_id, snapshot_version, {"record_ref": "SAGETREF/ErrorCodes"})],
        None,
        None,
    )
