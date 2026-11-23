"""Load or remove the demonstration foundation data used for testing.

Sales Audit is not the master for stores, items, tenders or tax codes; real reference data arrives
through the Imports screen from Shopify, an ERP or RMS. The demonstration rows (scenario and QA
stores, QA items, test tenders and tax codes) are kept out of the application by default and are
loaded here only when a test environment needs them.

    python -m apps.development.seed_demo_foundation            # add or refresh the demo rows
    python -m apps.development.seed_demo_foundation --remove   # delete exactly those rows again

Rows are matched on category and code, so running it twice changes nothing.
"""

import asyncio
import json
import sys
import uuid
from pathlib import Path

from database import async_session
from sqlalchemy import select

from apps.controls.foundation.models import FoundationReference

DATA = Path(__file__).with_name("demo_foundation.json")
ACTOR = "demo-foundation-seed"


def demo_rows() -> list[dict]:
    return json.loads(DATA.read_text())


async def load(db, rows: list[dict]) -> tuple[int, int]:
    existing = {
        (row.category, row.code): row
        for row in (await db.execute(select(FoundationReference))).scalars()
    }
    created = updated = 0
    for item in rows:
        row = existing.get((item["category"], item["code"]))
        if row is None:
            db.add(
                FoundationReference(
                    id=str(uuid.uuid4()),
                    category=item["category"],
                    code=item["code"],
                    name=item["name"],
                    active=item["active"],
                    attributes=item["attributes"],
                    updated_by=ACTOR,
                )
            )
            created += 1
        else:
            row.name, row.active, row.attributes = item["name"], item["active"], item["attributes"]
            row.updated_by = ACTOR
            updated += 1
    return created, updated


async def remove(db, rows: list[dict]) -> int:
    keys = {(item["category"], item["code"]) for item in rows}
    removed = 0
    for row in (await db.execute(select(FoundationReference))).scalars():
        if (row.category, row.code) in keys:
            await db.delete(row)
            removed += 1
    return removed


async def main(argv: list[str]) -> None:
    rows = demo_rows()
    async with async_session() as db:
        if "--remove" in argv:
            print(f"Removed {await remove(db, rows)} demo foundation rows")
        else:
            created, updated = await load(db, rows)
            print(f"Demo foundation rows: {created} created, {updated} refreshed")
        await db.commit()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
