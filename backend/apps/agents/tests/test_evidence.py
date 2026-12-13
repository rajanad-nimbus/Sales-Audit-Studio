"""Evidence retrieval uses each requirement's declared source, never a guess from its wording."""

from datetime import UTC
from types import SimpleNamespace as NS

from apps.agents.investigation_service import CaseSourceRows, evidence_for_requirement
from integrations.ontology import ontology


def rows():
    def make_row(source, transaction_type, index):
        return (
            NS(id=f"t-{index}", transaction_type=transaction_type),
            NS(id=f"r-{index}", source_system=source),
        )

    return [
        make_row("POS", "Sale", 1),
        make_row("Processor", "Sale", 2),
        make_row("Processor", "Refund", 3),
        make_row("Bank", "Deposit", 4),
        make_row("ERP", "Posting", 5),
        make_row("Shopify", "Order", 6),
        make_row("Shopify", "Refund", 7),
    ]


def sources(req, **kw):
    return sorted({e["source_system"] for e in evidence_for_requirement(req, rows(), **kw)})


def test_every_ontology_requirement_has_an_explicit_source_entry():
    needed = set(ontology.DEFAULT_EVIDENCE)
    for od in ontology.EXCEPTION_TYPES.values():
        needed |= set(od["evidence"])
    assert needed <= set(ontology.EVIDENCE_SOURCES), sorted(needed - set(ontology.EVIDENCE_SOURCES))


def test_wording_no_longer_misroutes_requirements():
    assert sources("Bank posting") == ["Bank"]  # "posting" used to match "pos" -> POS
    assert (
        sources("Bank deposit detail") == []
    )  # Settlement-date evidence needs the scoped settlement query.
    assert ontology.EVIDENCE_SOURCES["Bank deposit detail"] == {"settlement_records": "Bank"}
    assert ontology.EVIDENCE_SOURCES["Bank statement"] == {"settlement_records": "Bank"}
    assert ontology.EVIDENCE_SOURCES["Current audited Store Day totals"] == {
        "totals": True,
        "require_audited": True,
    }
    assert ontology.EVIDENCE_SOURCES["Audited totals export reference"] == {
        "audited_totals_exports": True
    }
    assert sources("Shopify refund record") == [
        "Shopify"
    ]  # used to go to Processor because of "refund"
    assert sources("Refund details") == ["Shopify"]


def test_shopify_order_and_refund_requirements_do_not_share_wrong_event_types():
    evidence = {
        requirement: {
            row["source_record_id"] for row in evidence_for_requirement(requirement, rows())
        }
        for requirement in (
            "Shopify refund record",
            "Order details",
            "Refund timeline",
            "Shopify order",
            "Refund details",
            "Refund record",
        )
    }
    assert evidence == {
        "Shopify refund record": {"r-7"},
        "Order details": {"r-6"},
        "Refund timeline": {"r-7"},
        "Shopify order": {"r-6"},
        "Refund details": {"r-7"},
        "Refund record": {"r-7"},
    }


def test_store_reference_evidence_uses_the_scoped_reference_lookup_result():
    evidence = evidence_for_requirement(
        "Store reference",
        CaseSourceRows(
            (),
            store_references={
                "truncated": False,
                "transactions": [
                    {
                        "transaction_id": "tx-1",
                        "store_id": "S9",
                        "status": "not_found",
                        "reference_id": None,
                        "effective_on_transaction_date": None,
                    }
                ],
            },
        ),
    )

    assert evidence == [
        {
            "source_record_id": "tx-1",
            "transaction_id": "tx-1",
            "source_system": "Store reference lookup",
            "store_id": "S9",
            "status": "not_found",
            "effective_from": None,
            "effective_to": None,
            "effective_on_transaction_date": None,
            "truncated": False,
        }
    ]


def test_tender_payment_evidence_requires_a_linked_processor_record():
    transaction, record = rows()[1]
    evidence = evidence_for_requirement(
        "Tender/payment evidence",
        CaseSourceRows((), settlement_records=((transaction, record),)),
        exception_type="TENDER_MISSING",
    )

    assert evidence == [
        {
            "source_record_id": record.id,
            "transaction_id": transaction.id,
            "source_system": "Processor",
            "truncated": False,
        }
    ]
    assert evidence_for_requirement(
        "Tender/payment evidence", rows(), exception_type="TENDER_MISSING"
    ) == []


def test_type_filter_and_any_are_explicit():
    assert [
        e["transaction_id"] for e in evidence_for_requirement("Refund confirmation", rows())
    ] == ["t-3"]
    assert len(evidence_for_requirement("Source transaction lineage", rows())) == 7
    assert evidence_for_requirement("Register event log", rows()) == []
    assert evidence_for_requirement("POS control manifest", rows()) == []


def test_investigation_persists_register_event_evidence_scoped_to_the_case_day(monkeypatch):
    import asyncio
    from datetime import datetime
    from decimal import Decimal

    from apps.agents import investigation_service as svc
    from models import Base, Case, EvidenceSnapshot, RegisterEvent
    from models import Exception as DBException
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def no_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(svc.llm, "narrate", no_narrative)

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="register-event-case",
                    case_number="CASE-REGISTER-EVENT",
                    case_type="Register Audit",
                    business_date="2026-10-01",
                    store_id="S1",
                )
                exception = DBException(
                    id="register-event-exception",
                    case_id=case.id,
                    exception_type="PAIDOUT_REASON_REQ",
                    exception_family="Register Audit",
                    source_system="POS",
                    detection_origin="evaluation",
                    detection_rule_id="PAIDOUT_REASON_REQ",
                    exception_amount=Decimal("20.00"),
                    estimated_exposure=Decimal("20.00"),
                    severity="High",
                    confidence="High",
                    close_impact="No",
                )
                db.add_all(
                    [
                        case,
                        exception,
                        RegisterEvent(
                            id="scoped-event",
                            source_record_id="source-event-1",
                            source_format="evaluation",
                            store_id="S1",
                            business_date="2026-10-01",
                            register_id="R1",
                            event_time=now,
                            event_type="PAIDOUT",
                            sub_type="PAIDOUT",
                            transaction_number="51",
                            reason_code=None,
                            amount=Decimal("20.00"),
                        ),
                        RegisterEvent(
                            id="other-store-event",
                            source_record_id="source-event-2",
                            source_format="evaluation",
                            store_id="S2",
                            business_date="2026-10-01",
                            register_id="R2",
                            event_time=now,
                            event_type="PAIDOUT",
                            transaction_number="52",
                            reason_code="SAFE_DROP",
                        ),
                    ]
                )
                await db.flush()

                await svc.run_investigation(db, case, [exception], use_agent=False)
                snapshot = await db.scalar(
                    select(EvidenceSnapshot).where(
                        EvidenceSnapshot.case_id == case.id,
                        EvidenceSnapshot.evidence_type == "Register event log",
                    )
                )

                assert snapshot is not None
                assert snapshot.evidence_status == "Complete"
                assert snapshot.evidence_data["source_record_ids"] == ["scoped-event"]
                assert snapshot.evidence_data["canonical_transaction_ids"] == ["scoped-event"]
                assert case.evidence_completeness == 100
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_investigation_persists_store_scoped_pos_control_evidence(monkeypatch):
    import asyncio
    import json
    from datetime import datetime
    from decimal import Decimal

    from apps.agents import investigation_service as svc
    from models import Base, Case, EvidenceSnapshot, SourceRecord
    from models import Exception as DBException
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def no_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(svc.llm, "narrate", no_narrative)

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="control-case",
                    case_number="CASE-CONTROL",
                    case_type="Completeness",
                    business_date="2026-10-01",
                    store_id="S1",
                )
                exception = DBException(
                    id="control-exception",
                    case_id=case.id,
                    exception_type="MISSING_TRAN_BIG_GAP",
                    exception_family="Completeness",
                    source_system="POS",
                    detection_origin="evaluation",
                    detection_rule_id="MISSING_TRAN_BIG_GAP",
                    exception_amount=Decimal("500.00"),
                    estimated_exposure=Decimal("500.00"),
                    severity="High",
                    confidence="High",
                    close_impact="No",
                )

                def manifest(record_id, store_id, declared_count):
                    return SourceRecord(
                        id=record_id,
                        source_system="POSControl",
                        source_version="1",
                        source_record_id=f"{record_id}-raw",
                        delivery_id=f"{record_id}-delivery",
                        payload=json.dumps(
                            {
                                "store_id": store_id,
                                "business_date": case.business_date,
                                "declared_count": declared_count,
                                "declared_total": "1000.00",
                                "currency": "USD",
                            }
                        ).encode(),
                        payload_hash=f"{record_id}-hash",
                        received_at=now,
                        source_event_time=datetime(2026, 10, 1, tzinfo=UTC),
                        status="Processed",
                    )

                db.add_all(
                    [
                        case,
                        exception,
                        manifest("control-manifest", "S1", 100),
                        manifest("foreign-control-manifest", "S2", 999),
                    ]
                )
                await db.flush()

                await svc.run_investigation(db, case, [exception], use_agent=False)
                snapshots = (
                    (
                        await db.execute(
                            select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == case.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                by_type = {snapshot.evidence_type: snapshot for snapshot in snapshots}

                control = by_type["POS control manifest"]
                assert control.evidence_status == "Complete"
                assert control.evidence_data["source_record_ids"] == ["control-manifest"]
                assert control.evidence_data["canonical_transaction_ids"] == ["control-manifest"]
                assert by_type["Ingested transaction count"].evidence_status == "Unavailable"
                assert "foreign-control-manifest" not in control.evidence_data["source_record_ids"]
                assert case.evidence_completeness == 50
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_agent_transaction_details_are_scoped_citable_and_redacted():
    import asyncio
    from datetime import datetime
    from decimal import Decimal

    from apps.agents.agent_tools import EvidenceTools
    from apps.agents.investigator import validate
    from apps.transactions.models import (
        CanonicalTransaction,
        TransactionDiscount,
        TransactionLine,
        TransactionTax,
        TransactionTender,
    )
    from models import Base, Case, SourceRecord
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                now = datetime(2026, 10, 1, 10, tzinfo=UTC)
                case = Case(
                    id="detail-case",
                    case_number="CASE-DETAIL",
                    case_type="Transaction Audit",
                    business_date="2026-10-01",
                    store_id="S1",
                )
                source = SourceRecord(
                    id="detail-source",
                    source_system="POS",
                    source_version="1",
                    source_record_id="detail-raw",
                    delivery_id="detail-delivery",
                    payload=b"{}",
                    payload_hash="detail-hash",
                    received_at=now,
                    source_event_time=now,
                )
                transaction = CanonicalTransaction(
                    id="detail-transaction",
                    business_date=case.business_date,
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date=case.business_date,
                    transaction_type="Sale",
                    source_lineage="POS",
                    signed_amount=Decimal("10.00"),
                    store_id=case.store_id,
                    channel_id="test",
                    source_record_id=source.id,
                )
                line = TransactionLine(
                    id="detail-line",
                    transaction_id=transaction.id,
                    line_no=1,
                    item_code="SKU-1",
                    description="Shirt",
                    quantity=Decimal("1"),
                    unit_price=Decimal("10.00"),
                    source_attributes={"raw": "must not be exposed"},
                    gross_amount=Decimal("10.00"),
                    tax_code="VAT",
                    tax_rate=Decimal("0.10"),
                    tax_amount=Decimal("1.00"),
                )
                tax = TransactionTax(
                    id="detail-tax",
                    transaction_id=transaction.id,
                    tax_code="VAT",
                    tax_name="Value Added Tax",
                    rate=Decimal("0.10"),
                    taxable_amount=Decimal("10.00"),
                    tax_amount=Decimal("1.00"),
                )
                discount = TransactionDiscount(
                    id="detail-discount",
                    transaction_id=transaction.id,
                    line_no=1,
                    kind="Manual",
                    code="SALE10",
                    description="Approved discount",
                    amount=Decimal("1.00"),
                )
                tender = TransactionTender(
                    id="detail-tender",
                    transaction_id=transaction.id,
                    tender_type="Card",
                    client_tender_code="VISA",
                    amount=Decimal("10.00"),
                    reference="must-not-be-exposed",
                    authorization="must-not-be-exposed",
                    source_attributes={"raw": "must not be exposed"},
                )
                db.add_all([case, source, transaction, line, tax, discount, tender])
                await db.commit()

                tools = EvidenceTools(db, case)
                await tools.call("list_transactions", {})
                details = await tools.call(
                    "list_transaction_details", {"transaction_ids": [transaction.id]}
                )

                assert details["transactions"] == [transaction.id]
                assert details["lines"][0]["item_code"] == "SKU-1"
                assert "source_attributes" not in details["lines"][0]
                assert details["taxes"][0]["tax_code"] == "VAT"
                assert details["discounts"][0]["code"] == "SALE10"
                assert "reference" not in details["tenders"][0]
                assert "authorization" not in details["tenders"][0]
                assert "source_attributes" not in details["tenders"][0]
                assert {
                    "detail-line",
                    "detail-tax",
                    "detail-discount",
                    "detail-tender",
                } <= tools.seen_ids
                grounded = validate(
                    {
                        "summary": "Transaction detail reviewed.",
                        "hypotheses": [
                            {
                                "cause": "Tax amount edited",
                                "verdict": "supported",
                                "cited_ids": ["detail-tax"],
                                "reasoning": "Tax detail is in scope.",
                            }
                        ],
                    },
                    tools.seen_ids,
                )
                assert grounded["hypotheses"][0]["verdict"] == "supported"
                assert await tools.call(
                    "list_transaction_details", {"transaction_ids": ["other-store-id"]}
                ) == {"error": "transaction_ids must come from list_transactions in this case"}
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_requirements_without_a_source_are_never_satisfied_by_unrelated_records():
    for req in (
        "Customer reference",
        "Connector log",
        "Delivery manifest",
        "Fee schedule",
        "Period status",
        "Deposit schedule",
        "Not a known requirement",
    ):
        assert evidence_for_requirement(req, rows()) == []


def test_totals_and_rule_evidence_requires_case_scoped_configuration():
    totals = [NS(id="tot-1"), NS(id="tot-2")]
    assert [
        e["source_record_id"] for e in evidence_for_requirement("Calculated total", rows(), totals)
    ] == ["tot-1", "tot-2"]
    assert (
        evidence_for_requirement("Calculated total", rows()) == []
    )  # no store-day totals -> unavailable
    assert (
        evidence_for_requirement(
            "Current audited Store Day totals",
            rows(),
            totals,
            totals_audited=False,
        )
        == []
    )
    signed_totals = evidence_for_requirement(
        "Current audited Store Day totals", rows(), totals, totals_audited=True
    )
    assert [item["audited"] for item in signed_totals] == [True, True]
    assert ontology.EVIDENCE_SOURCES["Rule definition"] == {"configured_rule": True}
    assert (
        evidence_for_requirement(
            "Rule definition", rows(), exception_type="CONFIGURED_RULE_VARIANCE"
        )
        == []
    )  # Ontology text is not a configured rule instance.
    assert evidence_for_requirement("Rule definition", rows(), exception_type="NOT_A_TYPE") == []


def test_provided_evidence_closes_a_gap_and_supersedes_the_old_recommendation(monkeypatch):
    import asyncio
    import uuid
    from datetime import datetime
    from decimal import Decimal

    from apps.agents import investigation_service as svc
    from models import (
        Base,
        CanonicalTransaction,
        Case,
        EvidenceRequest,
        EvidenceSnapshot,
        Recommendation,
        SourceRecord,
    )
    from models import Exception as Exc
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def no_narrative(*_args, **_kwargs):
        return None

    monkeypatch.setattr(svc.llm, "narrate", no_narrative)

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        now = datetime.now(UTC)
        async with Session() as db:
            case = Case(
                id="c1",
                case_number="CASE-1",
                case_type="Reconciliation",
                business_date="2026-10-01",
                store_id="S1",
            )
            sr = SourceRecord(
                id=str(uuid.uuid4()),
                source_system="POS",
                source_version="1",
                source_record_id="k",
                delivery_id="d",
                payload=b"{}",
                payload_hash="h",
                received_at=now,
                source_event_time=now,
            )
            db.add_all([case, sr])
            await db.flush()
            db.add(
                CanonicalTransaction(
                    id=str(uuid.uuid4()),
                    business_date="2026-10-01",
                    transaction_date=now,
                    event_timestamp=now,
                    processing_timestamp=now,
                    settlement_date="2026-10-02",
                    transaction_type="Sale",
                    source_lineage="POS",
                    signed_amount=Decimal("10"),
                    store_id="S1",
                    channel_id="c",
                    source_record_id=sr.id,
                )
            )
            exc = Exc(
                id="e1",
                case_id="c1",
                exception_type="ORPHAN_PAYMENT",
                exception_family="x",
                source_system="POS",
                detection_origin="d",
                detection_rule_id="r",
                exception_amount=Decimal("10"),
                estimated_exposure=Decimal("10"),
                severity="High",
                confidence="High",
                close_impact="None",
            )
            db.add(exc)
            await db.commit()

            await svc.run_investigation(db, case, [exc], use_agent=False)
            await db.commit()
            # POS journal search is satisfied by POS data; Processor record and Customer reference are not.
            assert (
                case.evidence_completeness == 33
                and case.investigation_status == "Awaiting Evidence"
            )

            for requirement in ("Processor record", "customer reference"):  # matching ignores case
                db.add(
                    EvidenceRequest(
                        id=str(uuid.uuid4()),
                        case_id="c1",
                        requirement=requirement,
                        requested_from="Self-supplied",
                        requested_by="alice",
                        status="Fulfilled",
                        response="checked",
                        fulfilled_by="alice",
                    )
                )
            await db.commit()

            await svc.run_investigation(db, case, [exc], use_agent=False)
            await db.commit()
            assert (
                case.evidence_completeness == 100
                and case.investigation_status == "Ready for Decision"
            )
            recs = (
                (await db.execute(select(Recommendation).where(Recommendation.case_id == "c1")))
                .scalars()
                .all()
            )
            assert sorted(r.status for r in recs) == ["Proposed", "Superseded"]
            snaps = (
                (await db.execute(select(EvidenceSnapshot).where(EvidenceSnapshot.case_id == "c1")))
                .scalars()
                .all()
            )
            assert any(s.source_system == "Provided by alice" for s in snaps)

            # An open (unfulfilled) request never counts.
            db.add(
                EvidenceRequest(
                    id=str(uuid.uuid4()),
                    case_id="c1",
                    requirement="Fee schedule",
                    requested_from="Bank",
                    requested_by="a",
                )
            )
            await db.commit()
            assert "fee schedule" not in await svc.provided_evidence(db, case)
        await engine.dispose()

    asyncio.run(go())


def test_closed_case_collaboration_preserves_historical_evidence_override_details():
    import asyncio
    from decimal import Decimal

    import main
    from models import Base, Case, EvidenceRequest
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as db:
            db.add(
                Case(
                    id="c1",
                    case_number="CASE-1",
                    case_type="x",
                    business_date="2026-10-01",
                    store_id="S1",
                    status="Closed",
                    investigation_status="Evidence Overridden",
                )
            )
            db.add(
                EvidenceRequest(
                    id="r1",
                    case_id="c1",
                    requirement="Fee schedule",
                    requested_from="Bank",
                    requested_by="a",
                    status="Overridden",
                    override_reason="Bank cannot supply it",
                    override_financial_impact=Decimal("12.50"),
                    override_requested_by="alice",
                    override_approved_by="bob",
                    rejection_reason=None,
                )
            )
            db.add(
                EvidenceRequest(
                    id="r2",
                    case_id="c1",
                    requirement="Period status",
                    requested_from="ERP",
                    requested_by="a",
                    status="Rejected",
                    rejection_reason="ERP is offline",
                )
            )
            await db.commit()
            out = await main.case_collaboration("c1", db, {"user": "alice", "store_scoped": False})
            by = {r["id"]: r for r in out["evidence_requests"]}
            assert (
                by["r1"]["override_reason"] == "Bank cannot supply it"
                and by["r1"]["override_financial_impact"] == "12.50"
            )
            assert (
                by["r1"]["override_requested_by"] == "alice"
                and by["r1"]["override_approved_by"] == "bob"
            )
            assert by["r2"]["rejection_reason"] == "ERP is offline"
        await engine.dispose()

    asyncio.run(go())


def test_case_collaboration_bounds_notes_and_requests():
    import asyncio

    import main
    from apps.cases import evidence
    from models import Base, Case, CaseNote, EvidenceRequest
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    Case(
                        id="c1",
                        case_number="CASE-1",
                        case_type="x",
                        business_date="2026-10-01",
                        store_id="S1",
                    )
                )
                db.add_all(
                    [
                        CaseNote(id=f"note-{index:03}", case_id="c1", author="analyst", body="note")
                        for index in range(evidence.MAX_CASE_HISTORY_ITEMS + 5)
                    ]
                )
                db.add_all(
                    [
                        EvidenceRequest(
                            id=f"request-{index:03}",
                            case_id="c1",
                            requirement="receipt",
                            requested_from="store",
                            requested_by="analyst",
                        )
                        for index in range(evidence.MAX_CASE_HISTORY_ITEMS + 5)
                    ]
                )
                await db.flush()

                response = await main.case_collaboration(
                    "c1", db, {"user": "analyst", "store_scoped": False}
                )

                assert len(response["notes"]) == evidence.MAX_CASE_HISTORY_ITEMS
                assert len(response["evidence_requests"]) == evidence.MAX_CASE_HISTORY_ITEMS
                assert response["notes_truncated"] is True
                assert response["evidence_requests_truncated"] is True
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_lookup_ontology_falls_back_to_builtin_types(monkeypatch):
    import asyncio

    from apps.agents.agent_tools import EvidenceTools

    monkeypatch.delenv("NIMBUS_ONTOLOGY_API_URL", raising=False)
    monkeypatch.delenv("NIMBUS_ONTOLOGY_API_KEY", raising=False)
    tools = EvidenceTools(None, None)
    out = asyncio.run(tools.lookup_ontology("tax"))
    assert out["source"] == "built-in-fallback"
    assert any(m["type"] == "TAX_MISMATCH" for m in out["matches"])
    assert asyncio.run(tools.lookup_ontology(" "))["error"]
