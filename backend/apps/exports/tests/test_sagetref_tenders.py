"""Oracle SAGETREF tender subfile scenarios (IntCon000123)."""

import asyncio

import pytest
from fastapi import HTTPException
from models import Base, ExportBatch, ExportDestination, ExportItem, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.exports import routes
from apps.exports.delivery import render
from apps.exports.routes import validate_export_request
from apps.exports.sagetref import build_sagetref_tenders
from apps.exports.schemas import RunIn


def test_sagetref_tender_file_is_fixed_width_non_merchant_codes():
    payload = render(
        ExportDestination(
            id="sales-audit",
            name="SalesAudit",
            kind="file",
            format="flat",
            config={"target_application": "SalesAudit"},
        ),
        "sagetref_tenders",
        [{"non_merch_code": "CASH"}, {"non_merch_code": "VISA01"}],
        None,
        "batch",
    )

    assert payload == b"CASH  \nVISA01\n"


def test_sagetref_tender_selection_requires_complete_unique_oracle_mapping():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                destination = ExportDestination(
                    id="sales-audit",
                    name="SalesAudit",
                    kind="file",
                    format="flat",
                    config={"target_application": "SalesAudit"},
                )
                db.add_all(
                    [
                        destination,
                        ExportDestination(
                            id="bad-format",
                            name="Bad sales audit",
                            kind="file",
                            format="csv",
                            config={"target_application": "SalesAudit"},
                        ),
                        FoundationReference(
                            id="cash",
                            category="Tender",
                            code="Cash",
                            name="Cash",
                            active=True,
                            attributes={"oracle_non_merch_code": "CASH"},
                        ),
                        FoundationReference(
                            id="inactive",
                            category="Tender",
                            code="Old",
                            name="Old",
                            active=False,
                            attributes={"oracle_non_merch_code": "OLD"},
                        ),
                    ]
                )
                await db.commit()

                records, items, _, _ = await build_sagetref_tenders(db, destination)
                assert records == [{"non_merch_code": "CASH"}]
                assert len(items) == 1 and items[0][2]["record_ref"] == "SAGETREF/TenderTypes"

                db.add(
                    FoundationReference(
                        id="unmapped",
                        category="Tender",
                        code="Card",
                        name="Card",
                        active=True,
                        attributes={"tender_group": "Card"},
                    )
                )
                await db.commit()
                with pytest.raises(HTTPException) as missing:
                    await build_sagetref_tenders(db, destination)
                assert missing.value.status_code == 422
                assert "Card" in missing.value.detail

                row = await db.get(FoundationReference, "unmapped")
                row.attributes = {"oracle_non_merch_code": "CASH"}
                await db.commit()
                with pytest.raises(HTTPException) as duplicate:
                    await build_sagetref_tenders(db, destination)
                assert duplicate.value.status_code == 422
                assert "duplicate" in duplicate.value.detail.lower()

                row.attributes = {"oracle_non_merch_code": "CARD1"}
                await db.commit()
                changed, changed_items, _, _ = await build_sagetref_tenders(db, destination)
                assert changed == [
                    {"non_merch_code": "CARD1"},
                    {"non_merch_code": "CASH"},
                ]
                assert changed_items[0][1] != items[0][1]

                db.add(
                    ExportBatch(
                        id="prior-batch",
                        destination_id="sales-audit",
                        dataset="sagetref_tenders",
                        status="Sent",
                        idempotency_key="prior-sagetref-key",
                        created_by="it",
                    )
                )
                db.add(
                    ExportItem(
                        id="delivered-snapshot",
                        batch_id="prior-batch",
                        destination_id="sales-audit",
                        dataset="sagetref_tenders",
                        object_id=items[0][0],
                        object_version=items[0][1],
                        state="Delivered",
                    )
                )
                await db.commit()
                assert (await build_sagetref_tenders(db, destination))[0] == changed

                db.add(
                    ExportBatch(
                        id="pending-batch",
                        destination_id="sales-audit",
                        dataset="sagetref_tenders",
                        status="Pending",
                        idempotency_key="pending-sagetref-key",
                        created_by="it",
                    )
                )
                db.add(
                    ExportItem(
                        id="pending-snapshot",
                        batch_id="pending-batch",
                        destination_id="sales-audit",
                        dataset="sagetref_tenders",
                        object_id=changed_items[0][0],
                        object_version=changed_items[0][1],
                        state="Pending",
                    )
                )
                row.attributes = {"oracle_non_merch_code": "CARD2"}
                await db.commit()
                with pytest.raises(HTTPException) as unresolved:
                    await build_sagetref_tenders(db, destination)
                assert unresolved.value.status_code == 409

                assert (
                    await validate_export_request(
                        RunIn(destination_id="sales-audit", dataset="sagetref_tenders"), db
                    )
                ).id == "sales-audit"
                with pytest.raises(HTTPException) as wrong_destination:
                    await validate_export_request(
                        RunIn(destination_id="bad-format", dataset="sagetref_tenders"), db
                    )
                assert wrong_destination.value.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_sagetref_tender_snapshot_previews_delivers_once_and_revisions_whole_file(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(routes, "EXPORT_DIR", tmp_path)

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        ExportDestination(
                            id="sales-audit",
                            name="Oracle",
                            kind="file",
                            format="flat",
                            config={"target_application": "SalesAudit"},
                        ),
                        FoundationReference(
                            id="cash",
                            category="Tender",
                            code="Cash",
                            name="Cash",
                            active=True,
                            attributes={"oracle_non_merch_code": "CASH"},
                        ),
                        FoundationReference(
                            id="card",
                            category="Tender",
                            code="Card",
                            name="Card",
                            active=True,
                            attributes={"oracle_non_merch_code": "CARD"},
                        ),
                    ]
                )
                await db.commit()
                preview = await routes.run_export(
                    RunIn(destination_id="sales-audit", dataset="sagetref_tenders", dry_run=True),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert preview["count"] == 2
                assert {row["non_merch_code"] for row in preview["sample"]} == {"CASH", "CARD"}

                first = await routes.run_export(
                    RunIn(destination_id="sales-audit", dataset="sagetref_tenders"),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert first["status"] == "Sent"
                files = list((tmp_path / "Oracle").glob("SA_TENDER_TYPE_*.dat"))
                assert len(files) == 1
                original_payload = files[0].read_bytes()
                assert original_payload == b"CARD  \nCASH  \n"
                repeat = await routes.run_export(
                    RunIn(destination_id="sales-audit", dataset="sagetref_tenders"),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert repeat["count"] == 0
                assert len(list((tmp_path / "Oracle").glob("SA_TENDER_TYPE_*.dat"))) == 1

                card = await db.get(FoundationReference, "card")
                card.attributes = {"oracle_non_merch_code": "CREDIT"}
                await db.commit()
                revised = await routes.run_export(
                    RunIn(destination_id="sales-audit", dataset="sagetref_tenders"),
                    db,
                    {"user": "it", "role": "it"},
                )
                assert revised["status"] == "Sent"
                revised_files = list((tmp_path / "Oracle").glob("SA_TENDER_TYPE_*.dat"))
                assert len(revised_files) == 2
                assert any(path.read_bytes() == b"CARD  \nCASH  \n" for path in revised_files)
                assert any(path.read_bytes() == b"CREDIT\nCASH  \n" for path in revised_files)
        finally:
            await engine.dispose()

    asyncio.run(run())
