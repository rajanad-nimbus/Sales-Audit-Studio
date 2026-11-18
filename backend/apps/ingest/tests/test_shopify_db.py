"""DB-backed tests for Shopify ingestion, reconciliation and routes (in-memory SQLite)."""

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from apps.agents.agent_tools import EvidenceTools
from apps.agents.investigation_service import case_source_rows, evidence_for_requirement
from apps.cases.shopify_revision_review import shopify_revision_evidence
from apps.corrections.routes import AdjustmentBody, approve_adjustment, propose_adjustment
from apps.ingest import controls, reconciliation
from apps.ingest import service as ingest
from apps.ingest.shopify import routes as routes_shopify
from database import get_db
from fastapi import FastAPI, HTTPException
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    SourceRecord,
    TransactionAdjustment,
)
from models import (
    Exception as CaseException,
)
from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

_engines = []


def run(coro):
    async def with_cleanup():
        try:
            return await coro
        finally:
            while _engines:
                await _engines.pop().dispose()

    return asyncio.run(with_cleanup())


async def make_session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    _engines.append(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def order(i="1", amount="100.00", status="paid"):
    return {
        "source_record_id": f"SHOP-{i}",
        "record_type": "Order",
        "store_id": "S1",
        "event_time": "2024-01-15T10:00:00Z",
        "amount": amount,
        "currency": "USD",
        "payment_reference": i,
        "financial_status": status,
    }


def refund(rid, order_id="1", amount="40.00", day="2024-01-16"):
    return {
        "source_record_id": f"SHREF-{rid}",
        "record_type": "Refund",
        "store_id": "S1",
        "event_time": f"{day}T10:00:00Z",
        "amount": amount,
        "currency": "USD",
        "payment_reference": order_id,
        "order_id": order_id,
        "refund_id": rid,
    }


def test_financial_status_only_order_revision_is_preserved_for_review():
    async def go():
        Session = await make_session()
        async with Session() as db:
            first = await ingest.ingest(db, "Shopify", "created", [order(status="paid")])
            assert first["canonical_created"] == 1
            revised = await ingest.ingest(db, "Shopify", "cancelled", [order(status="voided")])
            assert revised["canonical_created"] == 0
            assert revised["quarantined"] == 1
            assert revised["revision_cases_created"] == 1
            canonical = (await db.execute(select(CanonicalTransaction))).scalar_one()
            assert canonical.signed_amount == 100
            records = (
                await db.execute(
                    select(SourceRecord).where(SourceRecord.source_record_id == "SHOP-1")
                )
            ).scalars().all()
            assert len(records) == 2
            revised_record = next(record for record in records if record.delivery_id == "cancelled")
            assert revised_record.status == "Quarantined"
            assert "different payload" in revised_record.quarantine_reason
            assert json.loads(revised_record.payload)["financial_status"] == "voided"
            case = (await db.execute(select(Case))).scalar_one()
            assert case.status == "Open"
            assert case.store_id == "S1"
            exception = (await db.execute(select(CaseException))).scalar_one()
            assert exception.exception_type == "SHOPIFY_ORDER_REVISION_REVIEW"
            assert exception.status == "Open"
            evidence = await shopify_revision_evidence(case.id, db, {"role": "finance"})
            assert len(evidence["revisions"]) == 1
            revision = evidence["revisions"][0]
            assert revision["original"]["financial_status"] == "paid"
            assert revision["revision"]["financial_status"] == "voided"
            assert revision["revision"]["source_record_id"] == revised_record.id
            evidence_tools = EvidenceTools(db, case)
            agent_evidence = await evidence_tools.call("list_shopify_order_revisions", {})
            assert len(agent_evidence["revisions"]) == 1
            assert revised_record.id in evidence_tools.seen_ids
            assert "customer_id" not in str(agent_evidence)
            assert "authorization" not in str(agent_evidence)
            source_rows = await case_source_rows(db, case, ["Shopify order revision"])
            linked_evidence = evidence_for_requirement("Shopify order revision", source_rows)
            assert [row["source_record_id"] for row in linked_evidence] == [revised_record.id]

    run(go())


def test_multiple_shopify_revisions_group_under_one_open_review_case():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "created", [order(status="paid")])
            first_revision = await ingest.ingest(
                db,
                "Shopify",
                "revised-1",
                [order(amount="120.00", status="paid")],
            )
            second_revision = await ingest.ingest(
                db,
                "Shopify",
                "revised-2",
                [order(amount="90.00", status="partially_refunded")],
            )
            retry = await ingest.ingest(
                db,
                "Shopify",
                "retry",
                [order(amount="90.00", status="partially_refunded")],
            )
            assert first_revision["revision_cases_created"] == 1
            assert second_revision["revision_cases_created"] == 0
            assert second_revision["canonical_created"] == 0
            assert retry["duplicates_skipped"] == 1
            assert retry["revision_cases_created"] == 0
            transactions = (await db.execute(select(CanonicalTransaction))).scalars().all()
            assert len(transactions) == 1
            cases = (await db.execute(select(Case))).scalars().all()
            assert len(cases) == 1
            assert cases[0].total_exception_amount == 30
            exceptions = (await db.execute(select(CaseException))).scalars().all()
            assert len(exceptions) == 2
            evidence = await shopify_revision_evidence(
                cases[0].id, db, {"role": "finance"}
            )
            assert len(evidence["revisions"]) == 2

    run(go())


def test_governed_correction_keeps_exact_shopify_revision_source_link():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "created", [order(status="paid")])
            await ingest.ingest(
                db,
                "Shopify",
                "revised",
                [order(amount="90.00", status="partially_refunded")],
            )
            transaction = (await db.execute(select(CanonicalTransaction))).scalar_one()
            sources = (
                await db.execute(
                    select(SourceRecord).where(SourceRecord.source_record_id == "SHOP-1")
                )
            ).scalars().all()
            original = next(row for row in sources if row.status != "Quarantined")
            revision = next(row for row in sources if row.status == "Quarantined")

            result = await propose_adjustment(
                AdjustmentBody(
                    transaction_id=transaction.id,
                    source_record_id=revision.id,
                    adjustment_type="Amount",
                    proposed_values={"corrected_amount": "90.00"},
                    rationale="Finance approved the revised Shopify order snapshot.",
                ),
                db,
                {"user": "finance@example.test", "role": "finance"},
            )
            adjustment = (await db.execute(select(TransactionAdjustment))).scalar_one()
            assert result["source_record_id"] == revision.id
            assert adjustment.source_record_id == revision.id
            proposal_event = (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.object_id == adjustment.id,
                        AuditEvent.event_type == "TRANSACTION_ADJUSTMENT_PROPOSED",
                    )
                )
            ).scalar_one()
            assert proposal_event.after_state["transaction_id"] == transaction.id
            assert proposal_event.after_state["source_record_id"] == revision.id

            approved = await approve_adjustment(
                adjustment.id,
                db,
                {"user": "second-finance@example.test", "role": "finance"},
            )
            assert approved["status"] == "Approved"
            approval_event = (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.object_id == adjustment.id,
                        AuditEvent.event_type == "TRANSACTION_ADJUSTMENT_APPROVED",
                    )
                )
            ).scalar_one()
            assert approval_event.after_state["source_record_id"] == revision.id

            with pytest.raises(HTTPException, match="quarantined Shopify revision"):
                await propose_adjustment(
                    AdjustmentBody(
                        transaction_id=transaction.id,
                        source_record_id=original.id,
                        adjustment_type="Amount",
                        proposed_values={"corrected_amount": "80.00"},
                        rationale="This is not a quarantined revision source.",
                    ),
                    db,
                    {"user": "finance@example.test", "role": "finance"},
                )
            assert (await db.execute(select(TransactionAdjustment))).scalars().all() == [
                adjustment
            ]

    run(go())


def test_manual_sync_request_cannot_override_configured_store_identity():
    with pytest.raises(ValidationError, match="store_id"):
        routes_shopify.ShopifySyncRequest(store_id="ANOTHER-STORE")


@pytest.mark.parametrize(
    ("start", "end", "error"),
    [
        ("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z", "must be before"),
        ("2026-01-01T00:00:00", "2026-01-02T00:00:00Z", "must include a timezone"),
        ("2026-01-01T00:00:00Z", "2026-04-02T00:00:00Z", "cannot exceed 90 days"),
    ],
)
def test_manual_sync_rejects_invalid_date_ranges(start, end, error):
    with pytest.raises(ValidationError, match=error):
        routes_shopify.ShopifySyncRequest(created_at_min=start, created_at_max=end)


def test_manual_sync_accepts_exactly_ninety_days():
    request = routes_shopify.ShopifySyncRequest(
        created_at_min="2026-01-01T00:00:00Z",
        created_at_max="2026-04-01T00:00:00Z",
    )
    assert request.created_at_max - request.created_at_min == timedelta(days=90)


def test_manual_sync_fetches_and_stamps_configured_store(monkeypatch):
    class FakeDb:
        async def scalar(self, *_args, **_kwargs):
            return None

        def add(self, _row):
            pass

        async def commit(self):
            pass

    seen = {}

    async def fetch(store_id, **_kwargs):
        seen["store_id"] = store_id
        return {"Shopify": []}

    async def ingest_records(_db, _source, _delivery_id, records):
        seen["record_store_ids"] = [record["store_id"] for record in records]
        return {"received": 0, "archived": 0, "quarantined": 0, "canonical_created": 0}

    async def allowed(*_args, **_kwargs):
        return None

    monkeypatch.setenv("SHOPIFY_STORE_ID", "CONFIGURED-STORE")
    monkeypatch.setattr(routes_shopify.shopify_adapter, "fetch_shopify_feed", fetch)
    monkeypatch.setattr(routes_shopify.ingest, "ingest", ingest_records)
    monkeypatch.setattr(routes_shopify.source_settings, "require_allowed", allowed)
    monkeypatch.setattr(
        routes_shopify.source_settings,
        "lock_source_settings",
        lambda *_args, **_kwargs: asyncio.sleep(0, result=None),
    )

    result = asyncio.run(
        routes_shopify.sync_shopify(
            routes_shopify.ShopifySyncRequest(), FakeDb(), {"user": "finance"}
        )
    )
    assert result.status == "success"
    assert seen == {"store_id": "CONFIGURED-STORE", "record_store_ids": []}


def test_manual_sync_rechecks_source_settings_before_ingest(monkeypatch):
    class FakeDb:
        pass

    async def fetch(*_args, **_kwargs):
        return {"Shopify": []}

    async def allowed(*_args, **_kwargs):
        return None

    async def disabled_during_fetch(*_args, **_kwargs):
        return object()

    ingested = False

    async def ingest_records(*_args, **_kwargs):
        nonlocal ingested
        ingested = True
        return {}

    monkeypatch.setattr(routes_shopify.shopify_adapter, "fetch_shopify_feed", fetch)
    monkeypatch.setattr(routes_shopify.source_settings, "require_allowed", allowed)
    monkeypatch.setattr(
        routes_shopify.source_settings, "lock_source_settings", disabled_during_fetch
    )
    monkeypatch.setattr(
        routes_shopify.source_settings, "effective", lambda *_args: {"enabled": False}
    )
    monkeypatch.setattr(routes_shopify.ingest, "ingest", ingest_records)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            routes_shopify.sync_shopify(
                routes_shopify.ShopifySyncRequest(), FakeDb(), {"user": "finance"}
            )
        )

    assert error.value.status_code == 409
    assert "switched off" in error.value.detail
    assert not ingested


def test_manual_sync_does_not_return_database_exception_details(monkeypatch):
    secret = "private-record-value"

    class FakeDb:
        def __init__(self):
            self.rolled_back = False

        async def rollback(self):
            self.rolled_back = True

    async def fetch(*_args, **_kwargs):
        return {"Shopify": []}

    async def reject_ingest(*_args, **_kwargs):
        raise IntegrityError(
            "insert", {"payload": secret}, Exception(f"constraint rejected {secret}")
        )

    async def allowed(*_args, **_kwargs):
        return None

    monkeypatch.setattr(routes_shopify.shopify_adapter, "fetch_shopify_feed", fetch)
    monkeypatch.setattr(routes_shopify.ingest, "ingest", reject_ingest)
    monkeypatch.setattr(routes_shopify.source_settings, "require_allowed", allowed)
    monkeypatch.setattr(
        routes_shopify.source_settings,
        "lock_source_settings",
        lambda *_args, **_kwargs: asyncio.sleep(0, result=None),
    )
    db = FakeDb()

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            routes_shopify.sync_shopify(
                routes_shopify.ShopifySyncRequest(), db, {"user": "finance"}
            )
        )

    assert error.value.status_code == 500
    assert secret not in error.value.detail
    assert "database rejected" in error.value.detail
    assert db.rolled_back


async def case_types(db, date=None):
    await reconciliation.reconcile(db, date)
    await db.commit()
    return sorted((await db.execute(select(Case.case_type))).scalars().all())


def test_resync_with_changed_financial_status_is_quarantined_for_review():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d1", [order(status="paid")])
            stats = await ingest.ingest(db, "Shopify", "d2", [order(status="refunded")])
            assert stats["duplicates_skipped"] == 0 and stats["quarantined"] == 1
            stats = await ingest.ingest(db, "Shopify", "d3", [order(amount="999.00")])
            assert stats["quarantined"] == 1

    run(go())


def test_partial_refund_flagged():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d", [order(), refund("r1", amount="40.00")])
            assert await case_types(db) == ["Shopify Partial Refund"]

    run(go())


def test_multiple_refunds_are_summed_to_full_and_match():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db,
                "Shopify",
                "d",
                [order(), refund("r1", amount="40.00"), refund("r2", amount="60.00")],
            )
            assert await case_types(db) == []

    run(go())


def test_large_refund_history_is_summed_across_bounded_pages(monkeypatch):
    monkeypatch.setattr(controls, "SETTLEMENT_QUERY_PAGE_SIZE", 17)

    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db,
                "Shopify",
                "large-refunds",
                [
                    order(amount="10.01"),
                    *(refund(f"r{index}", amount="0.01") for index in range(1001)),
                ],
            )
            assert await case_types(db) == []

    run(go())


def test_refund_reconciliation_batches_order_and_history_queries():
    async def go():
        Session = await make_session()
        async with Session() as db:
            records = []
            for index in range(12):
                reference = f"ORDER-{index}"
                records.extend(
                    (
                        order(i=reference, amount="1.00"),
                        refund(f"refund-{index}", order_id=reference, amount="1.00"),
                    )
                )
            await ingest.ingest(db, "Shopify", "many-orders", records)
            transactions = (
                (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.reconciliation_status == "Unmatched"
                        )
                    )
                )
                .scalars()
                .all()
            )

            statements = []

            def count_transaction_queries(
                _connection, _cursor, statement, _parameters, _context, _executemany
            ):
                if "from canonical_transactions" in statement.lower():
                    statements.append(statement)

            event.listen(
                _engines[-1].sync_engine, "before_cursor_execute", count_transaction_queries
            )
            findings = []
            try:
                await reconciliation.reconcile_shopify(
                    db, transactions, lambda *finding: findings.append(finding)
                )
            finally:
                event.remove(
                    _engines[-1].sync_engine, "before_cursor_execute", count_transaction_queries
                )

            assert findings == []
            assert all(row.reconciliation_status == "Matched" for row in transactions)
            assert len(statements) <= 6

    run(go())


def test_refund_reconciliation_chooses_earliest_order_by_event_time_not_id():
    async def go():
        Session = await make_session()
        async with Session() as db:
            early = datetime(2024, 1, 15, 10, tzinfo=UTC)
            late = datetime(2024, 1, 15, 11, tzinfo=UTC)
            shared = {
                "business_date": "2024-01-15",
                "transaction_date": early,
                "processing_timestamp": late,
                "settlement_date": "2024-01-15",
                "transaction_type": "Order",
                "source_lineage": "shopify-map-v1",
                "currency": "USD",
                "store_id": "S1",
                "channel_id": "online",
                "payment_reference": "order-1",
                "reconciliation_status": "Unmatched",
                "disposition": "Open",
            }
            earliest_order = CanonicalTransaction(
                id="z-earliest",
                event_timestamp=early,
                signed_amount=100,
                **shared,
            )
            later_order = CanonicalTransaction(
                id="a-later",
                event_timestamp=late,
                signed_amount=200,
                **shared,
            )
            refund_row = CanonicalTransaction(
                id="refund",
                business_date="2024-01-16",
                transaction_date=late,
                event_timestamp=late,
                processing_timestamp=late,
                settlement_date="2024-01-16",
                transaction_type="Refund",
                source_lineage="shopify-map-v1",
                currency="USD",
                signed_amount=-100,
                store_id="S1",
                channel_id="online",
                payment_reference="order-1",
                reconciliation_status="Unmatched",
                disposition="Open",
            )
            db.add_all([earliest_order, later_order, refund_row])
            await db.commit()

            findings = []
            await reconciliation.reconcile_shopify(
                db, [refund_row], lambda *finding: findings.append(finding)
            )

            assert findings == []
            assert earliest_order.reconciliation_status == "Matched"
            assert refund_row.reconciliation_status == "Matched"
            assert later_order.reconciliation_status == "Unmatched"

    run(go())


def test_overage_and_unmatched_refund():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db,
                "Shopify",
                "d",
                [
                    order(),
                    refund("r1", amount="120.00"),
                    refund("r2", order_id="404", amount="5.00"),
                ],
            )
            assert await case_types(db) == ["Shopify Overage Refund", "Shopify Unmatched Refund"]

    run(go())


def test_refund_matches_order_from_earlier_business_date():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d1", [order()])
            await reconciliation.reconcile(db, "2024-01-15")
            await db.commit()
            await ingest.ingest(
                db, "Shopify", "d2", [refund("r1", amount="100.00", day="2024-01-17")]
            )
            assert await case_types(db, "2024-01-17") == []

    run(go())


def test_later_refund_includes_earlier_refund_amount():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d1", [order(), refund("r1", amount="40.00")])
            assert await case_types(db, "2024-01-16") == ["Shopify Partial Refund"]
            await ingest.ingest(
                db, "Shopify", "d2", [refund("r2", amount="60.00", day="2024-01-17")]
            )
            await reconciliation.reconcile(db, "2024-01-17")
            await db.commit()
            rows = (
                (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.business_date == "2024-01-17"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert [row.reconciliation_status for row in rows] == ["Matched"]
            assert await case_types(db) == ["Shopify Partial Refund"]

    run(go())


def test_late_refund_does_not_overwrite_manually_matched_order():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d1", [order()])
            order_row = (await db.execute(select(CanonicalTransaction))).scalar_one()
            order_row.reconciliation_status, order_row.disposition = "Manually Matched", "Closed"
            await db.commit()
            await ingest.ingest(
                db, "Shopify", "d2", [refund("r1", amount="100.00", day="2024-01-17")]
            )
            assert await case_types(db, "2024-01-17") == ["Shopify Refund Requires Manual Review"]
            await db.refresh(order_row)
            assert (order_row.reconciliation_status, order_row.disposition) == (
                "Manually Matched",
                "Closed",
            )

    run(go())


def test_paid_order_ignores_other_store_or_currency_refunds_with_same_reference():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db,
                "Shopify",
                "delivery",
                [
                    order(),
                    {**refund("other-store"), "store_id": "S2"},
                    {**refund("other-currency"), "currency": "EUR"},
                ],
            )
            await reconciliation.reconcile(db, "2024-01-15")
            order_row = (
                await db.execute(
                    select(CanonicalTransaction).where(
                        CanonicalTransaction.transaction_type == "Order"
                    )
                )
            ).scalar_one()
            assert order_row.reconciliation_status == "Matched"

    run(go())


def test_manual_refund_without_reference_does_not_match_unrelated_order():
    async def go():
        Session = await make_session()
        async with Session() as db:
            from apps.corrections.routes import approve_adjustment
            from models import TransactionAdjustment

            for identifier, kind in (("order", "Order"), ("refund", "Refund")):
                db.add(
                    TransactionAdjustment(
                        id=identifier,
                        adjustment_type="MissingTransaction",
                        status="Proposed",
                        proposed_values={
                            "business_date": "2024-01-15",
                            "store_id": "S1",
                            "amount": "10",
                            "transaction_type": kind,
                            "source_system": "Shopify",
                        },
                        rationale="test",
                        proposed_by="analyst",
                    )
                )
            await db.commit()
            await approve_adjustment("order", db, {"user": "finance"})
            await approve_adjustment("refund", db, {"user": "finance"})
            assert await case_types(db, "2024-01-15") == ["Shopify Unmatched Refund"]
            rows = (await db.execute(select(CanonicalTransaction))).scalars().all()
            assert (
                next(row for row in rows if row.transaction_type == "Order").reconciliation_status
                == "Unmatched"
            )
            assert (
                next(row for row in rows if row.transaction_type == "Refund").reconciliation_status
                == "Exception"
            )

    run(go())


def webhook_client(Session):
    app = FastAPI()
    app.include_router(routes_shopify.router)

    async def get_test_db():
        async with Session() as db:
            yield db

    app.dependency_overrides[get_db] = get_test_db
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_webhook_signature_and_ingest(monkeypatch):
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "s3cret")
    body = json.dumps(
        {
            "id": 77,
            "created_at": "2024-01-15T10:00:00Z",
            "total_price": "10.00",
            "currency": "USD",
            "financial_status": "paid",
        }
    ).encode()
    sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()
    cancelled_body = json.dumps(
        {
            "id": 77,
            "created_at": "2024-01-15T10:00:00Z",
            "updated_at": "2024-01-16T10:00:00Z",
            "cancelled_at": "2024-01-16T10:00:00Z",
            "cancel_reason": "customer",
            "total_price": "10.00",
            "currency": "USD",
            "financial_status": "voided",
        }
    ).encode()
    cancelled_sig = base64.b64encode(
        hmac.new(b"s3cret", cancelled_body, hashlib.sha256).digest()
    ).decode()

    lock_calls = []
    original_lock = routes_shopify.source_settings.lock_source_settings

    async def observe_source_lock(db, source, *, shared=False):
        lock_calls.append((source, shared))
        return await original_lock(db, source, shared=shared)

    monkeypatch.setattr(routes_shopify.source_settings, "lock_source_settings", observe_source_lock)

    async def go():
        Session = await make_session()
        async with webhook_client(Session) as c:
            url = "/api/ingest/shopify/webhook"
            bad = await c.post(
                url,
                content=body,
                headers={"X-Shopify-Hmac-SHA256": "nope", "X-Shopify-Topic": "orders/create"},
            )
            assert bad.status_code == 401
            ok = await c.post(
                url,
                content=body,
                headers={"X-Shopify-Hmac-SHA256": sig, "X-Shopify-Topic": "orders/create"},
            )
            assert ok.status_code == 200 and ok.json()["canonical_created"] == 1
            replay = await c.post(
                url,
                content=body,
                headers={"X-Shopify-Hmac-SHA256": sig, "X-Shopify-Topic": "orders/create"},
            )
            assert replay.status_code == 200 and replay.json()["canonical_created"] == 0
            cancelled = await c.post(
                url,
                content=cancelled_body,
                headers={
                    "X-Shopify-Hmac-SHA256": cancelled_sig,
                    "X-Shopify-Topic": "orders/cancelled",
                },
            )
            assert cancelled.status_code == 200 and cancelled.json()["quarantined"] == 1
            assert cancelled.json()["canonical_created"] == 0
            ign = await c.post(
                url,
                content=body,
                headers={"X-Shopify-Hmac-SHA256": sig, "X-Shopify-Topic": "products/update"},
            )
            assert ign.json()["status"] == "ignored"
        assert lock_calls == [("Shopify", True)] * 4
        async with Session() as db:
            rows = (await db.execute(select(SourceRecord))).scalars().all()
            assert len(rows) == 2
            assert all(row.delivery_id.startswith("SHOPIFY-WH-") for row in rows)
            cancelled_row = next(row for row in rows if row.status == "Quarantined")
            assert json.loads(cancelled_row.payload)["cancelled_at"] == "2024-01-16T10:00:00Z"

    run(go())


def test_webhook_rejects_signed_non_object_json(monkeypatch):
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "s3cret")
    body = b"[]"
    sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()

    async def go():
        Session = await make_session()
        async with webhook_client(Session) as client:
            response = await client.post(
                "/api/ingest/shopify/webhook",
                content=body,
                headers={"X-Shopify-Hmac-SHA256": sig, "X-Shopify-Topic": "orders/create"},
            )
            assert response.status_code == 400
            assert response.json()["detail"] == "Webhook payload must be a JSON object"

    run(go())


def test_webhook_preserves_shopify_delivery_id_within_column_limit(monkeypatch):
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "s3cret")
    delivery_id = "shopify-delivery-" + "x" * 80
    body = json.dumps(
        {
            "id": 78,
            "created_at": "2024-01-15T10:00:00Z",
            "total_price": "10.00",
            "currency": "USD",
            "financial_status": "paid",
        }
    ).encode()
    sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()

    async def go():
        Session = await make_session()
        async with webhook_client(Session) as client:
            response = await client.post(
                "/api/ingest/shopify/webhook",
                content=body,
                headers={
                    "X-Shopify-Hmac-SHA256": sig,
                    "X-Shopify-Topic": "orders/create",
                    "X-Shopify-Webhook-Id": delivery_id,
                },
            )
            assert response.status_code == 200
        async with Session() as db:
            row = (await db.execute(select(SourceRecord))).scalar_one()
            assert row.delivery_id == delivery_id

    run(go())


def test_webhook_hashes_shopify_delivery_id_over_column_limit(monkeypatch):
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "s3cret")
    delivery_id = "x" * 256
    expected_id = f"SHOPIFY-WH-ID-{hashlib.sha256(delivery_id.encode()).hexdigest()}"
    body = json.dumps(
        {
            "id": 79,
            "created_at": "2024-01-15T10:00:00Z",
            "total_price": "10.00",
            "currency": "USD",
            "financial_status": "paid",
        }
    ).encode()
    sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()

    async def go():
        Session = await make_session()
        async with webhook_client(Session) as client:
            headers = {
                "X-Shopify-Hmac-SHA256": sig,
                "X-Shopify-Topic": "orders/create",
                "X-Shopify-Webhook-Id": delivery_id,
            }
            response = await client.post(
                "/api/ingest/shopify/webhook", content=body, headers=headers
            )
            assert response.status_code == 200
            replay = await client.post("/api/ingest/shopify/webhook", content=body, headers=headers)
            assert replay.status_code == 200 and replay.json()["canonical_created"] == 0
        async with Session() as db:
            row = (await db.execute(select(SourceRecord))).scalar_one()
            assert row.delivery_id == expected_id

    run(go())


def test_webhook_rejects_request_body_over_limit(monkeypatch):
    monkeypatch.setattr(routes_shopify, "MAX_DELIVERY_BYTES", 4)

    async def go():
        Session = await make_session()
        async with webhook_client(Session) as client:
            response = await client.post(
                "/api/ingest/shopify/webhook",
                content=b"12345",
                headers={"X-Shopify-Hmac-SHA256": "unused", "X-Shopify-Topic": "orders/create"},
            )
            assert response.status_code == 413

    run(go())


def test_paid_order_without_refund_is_closed_but_pending_stays_open():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db, "Shopify", "d", [order("1", status="paid"), order("2", status="pending")]
            )
            assert await case_types(db) == []
            from models import CanonicalTransaction as T

            rows = {
                t.payment_reference: t.reconciliation_status
                for t in (await db.execute(select(T))).scalars().all()
            }
            assert rows == {"1": "Matched", "2": "Unmatched"}

    run(go())


def test_paid_order_closure_batches_large_source_record_lookup():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(
                db, "Shopify", "large-delivery", [order(str(index)) for index in range(1001)]
            )
            rows = (
                (
                    await db.execute(
                        select(CanonicalTransaction).where(
                            CanonicalTransaction.transaction_type == "Order"
                        )
                    )
                )
                .scalars()
                .all()
            )
            await reconciliation.close_paid_orders(db, rows)
            assert len(rows) == 1001
            assert all(
                (row.reconciliation_status, row.disposition) == ("Matched", "Closed")
                for row in rows
            )

    run(go())


def test_refund_after_closed_order_reopens_it_as_exception():
    async def go():
        Session = await make_session()
        async with Session() as db:
            await ingest.ingest(db, "Shopify", "d1", [order()])
            await reconciliation.reconcile(db, "2024-01-15")
            await db.commit()
            await ingest.ingest(db, "Shopify", "d2", [refund("r1", amount="40.00")])
            assert await case_types(db, "2024-01-16") == ["Shopify Partial Refund"]

    run(go())


def test_audit_object_ids_fit_column(monkeypatch):
    """audit_events.object_id is String(36); SQLite won't enforce it, so check explicitly."""
    from models import AuditEvent

    async def go():
        Session = await make_session()
        async with Session() as db:
            routes_shopify.audit(
                db, "X", None, "ShopifySync", "SHOPIFY-20240115T101500Z-ab12cd", "d"
            )
            await db.commit()

    run(go())
    assert len("SHOPIFY-20240115T101500Z-ab12cd") <= AuditEvent.__table__.c.object_id.type.length
