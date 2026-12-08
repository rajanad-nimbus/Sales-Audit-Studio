#!/bin/sh
# Adds the end-to-end test stores (stores.json) to Foundation Data with the project's own demo-seed code.
# Stores are ERP-owned, so this is the sanctioned route for test environments. Safe to repeat.
cd "$(dirname "$0")" && docker exec -i zetsa_backend python -c "
import asyncio, json, sys
from database import async_session
from apps.development.seed_demo_foundation import load
async def main():
    rows = json.load(sys.stdin)
    async with async_session() as db:
        print('created, refreshed:', await load(db, rows)); await db.commit()
asyncio.run(main())" < stores.json
