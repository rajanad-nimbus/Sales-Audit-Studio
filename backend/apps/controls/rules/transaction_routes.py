"""Transaction audit rules, read from Ontology Studio (read-only)."""

from typing import Annotated

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.controls.rules.ontology_view import (
    controls,
    filter_rules,
    read_only,
    transaction_rule_view,
)
from apps.ingest.audit_rules import run_configured_transaction_rules
from apps.security.authentication import require_role
from apps.transactions.models import CanonicalTransaction

router = APIRouter(prefix="/api/transaction-audit-rules", tags=["Transaction audit rules"])
READERS = ("finance", "it", "analyst", "admin")
WRITERS = ("finance", "it", "admin")
PREVIEW_LIMIT = 5000


@router.get("")
async def list_transaction_rules(
    q: Annotated[str | None, Query(max_length=100)] = None,
    record_type: Annotated[str | None, Query(max_length=50)] = None,
    error_code: Annotated[str | None, Query(max_length=64)] = None,
    location_trait: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[str | None, Query(max_length=24)] = None,
    _: dict = Depends(require_role(*READERS)),
):
    current = controls()
    return filter_rules(
        [
            transaction_rule_view(rule, current.release_id, current.release_version)
            for rule in current.transaction_rules
        ],
        q=q,
        record_type=record_type,
        error_code=error_code,
        location_trait=location_trait,
        status=status,
    )


@router.get("/package")
async def export_transaction_rule_package(_: dict = Depends(require_role(*READERS))):
    current = controls()
    return {
        "format": "zetsa.transaction-audit-rules",
        "version": 1,
        "ontology_release": current.release_id,
        "rules": [
            transaction_rule_view(rule, current.release_id, current.release_version)
            for rule in current.transaction_rules
        ],
    }


@router.get("/{rule_id}/preview")
async def preview_transaction_rule(
    rule_id: str,
    business_date: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
    store_id: Annotated[str | None, Query(max_length=50)] = None,
    db: AsyncSession = Depends(get_db),
    _: dict = Depends(require_role(*WRITERS)),
):
    """Dry run: which transactions this rule would flag for one business date. Writes nothing."""
    current = controls()
    rule = next((r for r in current.transaction_rules if r.id == rule_id), None)
    if rule is None:
        raise HTTPException(status_code=404, detail="Transaction rule not found")
    query = select(CanonicalTransaction).where(CanonicalTransaction.business_date == business_date)
    if store_id:
        query = query.where(CanonicalTransaction.store_id == store_id)
    transactions = list((await db.execute(query.limit(PREVIEW_LIMIT + 1))).scalars())
    truncated = len(transactions) > PREVIEW_LIMIT
    transactions = transactions[:PREVIEW_LIMIT]
    hits: list[dict] = []

    def flag(error_code, amount, transaction=None, **kwargs):
        hits.append(
            {
                "error_code": error_code,
                "amount": str(amount),
                "transaction_id": getattr(transaction, "id", None),
                "store_id": getattr(transaction, "store_id", None) or kwargs.get("store_id"),
            }
        )

    await run_configured_transaction_rules(
        db,
        transactions,
        flag,
        business_date=business_date,
        store_ids={store_id} if store_id else None,
        only_rule_ids={rule_id},
    )
    await db.rollback()
    return {
        "rule_id": rule_id,
        "business_date": business_date,
        "transactions_checked": len(transactions),
        "truncated": truncated,
        "would_raise": len(hits),
        "hits": hits[:100],
    }


@router.post("")
async def create_transaction_rule(_: dict = Depends(require_role(*WRITERS))):
    raise read_only()


@router.post("/import/preview")
async def preview_transaction_rule_package(_: dict = Depends(require_role(*WRITERS))):
    raise read_only()


@router.post("/import/apply")
async def import_transaction_rule_package(_: dict = Depends(require_role(*WRITERS))):
    raise read_only()


@router.put("/{rule_id}")
async def update_transaction_rule(rule_id: str, _: dict = Depends(require_role(*WRITERS))):
    raise read_only()


@router.post("/{rule_id}/{action}")
async def change_transaction_rule_state(
    rule_id: str, action: str, _: dict = Depends(require_role(*WRITERS))
):
    raise read_only()
