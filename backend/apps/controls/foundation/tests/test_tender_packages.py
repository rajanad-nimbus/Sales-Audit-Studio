"""Legacy tender packages cannot mutate ERP-owned Foundation records."""

import asyncio

import pytest
from apps.controls.foundation import tender_packages as packages
from apps.controls.foundation.models import FoundationReference
from fastapi import HTTPException
from models import AuditEvent, Base
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

FINANCE = {"user": "finance", "role": "finance"}
REASON = "Align with production tenders"


def run_with_db(scenario):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(go())


def package(*tenders):
    return packages.TenderPackage(format="zetsa.tender-types", version=1, tenders=list(tenders))


def tender(code="Cash", name="Cash", **overrides):
    return {"code": code, "name": name, "tender_group": "Cash", **overrides}


async def existing(db, code, name, **attributes):
    db.add(
        FoundationReference(
            id=f"id-{code}",
            category="Tender",
            code=code,
            name=name,
            active=True,
            attributes={"tender_group": "Other", "requires_reference": False, **attributes},
        )
    )
    await db.commit()


def test_legacy_package_apply_is_rejected_without_changing_tenders():
    async def scenario(db):
        await existing(db, "Cash", "Cash")
        wanted = package(tender("Cash", "Changed cash"), tender("Card", "Card"))
        with pytest.raises(HTTPException) as caught:
            await packages.apply_tender_package(
                packages.ApplyRequest(
                    package=wanted, preview_token="a" * 64, reason=REASON
                ),
                FINANCE,
            )
        assert caught.value.status_code == 405
        assert "ERP-owned" in caught.value.detail
        rows = (await db.execute(select(FoundationReference))).scalars().all()
        assert [(row.code, row.name) for row in rows] == [("Cash", "Cash")]
        events = (await db.execute(select(AuditEvent))).scalars().all()
        assert events == []

    run_with_db(scenario)


def test_legacy_package_preview_is_read_only():
    async def scenario(db):
        await existing(db, "Cash", "Cash", tender_group="Cash")
        plan = await packages.preview_tender_package(
            packages.PreviewRequest(
                package=package(
                    tender("Bitcoin", "Bitcoin"),
                    tender("Card", "Card", tender_group="Crypto"),
                    tender("Card", "Card"),
                    tender("Voucher", "Voucher", max_amount="-5"),
                    tender("Other", "Other", surprise=True),
                )
            ),
            db,
            FINANCE,
        )
        assert not plan["valid"] and plan["preview_token"] is None
        assert [e["row"] for e in plan["errors"]] == [1, 2, 4, 5]

        rows = (await db.execute(select(FoundationReference))).scalars().all()
        assert [(row.code, row.name) for row in rows] == [("Cash", "Cash")]

    run_with_db(scenario)
