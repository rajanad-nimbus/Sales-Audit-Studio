"""Search and pagination behavior for the Foundation Data endpoint."""

import asyncio

from apps.controls.foundation import routes
from apps.controls.foundation.routes import list_references
from fastapi import HTTPException
from models import Base, FoundationReference
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_foundation_reference_search_returns_bounded_page_and_global_counts():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="item-a",
                            category="Item",
                            code="SKU-100",
                            name="Blue shirt",
                            active=True,
                            attributes={},
                        ),
                        FoundationReference(
                            id="item-b",
                            category="Item",
                            code="SKU-200",
                            name="Red shirt",
                            active=True,
                            attributes={},
                        ),
                        FoundationReference(
                            id="item-c",
                            category="Item",
                            code="SKU-300",
                            name="Blue coat",
                            active=False,
                            attributes={},
                        ),
                        FoundationReference(
                            id="store",
                            category="Store",
                            code="S1",
                            name="Blue shop",
                            active=True,
                            attributes={},
                        ),
                    ]
                )
                await db.commit()

                page = await list_references(
                    category=None,
                    categories="Item,Store",
                    q="blue",
                    limit=1,
                    offset=1,
                    db=db,
                    _={"role": "finance"},
                )

                assert page["total"] == 3
                assert len(page["items"]) == 1
                assert page["items"][0]["code"] == "SKU-300"
                assert page["category_counts"] == {"Item": 3, "Store": 1}
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_foundation_reference_rejects_unknown_category():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                try:
                    await list_references(
                        category=None,
                        categories="Unknown",
                        q=None,
                        limit=200,
                        offset=0,
                        db=db,
                        _={"role": "finance"},
                    )
                except HTTPException as exc:
                    assert exc.status_code == 422
                else:
                    raise AssertionError("Unknown categories must be rejected")
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_foundation_csv_exports_all_matching_categories_and_search():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id="bank",
                            category="BankAccount",
                            code="BANK-01",
                            name="Primary bank",
                            active=True,
                            attributes={"currency": "USD"},
                        ),
                        FoundationReference(
                            id="gl",
                            category="GLAccount",
                            code="GL-01",
                            name="Primary sales",
                            active=False,
                            attributes={},
                        ),
                        FoundationReference(
                            id="tax",
                            category="TaxCode",
                            code="TAX-01",
                            name="Standard rate",
                            active=True,
                            attributes={"rate": "0.05"},
                        ),
                    ]
                )
                await db.commit()

                response = await list_references(
                    category=None,
                    categories="BankAccount,GLAccount,TaxCode",
                    q="primary",
                    format="csv",
                    limit=1,
                    offset=99,
                    db=db,
                    _={"role": "finance"},
                )
                chunks = [
                    chunk.decode() if isinstance(chunk, bytes) else chunk
                    async for chunk in response.body_iterator
                ]

                assert response.headers["x-foundation-truncated"] == "false"
                assert "category,code,name,active,attributes_json" in chunks[0]
                assert "BankAccount,BANK-01,Primary bank,true" in "".join(chunks)
                assert "GLAccount,GL-01,Primary sales,false" in "".join(chunks)
                assert "TaxCode" not in "".join(chunks)
        finally:
            await engine.dispose()

    asyncio.run(go())


def test_foundation_csv_reports_truncation_when_limit_is_reached(monkeypatch):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)
            async with Session() as db:
                db.add_all(
                    [
                        FoundationReference(
                            id=f"account-{index}",
                            category="BankAccount",
                            code=f"BANK-{index}",
                            name=f"Bank {index}",
                            active=True,
                            attributes={},
                        )
                        for index in range(2)
                    ]
                )
                await db.commit()
                monkeypatch.setattr(routes, "FOUNDATION_EXPORT_LIMIT", 1)

                response = await list_references(
                    category=None,
                    categories="BankAccount",
                    q=None,
                    format="csv",
                    limit=200,
                    offset=0,
                    db=db,
                    _={"role": "finance"},
                )
                chunks = [
                    chunk.decode() if isinstance(chunk, bytes) else chunk
                    async for chunk in response.body_iterator
                ]
                contents = "".join(chunks)

                assert response.headers["x-foundation-truncated"] == "true"
                assert contents.count("BankAccount,") == 1
        finally:
            await engine.dispose()

    asyncio.run(go())
