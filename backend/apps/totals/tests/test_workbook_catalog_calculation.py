"""Exercise every client total against literal calculation outcomes."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from models import Base, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest.models import RegisterEvent
from apps.ingest.pos_formats.standard import TOTAL
from apps.totals.calculation import calculate_store_day
from apps.totals.client_totals import CLIENT_TOTALS
from apps.totals.models import AuditTotalDefinition
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)

DAY = "2026-10-01"
STAMP = datetime(2026, 10, 1, 12, tzinfo=UTC)
RAW_TOTALS = [row for row in CLIENT_TOTALS if row["calculation_basis"] == "Raw"]
ALL_TOTALS = [AuditTotalDefinition(**row, revision=1, rollups=[]) for row in CLIENT_TOTALS]


def _comma_values(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _positive_value(condition: dict) -> str:
    operator, value = condition["operator"], condition.get("value", "")
    if operator == "eq":
        return str(value)
    if operator == "in":
        return _comma_values(str(value))[0]
    if operator == "not_in":
        return "UNLISTED"
    if operator in {"gte", "lte"}:
        return str(value)
    if operator == "lt":
        return str(Decimal(str(value)) - Decimal("10"))
    if operator == "gt":
        return str(Decimal(str(value)) + Decimal("10"))
    raise AssertionError(f"Unsupported client-total test operator: {operator}")


def _area_for(restrictions: list[dict]) -> int:
    lower = max(
        (
            int(item["value"])
            for item in restrictions
            if item["field"] == "store_area" and item["operator"] == "gte"
        ),
        default=2000,
    )
    upper = min(
        (
            int(item["value"])
            for item in restrictions
            if item["field"] == "store_area" and item["operator"] == "lte"
        ),
        default=9999,
    )
    assert lower <= upper
    return lower


def _item_code(restrictions: list[dict]) -> str:
    voucher_rule = next(
        (
            item
            for item in restrictions
            if item["realm"] == "Line" and item["field"] == "item_voucher_kind"
        ),
        None,
    )
    if voucher_rule:
        allowed = _comma_values(voucher_rule["value"])
        return {
            "GIFTCARD": "100000000001",
            "MCR": "200000000001",
            "VIRTUAL": "300000000001",
        }[allowed[0]]
    code_rule = next(
        (item for item in restrictions if item["realm"] == "Line" and item["field"] == "item_code"),
        None,
    )
    if code_rule and code_rule["operator"] == "in":
        return _comma_values(code_rule["value"])[0]
    return "TEST-SKU"


def _wrong_item_code(condition: dict, restrictions: list[dict]) -> str:
    if condition["field"] == "item_voucher_kind":
        allowed = set(_comma_values(condition["value"]))
        return next(
            number
            for kind, number in (
                ("VIRTUAL", "300000000001"),
                ("GIFTCARD", "100000000001"),
                ("MCR", "200000000001"),
            )
            if kind not in allowed
        )
    if condition["field"] == "item_code" and condition["operator"] == "in":
        return "NOT-IN-LIST"
    if condition["field"] == "item_code" and condition["operator"] == "not_in":
        return _comma_values(condition["value"])[0]
    return _item_code(restrictions)


def _wrong_value(condition: dict) -> str:
    operator, value = condition["operator"], str(condition.get("value", ""))
    if condition["field"] == "store_area":
        number = int(value)
        return str(number - 1 if operator == "gte" else number + 1)
    if operator == "eq":
        return "NOT-" + value
    if operator == "in":
        return "NOT-IN-LIST"
    if operator == "not_in":
        return _comma_values(value)[0]
    if operator == "lt":
        return str(Decimal(value) + Decimal("10"))
    if operator == "gt":
        return str(Decimal(value) - Decimal("10"))
    raise AssertionError(f"Unsupported client-total test operator: {operator}")


def _make_candidate(total: dict, index: int, broken: dict | None = None):
    restrictions = total["restrictions"]
    values = {realm: {} for realm in ("Transaction", "Line", "Tender", "Tax")}
    for item in restrictions:
        values[item["realm"]][item["field"]] = _positive_value(item)
    if broken is not None:
        values[broken["realm"]][broken["field"]] = _wrong_value(broken)

    transaction_id = f"{total['id']}-{index}"
    store_id = f"STORE-{total['id']}-{index}"
    transaction_fields = values["Transaction"]
    area_conditions = [
        item
        for item in restrictions
        if item["realm"] == "Transaction" and item["field"] == "store_area"
    ]
    area = _area_for(area_conditions) if area_conditions else None
    if broken and broken["field"] == "store_area":
        area = int(values["Transaction"]["store_area"])

    transaction = CanonicalTransaction(
        id=transaction_id,
        business_date=DAY,
        transaction_date=STAMP,
        event_timestamp=STAMP,
        processing_timestamp=STAMP,
        settlement_date=DAY,
        transaction_type=(total["transaction_types"] or ["Sale"])[0],
        transaction_subtype=transaction_fields.get("transaction_subtype"),
        source_lineage="pos-map-v1",
        currency="USD",
        signed_amount=Decimal("10.00"),
        store_id=store_id,
        register_id=transaction_fields.get("register_id", "001"),
        channel_id="Store",
    )

    line = None
    tender = None
    tax = None
    if any(item["realm"] == "Line" for item in restrictions):
        line_fields = values["Line"]
        line = TransactionLine(
            id=f"line-{transaction_id}",
            transaction_id=transaction_id,
            line_no=1,
            item_code=line_fields.get("item_code", _item_code(restrictions)),
            quantity=Decimal("1"),
            unit_price=Decimal("10.00"),
            source_attributes={
                key: line_fields[key] for key in ("item_type", "item_status") if key in line_fields
            },
            voucher_kind=line_fields.get("voucher_kind"),
            gross_amount=Decimal("10.00"),
            tax_amount=Decimal("10.00"),
        )
        # item_voucher_kind is derived from the item number, not a stored line field.
        if broken and broken["realm"] == "Line":
            line.item_code = _wrong_item_code(broken, restrictions)

    if any(item["realm"] == "Tender" for item in restrictions):
        tender_fields = values["Tender"]
        amount = Decimal("10.00")
        if total["name"] == "MCRISSUE":
            amount = Decimal("-10.00")
        if "amount" in tender_fields:
            amount = Decimal(tender_fields["amount"])
        tender = TransactionTender(
            id=f"tender-{transaction_id}",
            transaction_id=transaction_id,
            tender_type="Other",
            client_tender_code=tender_fields.get("client_tender_code"),
            amount=amount,
        )

    if total["measure"] == "Tax":
        tax = TransactionTax(
            id=f"tax-{transaction_id}",
            transaction_id=transaction_id,
            tax_code="TEST",
            tax_name="Test tax",
            rate=Decimal("1"),
            taxable_amount=Decimal("10.00"),
            tax_amount=Decimal("10.00"),
        )

    store = (
        FoundationReference(
            id=f"store-ref-{transaction_id}",
            category="Store",
            code=store_id,
            name=store_id,
            active=True,
            attributes={"area": area},
        )
        if area is not None
        else None
    )
    return transaction, line, tender, tax, store


@pytest.mark.parametrize("total", RAW_TOTALS, ids=[row["name"] for row in RAW_TOTALS])
def test_each_workbook_raw_total_selects_its_expected_amount_and_rejects_near_matches(total):
    """A matching $10 source counts once; one near-match per workbook restriction counts zero."""

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                candidates = [_make_candidate(total, 0)]
                candidates.extend(
                    _make_candidate(total, index, restriction)
                    for index, restriction in enumerate(total["restrictions"], start=1)
                )
                definition = AuditTotalDefinition(**total, revision=1, rollups=[])
                expected = (
                    Decimal("1")
                    if total["aggregation"] == "Count"
                    else Decimal("-10")
                    if total["name"] == "MCRISSUE"
                    else Decimal("10")
                )
                for index, (transaction, line, tender, tax, store) in enumerate(candidates):
                    if transaction.transaction_type == "Total":
                        db.add(
                            RegisterEvent(
                                id=transaction.id,
                                source_record_id=f"pos-total-{transaction.id}",
                                source_format="test",
                                store_id=transaction.store_id,
                                business_date=DAY,
                                register_id="001",
                                event_time=STAMP,
                                event_type=TOTAL,
                                transaction_number=str(index + 1),
                                details={
                                    "user_references": [
                                        {"field": 1, "value": transaction.transaction_subtype}
                                    ]
                                },
                                amount=transaction.signed_amount,
                                currency="USD",
                            )
                        )
                    else:
                        db.add(transaction)
                        for entity in (line, tender, tax):
                            if entity is not None:
                                db.add(entity)
                    if store is not None:
                        db.add(store)
                    await db.flush()
                    result = await calculate_store_day(db, transaction.store_id, DAY, [definition])
                    actual = result.configured_totals.get(definition.id, {}).get(None, Decimal("0"))
                    assert actual == (expected if index == 0 else Decimal("0"))
                    assert result.definition_counts[definition.id] == (1 if index == 0 else 0)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_every_combined_total_matches_an_independent_left_to_right_arithmetic_calculation():
    """All 67 combined rows are checked from distinct literal raw inputs."""
    raw = [row for row in ALL_TOTALS if row.calculation_basis == "Raw"]
    combined = [row for row in ALL_TOTALS if row.calculation_basis == "Combined"]
    actual = {row.id: {None: Decimal(index + 1)} for index, row in enumerate(raw)}
    expected = {row.id: Decimal(index + 1) for index, row in enumerate(raw)}
    by_id = {row.id: row for row in ALL_TOTALS}

    def independent_value(row: AuditTotalDefinition) -> Decimal:
        if row.id in expected:
            return expected[row.id]
        operands = [independent_value(by_id[identifier]) for identifier in row.combined_total_ids]
        operators = row.combined_total_operators or [row.combined_operator] * (len(operands) - 1)
        signs = operators if len(operators) == len(operands) else ["+", *operators]
        result = Decimal("0")
        for sign, operand in zip(signs, operands, strict=True):
            result += operand if sign == "+" else -operand
        expected[row.id] = result
        return result

    from apps.totals.combined import calculate_combined

    calculate_combined(ALL_TOTALS, actual)
    assert len(combined) == 67
    for row in combined:
        assert actual[row.id][None] == independent_value(row), row.name


@pytest.mark.parametrize(
    ("name", "lower", "upper"),
    [
        ("REMSLSBSI", 2000, 2999),
        ("REMSLSOUT", 3000, 3999),
        ("SLSCLBSI", 2000, 2999),
        ("SLSCLOUT", 3000, 3999),
        ("CRTSYSTPRE", 2000, 2999),
        ("POSTAGEXP", 3000, 3999),
    ],
)
def test_workbook_store_area_ranges_include_endpoints_and_exclude_adjacent_areas(
    name, lower, upper
):
    """Exercise both inclusive boundaries using otherwise matching source records."""

    async def run():
        total = next(row for row in RAW_TOTALS if row["name"] == name)
        definition = AuditTotalDefinition(**total, revision=1, rollups=[])
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for index, area in enumerate((lower - 1, lower, upper, upper + 1)):
                    transaction, line, tender, tax, store = _make_candidate(total, index)
                    store.attributes = {"area": area}
                    db.add_all(
                        entity for entity in (transaction, line, tender, tax, store) if entity
                    )
                    await db.flush()
                    result = await calculate_store_day(db, transaction.store_id, DAY, [definition])
                    expected = lower <= area <= upper
                    assert result.definition_counts[definition.id] == int(expected), (name, area)
                    assert result.configured_totals.get(definition.id, {}).get(
                        None, Decimal("0")
                    ) == (Decimal("10") if expected else Decimal("0")), (name, area)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_mcr_issue_excludes_zero_and_positive_tenders():
    """The workbook's strict negative-tender criterion excludes zero as well as positives."""

    async def run():
        total = next(row for row in RAW_TOTALS if row["name"] == "MCRISSUE")
        definition = AuditTotalDefinition(**total, revision=1, rollups=[])
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for index, amount in enumerate((Decimal("-0.01"), Decimal("0"), Decimal("0.01"))):
                    transaction, line, tender, tax, store = _make_candidate(total, index)
                    tender.amount = amount
                    db.add_all(
                        entity for entity in (transaction, line, tender, tax, store) if entity
                    )
                    await db.flush()
                    result = await calculate_store_day(db, transaction.store_id, DAY, [definition])
                    expected = amount < 0
                    assert result.definition_counts[definition.id] == int(expected)
                    assert result.configured_totals.get(definition.id, {}).get(
                        None, Decimal("0")
                    ) == (amount if expected else Decimal("0"))
        finally:
            await engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("name", "subtype", "unrelated_subtype"),
    [("CANCEL", "CANCEL", "ORPHAN"), ("ORPHAN", "ORPHAN", "CANCEL")],
)
def test_workbook_count_totals_filter_subtype_and_count_zero_and_signed_rows(
    name, subtype, unrelated_subtype
):
    """CANCEL/ORPHAN count qualifying rows, regardless of amount sign or zero value."""

    async def run():
        source_total = {
            **next(row for row in RAW_TOTALS if row["name"] == name),
            "active": True,
            "status": "Active",
        }
        total = {
            **source_total,
            "restrictions": [
                {
                    "realm": "Transaction",
                    "field": "transaction_subtype",
                    "operator": "eq",
                    "value": subtype,
                }
            ],
        }
        definition = AuditTotalDefinition(**total, revision=1, rollups=[])
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                for index, (row_subtype, amount) in enumerate(
                    (
                        (subtype, Decimal("-10.00")),
                        (subtype, Decimal("0.00")),
                        (subtype, Decimal("10.00")),
                        (unrelated_subtype, Decimal("100.00")),
                    )
                ):
                    transaction, _line, _tender, _tax, _store = _make_candidate(total, index)
                    transaction.store_id = "COUNT-STORE"
                    transaction.transaction_subtype = row_subtype
                    transaction.signed_amount = amount
                    db.add(transaction)
                await db.flush()

                result = await calculate_store_day(db, "COUNT-STORE", DAY, [definition])

                assert result.definition_counts[definition.id] == 3
                assert result.configured_totals[definition.id][None] == Decimal("3")
        finally:
            await engine.dispose()

    asyncio.run(run())
