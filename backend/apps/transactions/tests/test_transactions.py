"""Transaction browsing: filters, status spread, raw source record and case links."""

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.transactions import routes as rt
from fastapi import HTTPException
from models import (
    AuditEvent,
    Base,
    CanonicalTransaction,
    Case,
    SourceRecord,
    StoreDay,
    TransactionAdjustment,
    TransactionTender,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

NOW = datetime.now(UTC)
USER = {"user": "x", "role": "finance"}


def test_payload_preview_is_bounded_before_json_formatting_and_has_stable_shape():
    empty = rt.decode_payload(None)
    oversized = rt.decode_payload(b'{"value":"' + b"x" * (rt.MAX_PAYLOAD_CHARS * 3) + b'"}')
    small_json = rt.decode_payload(b'{"k":1}')

    assert empty == {"text": None, "truncated": False}
    assert set(oversized) == set(small_json) == {"text", "truncated"}
    assert oversized["truncated"] and len(oversized["text"]) <= rt.MAX_PAYLOAD_CHARS
    assert small_json == {"text": '{\n  "k": 1\n}', "truncated": False}


async def seed(extra_settlement_links=0):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as db:

        def make(
            tid,
            source,
            store,
            bdate,
            typ,
            amount,
            status,
            pay=None,
            tender="Card",
            payload=b'{"k": 1}',
            settlement=None,
        ):
            sr = SourceRecord(
                id="sr-" + tid,
                source_system=source,
                source_version="1",
                source_record_id="SRC-" + tid,
                delivery_id="D1",
                payload=payload,
                payload_hash="h" + tid,
                received_at=NOW,
                source_event_time=NOW,
            )
            tx = CanonicalTransaction(
                id=tid,
                business_date=bdate,
                transaction_date=NOW,
                event_timestamp=NOW,
                processing_timestamp=NOW,
                settlement_date=bdate,
                transaction_type=typ,
                source_lineage=source.lower(),
                signed_amount=Decimal(amount),
                store_id=store,
                channel_id="c",
                tender_type=tender,
                payment_reference=pay,
                settlement_reference=settlement,
                reconciliation_status=status,
                source_record_id=sr.id,
            )
            db.add_all([sr, tx])

        make(
            "t1",
            "POS",
            "S1",
            "2026-10-01",
            "Sale",
            "100.00",
            "Matched",
            pay="PAY-1",
            settlement="SET-1",
        )
        make("t2", "Processor", "S1", "2026-10-01", "Sale", "100.00", "Matched", pay="PAY-1")
        make(
            "t3",
            "POS",
            "S1",
            "2026-10-02",
            "Sale",
            "40.00",
            "Exception",
            pay="PAY-9",
            payload=b"not json",
        )
        make("t4", "Bank", "S2", "2026-10-02", "Deposit", "-25.50", "Matched", tender="Cash")
        db.add_all(
            [
                TransactionTender(
                    id="t1-card", transaction_id="t1", tender_type="Card", amount=Decimal("70.00")
                ),
                TransactionTender(
                    id="t1-cash", transaction_id="t1", tender_type="Cash", amount=Decimal("30.00")
                ),
            ]
        )
        for index in range(extra_settlement_links):
            make(
                f"settlement-{index:02d}",
                "Processor",
                "S1",
                "2026-10-01",
                "Capture",
                "10.00",
                "Unmatched",
                pay=f"OTHER-{index:02d}",
                settlement="SET-1",
            )
        db.add(
            Case(
                id="c-cause",
                case_number="CASE-C",
                case_type="x",
                business_date="2026-10-02",
                store_id="S1",
            )
        )
        db.add(
            Case(
                id="c-ctx",
                case_number="CASE-X",
                case_type="y",
                business_date="2026-10-02",
                store_id="S1",
            )
        )
        await db.flush()
        db.add(
            AuditEvent(
                id=str(uuid.uuid4()),
                event_type="CASE_CREATED",
                actor="sys",
                object_type="Case",
                object_id="c-cause",
                case_id="c-cause",
                action_description="x",
                after_state={"transaction_ids": ["t3"]},
            )
        )
        db.add(
            TransactionAdjustment(
                id="a1",
                transaction_id="t3",
                adjustment_type="Amount",
                proposed_values={},
                rationale="r",
                proposed_by="p",
            )
        )
        await db.commit()
    return Session


def run(c):
    return asyncio.run(c)


def ids(out):
    return [i["id"] for i in out["items"]]


def test_filters_search_sort_and_status_spread():
    async def go():
        Session = await seed()
        async with Session() as db:
            allrows = await rt.list_transactions(db=db, _=USER)
            assert allrows["total"] == 4 and allrows["by_status"] == {"Matched": 3, "Exception": 1}
            assert allrows["net_amount"] == "214.50"
            case_counts = {item["id"]: item["open_case_count"] for item in allrows["items"]}
            assert case_counts == {"t1": 0, "t2": 0, "t3": 1, "t4": 0}
            tender_types = {item["id"]: item["tender_types"] for item in allrows["items"]}
            assert tender_types["t1"] == ["Card", "Cash"]
            assert tender_types["t2"] == ["Card"]  # legacy transactions use their canonical type
            cash_tender_rows = await rt.list_transactions(tender_type="Cash", db=db, _=USER)
            assert set(ids(cash_tender_rows)) == {"t1", "t4"}
            assert ids(
                await rt.list_transactions(store_id="S1", source_system="POS", db=db, _=USER)
            ) == ["t3", "t1"] or set(
                ids(await rt.list_transactions(store_id="S1", source_system="POS", db=db, _=USER))
            ) == {"t1", "t3"}
            by_status = await rt.list_transactions(status="Exception", db=db, _=USER)
            assert ids(by_status) == ["t3"]
            assert by_status["by_status"] == {
                "Matched": 3,
                "Exception": 1,
            }  # the tiles keep showing the whole spread
            assert ids(await rt.list_transactions(q="PAY-1", db=db, _=USER)) and set(
                ids(await rt.list_transactions(q="PAY-1", db=db, _=USER))
            ) == {"t1", "t2"}
            assert ids(await rt.list_transactions(q="SRC-t4", db=db, _=USER)) == [
                "t4"
            ]  # matches the source record id too
            assert ids(await rt.list_transactions(q="%", db=db, _=USER)) == []
            assert ids(await rt.list_transactions(q="_", db=db, _=USER)) == []
            assert set(
                ids(
                    await rt.list_transactions(
                        date_from="2026-10-02", date_to="2026-10-02", db=db, _=USER
                    )
                )
            ) == {"t3", "t4"}
            assert (
                ids(await rt.list_transactions(sort="amount", dir="asc", db=db, _=USER))[0] == "t4"
            )
            paged = await rt.list_transactions(page=2, page_size=3, db=db, _=USER)
            assert paged["pages"] == 2 and len(paged["items"]) == 1

    run(go())


def test_transaction_list_counts_only_open_causally_linked_cases():
    async def go():
        Session = await seed()
        async with Session() as db:
            db.add(
                Case(
                    id="c-closed",
                    case_number="CASE-CLOSED",
                    case_type="x",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Closed",
                )
            )
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="CASE_CREATED",
                    actor="sys",
                    object_type="Case",
                    object_id="c-closed",
                    case_id="c-closed",
                    action_description="closed audit case",
                    after_state={"transaction_ids": ["t1"]},
                )
            )
            await db.commit()
            rows = await rt.list_transactions(db=db, _=USER)
            case_counts = {item["id"]: item["open_case_count"] for item in rows["items"]}
            assert case_counts == {"t1": 0, "t2": 0, "t3": 1, "t4": 0}
            open_cases = await rt.list_transactions(audit_case="open", db=db, _=USER)
            no_open_cases = await rt.list_transactions(audit_case="none", db=db, _=USER)
            assert ids(open_cases) == ["t3"]
            assert open_cases["by_status"] == {"Exception": 1}
            assert set(ids(no_open_cases)) == {"t1", "t2", "t4"}

    run(go())


def test_matching_csv_uses_filters_and_enforces_store_scope_without_page_truncation():
    async def go():
        Session = await seed()
        async with Session() as db:
            response = await rt.list_transactions(
                store_id="S1",
                status="Exception",
                date_from="2026-10-02",
                date_to="2026-10-02",
                audit_case="open",
                format="csv",
                db=db,
                _={"user": "auditor", "role": "analyst", "store_scoped": True, "stores": ["S1"]},
            )
            csv = response.body.decode()
            assert response.headers["content-type"].startswith("text/csv")
            assert (
                response.headers["content-disposition"] == "attachment; filename=transactions.csv"
            )
            assert response.headers["x-report-truncated"] == "false"
            assert csv.splitlines()[0].startswith("business_date,store_id,")
            assert len(csv.splitlines()) == 2
            exported = csv.splitlines()[1].split(",")
            assert exported[1] == "S1" and exported[-1] == "PAY-9"
            assert "S2" not in csv and "t4" not in csv

    run(go())


def test_facets_lists_what_exists():
    async def go():
        Session = await seed()
        async with Session() as db:
            f = await rt.facets(db=db, _=USER)
            assert f["stores"] == ["S1", "S2"] and f["sources"] == ["Bank", "POS", "Processor"]
            assert f["types"] == ["Deposit", "Sale"] and f["tenders"] == ["Card", "Cash"]
            assert (
                f["statuses"] == ["Exception", "Matched"]
                and f["date_min"] == "2026-10-01"
                and f["date_max"] == "2026-10-02"
            )
            assert f["detail_statuses"] == ["No detail"]

    run(go())


def test_transaction_date_filters_reject_invalid_and_reversed_ranges():
    async def go():
        Session = await seed()
        async with Session() as db:
            for filters in (
                {"date_from": "2026-02-30"},
                {"date_to": "20261001"},
                {"date_from": "2026-10-02", "date_to": "2026-10-01"},
            ):
                with pytest.raises(HTTPException) as error:
                    await rt.list_transactions(db=db, _=USER, **filters)
                assert error.value.status_code == 422

    run(go())


def test_detail_shows_source_record_cases_linked_transactions_and_adjustments():
    async def go():
        Session = await seed()
        async with Session() as db:
            db.add(
                Case(
                    id="c-malformed-lineage",
                    case_number="CASE-MALFORMED",
                    case_type="x",
                    business_date="2026-10-03",
                    store_id="S1",
                )
            )
            db.add(
                AuditEvent(
                    id=str(uuid.uuid4()),
                    event_type="CASE_CREATED",
                    actor="sys",
                    object_type="Case",
                    object_id="c-malformed-lineage",
                    case_id="c-malformed-lineage",
                    action_description="malformed lineage",
                    after_state={"transaction_ids": "t3"},
                )
            )
            await db.commit()
            d = await rt.transaction_detail("t3", db=db, _=USER)
            assert (
                d["source"]["source_record_id"] == "SRC-t3"
                and d["source"]["payload"]["text"] == "not json"
            )
            links = {c["case_number"]: c["link"] for c in d["cases"]}
            assert links == {
                "CASE-C": "raised from this transaction",
                "CASE-X": "same store and day",
            }
            assert "CASE-MALFORMED" not in links
            assert d["cases"][0]["case_number"] == "CASE-C"  # causal first
            assert [a["id"] for a in d["adjustments"]] == ["a1"]
            t1 = await rt.transaction_detail("t1", db=db, _=USER)
            assert [t["id"] for t in t1["linked_transactions"]] == ["t2"] and t1["source"][
                "payload"
            ]["text"].startswith("{")
            assert t1["linked_transactions"][0]["link_type"] == "payment"
            assert t1["linked_transactions_truncated"] is False
            assert t1["cases"] == [] or all(c["link"] == "same store and day" for c in t1["cases"])
            with pytest.raises(HTTPException) as e:
                await rt.transaction_detail("nope", db=db, _=USER)
            assert e.value.status_code == 404

    run(go())


def test_detail_groups_exact_sale_and_return_from_one_source_transaction():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            group_id = "opaque-source-event-44"
            for suffix, record_id, typ, amount, tender_amount in (
                ("S", "SRC-EX-44-S", "Sale", Decimal("15.00"), Decimal("15.00")),
                ("R", "SRC-EX-44-R", "Return", Decimal("-10.00"), Decimal("-10.00")),
            ):
                source = SourceRecord(
                    id=f"sr-ex-{suffix}",
                    source_system="POS",
                    source_version="1",
                    source_record_id=record_id,
                    delivery_id="DELIVERY-EX-44",
                    payload=b'{"source_event":"exchange"}',
                    payload_hash=f"hash-ex-{suffix}",
                    received_at=NOW,
                    source_event_time=NOW,
                )
                tx = CanonicalTransaction(
                    id=f"exchange-{suffix}",
                    business_date="2026-10-01",
                    transaction_date=NOW,
                    event_timestamp=NOW,
                    processing_timestamp=NOW,
                    settlement_date="2026-10-01",
                    transaction_type=typ,
                    source_lineage="pos",
                    currency="USD",
                    signed_amount=amount,
                    store_id="S1",
                    register_id="R1",
                    transaction_number="44",
                    channel_id="store",
                    payment_reference=f"independent-{suffix}",
                    source_record_id=source.id,
                    source_transaction_group_id=group_id,
                )
                db.add_all(
                    [
                        source,
                        tx,
                        TransactionTender(
                            id=f"tender-ex-{suffix}",
                            transaction_id=tx.id,
                            tender_type="StoreCredit",
                            amount=tender_amount,
                        ),
                    ]
                )
            await db.commit()

            detail = await rt.transaction_detail("exchange-R", db=db, _=USER)
            assert detail["source_transaction_group_id"] == group_id
            assert [
                component["transaction_type"]
                for component in detail["exchange_group"]["components"]
            ] == [
                "Return",
                "Sale",
            ]
            assert [
                component["amount"] for component in detail["exchange_group"]["components"]
            ] == [
                Decimal("-10.00"),
                Decimal("15.00"),
            ]
            assert detail["exchange_group"]["components"][0]["tenders"] == [
                {"type": "StoreCredit", "amount": Decimal("-10.00")}
            ]
            assert detail["exchange_group"]["components"][1]["source_record_id"] == "SRC-EX-44-S"

            db.add_all(
                [
                    SourceRecord(
                        id="sr-ex-extra",
                        source_system="POS",
                        source_version="1",
                        source_record_id="SRC-EX-44-EXTRA",
                        delivery_id="DELIVERY-EX-44",
                        payload=b'{"source_event":"ambiguous"}',
                        payload_hash="hash-ex-extra",
                        received_at=NOW,
                        source_event_time=NOW,
                    ),
                    CanonicalTransaction(
                        id="exchange-extra",
                        business_date="2026-10-01",
                        transaction_date=NOW,
                        event_timestamp=NOW,
                        processing_timestamp=NOW,
                        settlement_date="2026-10-01",
                        transaction_type="Sale",
                        source_lineage="pos",
                        currency="USD",
                        signed_amount=Decimal("3.00"),
                        store_id="S1",
                        channel_id="store",
                        source_record_id="sr-ex-extra",
                        source_transaction_group_id=group_id,
                    ),
                ]
            )
            await db.commit()
            ambiguous = await rt.transaction_detail("exchange-R", db=db, _=USER)
            assert ambiguous["exchange_group"] is None
        await engine.dispose()

    run(go())


def test_detail_prioritizes_payment_matches_and_marks_truncated_settlement_links():
    async def go():
        Session = await seed(extra_settlement_links=20)
        async with Session() as db:
            detail = await rt.transaction_detail("t1", db=db, _=USER)
            linked = detail["linked_transactions"]
            assert len(linked) == 20
            assert linked[0]["id"] == "t2"
            assert linked[0]["link_type"] == "payment"
            assert all(row["link_type"] == "settlement" for row in linked[1:])
            assert detail["linked_transactions_truncated"] is True
            first_page = await rt.transaction_linked_transactions(
                "t1", offset=0, limit=1, db=db, user=USER
            )
            assert first_page["items"][0]["id"] == "t2"
            assert first_page["has_more"] is True
            next_page = await rt.transaction_linked_transactions(
                "t1", offset=1, limit=1, db=db, user=USER
            )
            assert next_page["items"][0]["link_type"] == "settlement"
            assert next_page["has_more"] is True

    run(go())


def test_transaction_detail_includes_store_day_close_status_for_audit_refresh_gate():
    async def go():
        Session = await seed()
        async with Session() as db:
            db.add(
                StoreDay(
                    id="sd-t1",
                    store_id="S1",
                    business_date="2026-10-01",
                    status="Auditing",
                )
            )
            await db.commit()
            detail = await rt.transaction_detail("t1", db=db, _=USER)
            assert detail["store_day_status"] == "Auditing"

    run(go())
