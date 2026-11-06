"""Staged SAIMPADJ intake remains separate from declared and calculated totals."""

import asyncio
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import Base, ExternalTotalAdjustment, ExternalTotalAdjustmentImport, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.totals.saimpadj_imports import render_saimpadj_rejects, stage_saimpadj_import

from .test_saimpadj_format import fdetl, file


def test_stages_existing_store_day_values_quarantines_bad_and_unknown_day_rows():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    StoreDay(
                        id="day-1",
                        store_id="42",
                        business_date="2026-11-29",
                        status="Open",
                    )
                )
                await db.commit()
                payload = file(
                    fdetl(),
                    fdetl("3", sign="?"),
                    fdetl("4", store="99"),
                )

                result = await stage_saimpadj_import(db, payload, "it@example.test")

                assert result["status"] == "Partially Rejected"
                assert (
                    result["record_count"],
                    result["staged_count"],
                    result["rejected_count"],
                ) == (
                    3,
                    1,
                    2,
                )
                assert result["rejects"] == [
                    {"line_id": 3, "reason": "Invalid sign"},
                    {"line_id": 4, "reason": "Store Day not found"},
                ]
                assert result["total_rows_status"] == "Unmapped"
                rows = (await db.execute(select(ExternalTotalAdjustment))).scalars().all()
                assert len(rows) == 1
                assert rows[0].amount == Decimal("123.4567")
                assert rows[0].status == "Unmapped"
                imported = await db.get(ExternalTotalAdjustmentImport, result["import_id"])
                assert imported.created_by == "it@example.test"
                reject_payload = render_saimpadj_rejects(
                    imported.header_timestamp, imported.rejects
                )
                assert reject_payload.startswith(b"FHEAD0000000001IMPA20261130091530\n")
                assert b"FDETL0000000002" in reject_payload
                assert reject_payload.endswith(b"FTAIL00000000040000000002\n")
                assert len(reject_payload.splitlines()[1]) == 180
                with pytest.raises(HTTPException) as replay:
                    await stage_saimpadj_import(db, payload, "it@example.test")
                assert replay.value.status_code == 409
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_reject_writer_returns_empty_valid_file_when_no_rows_fail():
    body = render_saimpadj_rejects("20261130091530", [])
    assert body == b"FHEAD0000000001IMPA20261130091530\nFTAIL00000000020000000000\n"
