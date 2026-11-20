import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.audit.models import AuditEvent
from apps.ingest.common import LINEAGE
from apps.ingest.service import ingest
from apps.store_days.duplicates import reopen_auto_resolved, resolve_duplicate_cases
from models import (
    Base,
    CanonicalTransaction,
    Case,
    SourceRecord,
    TransactionLine,
    TransactionTender,
)
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

DAY = "2026-10-01"
NOW = datetime(2026, 10, 1, 10, tzinfo=UTC)


def _order(key, minutes, reference, amount="20"):
    return SourceRecord(
        id=f"sr-{key}",
        source_system="Shopify",
        source_version="1",
        source_record_id=key,
        delivery_id="d",
        payload=b"{}",
        payload_hash=key,
        received_at=NOW + timedelta(minutes=minutes),
        source_event_time=NOW,
    ), CanonicalTransaction(
        id=f"tx-{key}",
        source_record_id=f"sr-{key}",
        business_date=DAY,
        transaction_date=NOW.date(),
        event_timestamp=NOW,
        processing_timestamp=NOW,
        settlement_date=NOW.date(),
        transaction_type="Order",
        source_lineage=LINEAGE["Shopify"],
        signed_amount=Decimal(amount),
        store_id="S1",
        channel_id="web",
        currency="USD",
        payment_reference=reference,
        detail_status="Balanced",
    )


def _order_detail_rows(transaction):
    """Give duplicate fixtures complete detail, as required for automatic exclusion."""
    return [
        TransactionLine(
            id=f"line-{transaction.id}",
            transaction_id=transaction.id,
            line_no=1,
            item_code="SKU-1",
            quantity=Decimal("1"),
            unit_price=transaction.signed_amount,
            gross_amount=transaction.signed_amount,
        ),
        TransactionTender(
            id=f"tender-{transaction.id}",
            transaction_id=transaction.id,
            tender_type="Card",
            amount=transaction.signed_amount,
        ),
    ]


def _pos_sale(record_id, amount="20", tender="Cash"):
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "store_id": "S1",
        "event_time": f"{DAY}T10:00:00Z",
        "business_date": DAY,
        "amount": amount,
        "register_id": "001",
        "transaction_number": "42",
        "tender_type": tender,
        "payment_reference": record_id,
        "lines": [{"item_code": "SKU-1", "quantity": "1", "unit_price": amount}],
        "tenders": [{"tender_type": tender, "amount": amount}],
    }


def _run_pos_copies(copy_amount="20", copy_tender="Cash"):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await ingest(
                    db,
                    "POS",
                    "pos-duplicates",
                    [
                        _pos_sale("pos-original"),
                        _pos_sale("pos-copy", copy_amount, copy_tender),
                    ],
                )
                db.add(
                    Case(
                        id="pos-case",
                        case_number="POS-C-1",
                        case_type="Duplicate Sales",
                        business_date=DAY,
                        store_id="S1",
                    )
                )
                db.add(
                    DBException(
                        id="pos-exception",
                        case_id="pos-case",
                        exception_type="DUPLICATE_SALES",
                        exception_family="Duplicate",
                        source_system="POS",
                        detection_origin="rule",
                        detection_rule_id="r",
                        exception_amount=Decimal("20"),
                        estimated_exposure=Decimal("20"),
                        severity="Low",
                        confidence="High",
                        close_impact="None",
                    )
                )
                db.add(
                    AuditEvent(
                        id="pos-created",
                        seq=1,
                        case_id="pos-case",
                        event_type="CASE_CREATED",
                        actor="x",
                        object_type="Case",
                        object_id="pos-case",
                        action_description="d",
                        after_state={"transaction_ids": []},
                    )
                )
                await db.commit()
                resolved = await resolve_duplicate_cases(db, "S1", DAY, "agent")
                await db.commit()
                copies = (
                    (
                        await db.execute(
                            select(CanonicalTransaction).where(
                                CanonicalTransaction.source_lineage == LINEAGE["POS"]
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                case = await db.get(Case, "pos-case")
                return resolved, case.investigation_status, sorted(t.disposition for t in copies)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _run(
    copy_reference,
    copy_amount="20",
    *,
    reopen=False,
    original_amount="20",
    extra_original=False,
):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                pairs = [
                    _order("first", 0, "ORD-1", original_amount),
                    _order("second", 5, copy_reference, copy_amount),
                ]
                if extra_original:
                    pairs.append(_order("third", 3, "ORD-1", original_amount))
                for record, tx in pairs:
                    db.add_all([record, tx, *_order_detail_rows(tx)])
                db.add(
                    Case(
                        id="c",
                        case_number="C-1",
                        case_type="Duplicate Sales",
                        business_date=DAY,
                        store_id="S1",
                    )
                )
                db.add(
                    DBException(
                        id="e",
                        case_id="c",
                        exception_type="SHOPIFY_DUPLICATE_ORDER",
                        exception_family="Duplicate",
                        source_system="Shopify",
                        detection_origin="rule",
                        detection_rule_id="r",
                        exception_amount=Decimal("20"),
                        estimated_exposure=Decimal("20"),
                        severity="Low",
                        confidence="High",
                        close_impact="None",
                    )
                )
                db.add(
                    AuditEvent(
                        id="a",
                        seq=1,
                        case_id="c",
                        event_type="CASE_CREATED",
                        actor="x",
                        object_type="Case",
                        object_id="c",
                        action_description="d",
                        after_state={"transaction_ids": ["tx-second"]},
                    )
                )
                await db.commit()
                resolved = await resolve_duplicate_cases(db, "S1", DAY, "agent")
                await db.commit()
                if reopen:
                    await reopen_auto_resolved(
                        db, await db.get(Case, "c"), "finance", "wrongly merged"
                    )
                    await db.commit()
                case = await db.get(Case, "c")
                copy = await db.get(CanonicalTransaction, "tx-second")
                return resolved, case.investigation_status, copy.disposition
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_exact_shopify_duplicate_order_is_resolved_by_the_agent():
    assert _run("ORD-1") == (1, "Auto-Resolved", "Duplicate")


def test_shopify_order_with_a_different_order_id_is_left_for_a_person():
    resolved, status, disposition = _run("ORD-2")
    assert resolved == 0 and status != "Auto-Resolved" and disposition != "Duplicate"


def test_shopify_order_with_same_id_but_different_amount_is_left_for_a_person():
    resolved, status, disposition = _run("ORD-1", copy_amount="21")
    assert resolved == 0 and status != "Auto-Resolved" and disposition != "Duplicate"


def test_shopify_order_with_same_id_but_different_original_amount_is_left_for_a_person():
    resolved, status, disposition = _run("ORD-1", original_amount="19")
    assert resolved == 0 and status != "Auto-Resolved" and disposition != "Duplicate"


def test_shopify_order_with_ambiguous_original_is_left_for_a_person():
    resolved, status, disposition = _run("ORD-1", extra_original=True)
    assert resolved == 0 and status != "Auto-Resolved" and disposition != "Duplicate"


@pytest.mark.parametrize(
    ("copy_amount", "copy_tender"),
    [("21", "Cash"), ("20", "Card")],
    ids=["different-amount", "different-tender"],
)
def test_pos_copy_with_same_register_number_but_changed_fingerprint_is_left_for_review(
    copy_amount, copy_tender
):
    resolved, status, dispositions = _run_pos_copies(copy_amount, copy_tender)
    assert resolved == 0 and status != "Auto-Resolved"
    assert "Duplicate" not in dispositions


def test_exact_pos_copy_is_resolved_by_the_agent():
    resolved, status, dispositions = _run_pos_copies()
    assert resolved == 1 and status == "Auto-Resolved"
    assert dispositions.count("Duplicate") == 1


def test_reopening_restores_the_excluded_sale_and_the_case():
    resolved, status, disposition = _run("ORD-1", reopen=True)
    assert resolved == 1 and status == "Pending" and disposition != "Duplicate"


def test_nothing_is_resolved_while_the_switch_is_off(monkeypatch):
    monkeypatch.setenv("NIMBUS_ACT_DUPLICATE", "0")
    assert _run("ORD-1")[0] == 0


def test_the_daily_cap_stops_the_agent(monkeypatch):
    monkeypatch.setenv("NIMBUS_ACT_DAILY_CAP", "0")
    assert _run("ORD-1")[0] == 0


def test_the_ontology_can_take_the_duplicate_class_off_act(monkeypatch):
    monkeypatch.setattr(
        "integrations.ontology.nimbus.agent_level",
        lambda code: "propose" if code == "SHOPIFY_DUPLICATE_ORDER" else "act",
    )
    assert _run("ORD-1")[0] == 0
