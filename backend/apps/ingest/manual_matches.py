"""Proposal and review workflows for manual reconciliation matches."""

import logging
import uuid

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology.nimbus import audit
from model_base import utcnow
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.ingest.contracts import ManualMatchRequest
from apps.ingest.models import ReconciliationMatch
from apps.security import scope
from apps.security.authentication import require_role
from apps.transactions.models import CanonicalTransaction

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/reconciliation/matches")
async def list_manual_matches(
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    query = select(ReconciliationMatch).order_by(
        ReconciliationMatch.created_at.desc(), ReconciliationMatch.id.desc()
    )
    if status:
        query = query.where(ReconciliationMatch.status == status)
    stores = scope.allowed_stores(user)
    if stores is not None:
        if not stores:
            return []
        query = query.where(ReconciliationMatch.store_id.in_(stores))
    rows = (await db.execute(query.limit(100))).scalars().all()
    transaction_ids = {
        transaction_id
        for row in rows
        if isinstance(row.transaction_ids, list)
        for transaction_id in row.transaction_ids
        if isinstance(transaction_id, str)
    }
    transactions = (
        (
            await db.execute(
                select(CanonicalTransaction).where(CanonicalTransaction.id.in_(transaction_ids))
            )
        )
        .scalars()
        .all()
        if transaction_ids
        else []
    )
    transactions_by_id = {transaction.id: transaction for transaction in transactions}
    for transaction in transactions:
        scope.require_store(user, transaction.store_id)
    return [
        {
            "id": row.id,
            "transaction_ids": row.transaction_ids,
            "transactions": [
                {
                    "id": transaction.id,
                    "source_lineage": transaction.source_lineage,
                    "transaction_type": transaction.transaction_type,
                    "amount": transaction.signed_amount,
                    "currency": transaction.currency,
                    "payment_reference": transaction.payment_reference,
                    "settlement_reference": transaction.settlement_reference,
                    "reconciliation_status": transaction.reconciliation_status,
                }
                for transaction_id in row.transaction_ids
                if (transaction := transactions_by_id.get(transaction_id)) is not None
            ]
            if isinstance(row.transaction_ids, list)
            else [],
            "source_totals": _source_totals(row.transaction_ids, transactions_by_id),
            "pos_processor_variance": _pos_processor_variance(
                row.transaction_ids, transactions_by_id
            ),
            "match_type": row.match_type,
            "status": row.status,
            "rationale": row.rationale,
            "proposed_by": row.proposed_by,
            "reviewed_by": row.reviewed_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def _source_totals(transaction_ids, transactions_by_id):
    totals = {}
    for transaction_id in transaction_ids if isinstance(transaction_ids, list) else []:
        transaction = transactions_by_id.get(transaction_id)
        if transaction is None:
            continue
        source = _source_label(transaction.source_lineage)
        totals[source] = totals.get(source, 0) + transaction.signed_amount
    return totals


def _source_label(source_lineage: str) -> str:
    lineage = source_lineage.casefold()
    if "pos" in lineage or "rtlog" in lineage:
        return "POS"
    if "processor" in lineage or "payment" in lineage or "card" in lineage:
        return "Processor"
    return source_lineage


def _pos_processor_variance(transaction_ids, transactions_by_id):
    totals = _source_totals(transaction_ids, transactions_by_id)
    if "POS" not in totals or "Processor" not in totals:
        return None
    return totals["POS"] - totals["Processor"]


async def authorized_match_transactions(
    db: AsyncSession, match: ReconciliationMatch, user: dict, *, lock: bool = False
) -> list[CanonicalTransaction]:
    ids = match.transaction_ids
    if (
        not isinstance(ids, list)
        or len(ids) < 2
        or any(not isinstance(item, str) for item in ids)
        or len(set(ids)) != len(ids)
    ):
        raise HTTPException(status_code=409, detail="Match transaction references are invalid")
    query = (
        select(CanonicalTransaction)
        .where(CanonicalTransaction.id.in_(ids))
        .order_by(CanonicalTransaction.id)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    rows = (await db.execute(query)).scalars().all()
    if len(rows) != len(ids):
        raise HTTPException(status_code=409, detail="Match source records are no longer available")
    for row in rows:
        scope.require_store(user, row.store_id)
    if len({row.store_id for row in rows}) != 1 or len({row.currency for row in rows}) != 1:
        raise HTTPException(
            status_code=409, detail="Match transactions must use one store and one currency"
        )
    return list(rows)


@router.post("/api/reconciliation/matches")
async def propose_manual_match(
    body: ManualMatchRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("finance", "it")),
):
    ids = list(dict.fromkeys(body.transaction_ids))
    if len(ids) < 2 or not body.rationale.strip():
        raise HTTPException(
            status_code=422, detail="At least two transactions and a rationale are required"
        )
    rows = (
        (await db.execute(select(CanonicalTransaction).where(CanonicalTransaction.id.in_(ids))))
        .scalars()
        .all()
    )
    if len(rows) != len(ids):
        raise HTTPException(status_code=404, detail="One or more transactions were not found")
    for row in rows:
        scope.require_store(user, row.store_id)
    if len({row.store_id for row in rows}) != 1 or len({row.currency for row in rows}) != 1:
        raise HTTPException(
            status_code=422, detail="Manual matches must use one store and one currency"
        )
    if any(row.reconciliation_status not in {"Unmatched", "Exception"} for row in rows):
        raise HTTPException(
            status_code=409, detail="One or more transactions have already been reconciled"
        )
    match = ReconciliationMatch(
        id=str(uuid.uuid4()),
        transaction_ids=ids,
        store_id=rows[0].store_id,
        match_type=body.match_type.strip() or "Manual Match",
        rationale=body.rationale.strip(),
        proposed_by=user["user"] or "ontology.user",
    )
    db.add(match)
    audit(
        db,
        "MANUAL_MATCH_PROPOSED",
        None,
        "ReconciliationMatch",
        match.id,
        "Manual reconciliation match proposed",
        actor=match.proposed_by,
    )
    await db.commit()
    return {"id": match.id, "status": match.status}


@router.post("/api/reconciliation/matches/{match_id}/approve")
async def approve_manual_match(
    match_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role("finance"))
):
    match = (
        await db.execute(select(ReconciliationMatch).where(ReconciliationMatch.id == match_id))
    ).scalar_one_or_none()
    if not match or match.status != "Proposed":
        raise HTTPException(status_code=409, detail="Proposed manual match not found")
    rows = await authorized_match_transactions(db, match, user, lock=True)
    if any(row.reconciliation_status not in {"Unmatched", "Exception"} for row in rows):
        raise HTTPException(
            status_code=409, detail="One or more transactions have already been reconciled"
        )
    claimed = (
        await db.execute(
            update(ReconciliationMatch)
            .where(ReconciliationMatch.id == match_id, ReconciliationMatch.status == "Proposed")
            .values(
                status="Approved", reviewed_by=user["user"] or "ontology.user", reviewed_at=utcnow()
            )
            .returning(ReconciliationMatch.id)
        )
    ).scalar_one_or_none()
    if not claimed:
        raise HTTPException(status_code=409, detail="Match was already reviewed")
    for row in rows:
        row.reconciliation_status, row.disposition = "Manually Matched", "Closed"
    audit(
        db,
        "MANUAL_MATCH_APPROVED",
        None,
        "ReconciliationMatch",
        match.id,
        "Manual reconciliation match approved",
        actor=match.reviewed_by,
    )
    await db.commit()
    try:
        from apps.exports.routes import auto_export_valid_transactions

        automatic_exports = await auto_export_valid_transactions(
            db,
            store_ids=sorted({row.store_id for row in rows}),
        )
    except Exception as exc:
        await db.rollback()
        logger.exception("Automatic transaction export could not start after manual match")
        automatic_exports = [{"preparation_error": type(exc).__name__}]
    return {"id": match.id, "status": match.status, "automatic_exports": automatic_exports}


@router.post("/api/reconciliation/matches/{match_id}/reject")
async def reject_manual_match(
    match_id: str, db: AsyncSession = Depends(get_db), user: dict = Depends(require_role("finance"))
):
    match = (
        await db.execute(select(ReconciliationMatch).where(ReconciliationMatch.id == match_id))
    ).scalar_one_or_none()
    if not match or match.status != "Proposed":
        raise HTTPException(status_code=409, detail="Proposed manual match not found")
    await authorized_match_transactions(db, match, user)
    claimed = (
        await db.execute(
            update(ReconciliationMatch)
            .where(ReconciliationMatch.id == match_id, ReconciliationMatch.status == "Proposed")
            .values(
                status="Rejected", reviewed_by=user["user"] or "ontology.user", reviewed_at=utcnow()
            )
            .returning(ReconciliationMatch.id)
        )
    ).scalar_one_or_none()
    if not claimed:
        raise HTTPException(status_code=409, detail="Match was already reviewed")
    audit(
        db,
        "MANUAL_MATCH_REJECTED",
        None,
        "ReconciliationMatch",
        match.id,
        "Manual reconciliation match rejected",
        actor=match.reviewed_by,
    )
    await db.commit()
    return {"id": match.id, "status": match.status}
