"""Oracle Default Chain is applied to imported transactions only when no source value exists."""

import asyncio

from apps.ingest import service
from apps.system.models import SystemOption
from apps.system.options import DEFAULT_CHAIN_KEY
from models import Base, CanonicalTransaction, FoundationReference
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def test_ingest_uses_source_chain_then_configured_default():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    SystemOption(
                        key=DEFAULT_CHAIN_KEY,
                        value="PRIMARY",
                        updated_by="it",
                        updated_at=service.utcnow(),
                    )
                )
                db.add_all(
                    [
                        FoundationReference(
                            id="store-s1",
                            category="Store",
                            code="S1",
                            name="Store One",
                            active=True,
                            attributes={},
                        ),
                        FoundationReference(
                            id="store-banner-s1",
                            category="StoreBanner",
                            code="S1",
                            name="Store One Banner",
                            active=True,
                            attributes={"oracle_banner_id": "1001"},
                        ),
                    ]
                )
                await db.flush()
                result = await service.ingest(
                    db,
                    "POS",
                    "chain-delivery",
                    [
                        {
                            "source_record_id": "default-chain",
                            "event_time": "2026-10-01T10:00:00Z",
                            "record_type": "Sale",
                            "amount": "10.00",
                            "store_id": "S1",
                        },
                        {
                            "source_record_id": "source-chain",
                            "event_time": "2026-10-01T11:00:00Z",
                            "record_type": "Sale",
                            "amount": "12.00",
                            "store_id": "S1",
                            "chain_id": "SECONDARY",
                            "banner_id": "2002",
                        },
                    ],
                )
                transactions = (
                    await db.execute(
                        select(CanonicalTransaction).order_by(CanonicalTransaction.id)
                    )
                ).scalars().all()
                by_amount = {
                    str(transaction.signed_amount): transaction.chain_id
                    for transaction in transactions
                }
                assert result["canonical_created"] == 2
                assert by_amount == {"10.00": "PRIMARY", "12.00": "SECONDARY"}
                banner_by_amount = {
                    str(transaction.signed_amount): transaction.banner_id
                    for transaction in transactions
                }
                assert banner_by_amount == {"10.00": "1001", "12.00": "2002"}
        finally:
            await engine.dispose()

    asyncio.run(run())
