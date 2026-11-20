"""Read-only API for agent observability (runs, tokens, tools, failures) and evaluation (quality of the work)."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents import observability
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/agent")
READERS = ("analyst", "finance", "it", "admin")


@router.get("/observability")
async def get_observability(
    days: int = Query(14, ge=1, le=90),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*READERS)),
):
    return await observability.observability(db, days, recent=limit, offset=offset)


@router.get("/runs/{run_id}")
async def get_run(
    run_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role(*READERS))
):
    found = await observability.run_detail(db, run_id)
    if not found:
        raise HTTPException(404, "Run not found")
    return found


@router.get("/evaluation")
async def get_evaluation(
    days: int = Query(90, ge=7, le=365),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role(*READERS)),
):
    return await observability.evaluation(db, days)
