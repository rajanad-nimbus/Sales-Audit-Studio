"""Failed audit jobs for Finance and IT: list them, retry them. There is no skip."""

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request
from integrations.ontology.nimbus import audit
from sqlalchemy.ext.asyncio import AsyncSession

from apps.jobs import failed_audits
from apps.security.authentication import current_user

router = APIRouter(prefix="/api/audit-jobs")


async def finance_or_it(request: Request, user: dict = Depends(current_user)) -> dict:
    """Finance and IT only. Unlike other shared Finance-and-IT work, analysts are not let in."""
    if user["role"] not in ("finance", "it", "admin"):
        raise HTTPException(status_code=403, detail="Requires role: finance, it")
    return user


finance_or_it.roles = ("finance", "it")  # read by the test that compares endpoints with screens


@router.get("/failed")
async def list_failed_jobs(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(finance_or_it),
):
    """Failed jobs, with the error scrubbed of anything but its type."""
    rows = await failed_audits.failed_jobs(db, user)
    return {"items": rows, "truncated": len(rows) >= failed_audits.LIST_LIMIT}


@router.post("/{job_id}/retry")
async def retry_failed_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(finance_or_it),
):
    """Re-enqueue a failed job with its attempts reset and priority over ordinary jobs."""
    job = await failed_audits.retry_failed_job(db, job_id, user)
    audit(
        db,
        "AUDIT_JOB_RETRIED",
        None,
        "AuditJob",
        job_id,
        f"Retried failed {job['kind']} job for {job['store_id']} on {job['business_date']}",
        actor=user.get("user") or "system",
    )
    await db.commit()
    return job
