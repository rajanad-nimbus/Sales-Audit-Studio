"""Human disposition for Shopify orders that only look like duplicates."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from integrations.ontology import nimbus
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import EvidenceSnapshot, ExceptionTransaction, ValidationObligation, Workflow
from apps.cases.models import Exception as DBException
from apps.cases.service import locked_scoped_case
from apps.ingest.audit_rules import load_lines
from apps.ingest.common import LINEAGE
from apps.ingest.models import SourceRecord
from apps.ingest.shopify.duplicates import (
    POSSIBLE_DUPLICATE_WINDOW,
    SETTLED_ELSEWHERE,
    _utc,
    nearby_orders,
    order_payloads,
)
from apps.security.authentication import require_role
from apps.transactions.models import CanonicalTransaction

router = APIRouter()


class DistinctOrderDecision(BaseModel):
    transaction_ids: list[str] = Field(min_length=2, max_length=2)
    confirmation_reference: str = Field(min_length=1, max_length=255)
    rationale: str = Field(min_length=10, max_length=2000)


@router.get("/api/cases/{case_id}/shopify-duplicates/candidates")
async def shopify_duplicate_candidates(
    case_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance")),
):
    case = await locked_scoped_case(db, case_id, user)
    exceptions = (
        (
            await db.execute(
                select(DBException).where(
                    DBException.case_id == case_id,
                    DBException.exception_type == "SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    DBException.status.in_(("Open", "In Review", "Pending Validation")),
                )
            )
        )
        .scalars()
        .all()
    )
    linked_ids = (
        (
            await db.execute(
                select(ExceptionTransaction.transaction_id).where(
                    ExceptionTransaction.exception_id.in_([row.id for row in exceptions])
                )
            )
        )
        .scalars()
        .all()
    )
    flagged = (
        (
            await db.execute(
                select(CanonicalTransaction).where(
                    CanonicalTransaction.id.in_(linked_ids),
                    CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                    CanonicalTransaction.transaction_type == "Order",
                    CanonicalTransaction.store_id == case.store_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not flagged:
        return {"pairs": []}
    candidates = await nearby_orders(db, flagged)
    known = {**candidates, **{order.id: order for order in flagged}}
    payloads = await order_payloads(db, known.values())
    lines = await load_lines(db, list(known))

    def signature(order):
        payload = payloads.get(order.id, {})
        customer = payload.get("customer_id")
        if not customer or payload.get("financial_status") in SETTLED_ELSEWHERE:
            return None
        items = tuple(
            sorted((line.item_code, str(abs(line.quantity))) for line in lines.get(order.id, []))
        )
        return (order.store_id, order.currency, order.signed_amount, str(customer), items)

    pairs = []
    for order in flagged:
        key = signature(order)
        if key is None:
            continue
        for other in candidates.values():
            earlier = (_utc(other.event_timestamp), other.id) < (
                _utc(order.event_timestamp),
                order.id,
            )
            if (
                other.id != order.id
                and other.payment_reference != order.payment_reference
                and signature(other) == key
                and earlier
                and _utc(order.event_timestamp) - _utc(other.event_timestamp)
                <= POSSIBLE_DUPLICATE_WINDOW
            ):
                pair = sorted((order, other), key=lambda tx: (tx.event_timestamp, tx.id))
                pairs.append(
                    {
                        "transaction_ids": [tx.id for tx in pair],
                        "labels": [
                            f"{tx.payment_reference or tx.source_record_id} · {tx.event_timestamp.isoformat()} · {tx.currency} {tx.signed_amount}"
                            for tx in pair
                        ],
                    }
                )
    return {"pairs": pairs}


def pair_key(records: list[SourceRecord]) -> str:
    versions = sorted((record.id, record.payload_hash) for record in records)
    return hashlib.sha256(json.dumps(versions, separators=(",", ":")).encode()).hexdigest()


async def record_distinct_order_decision(db, case_id: str, body: DistinctOrderDecision, user: dict):
    case = await locked_scoped_case(db, case_id, user)
    exceptions = (
        (
            await db.execute(
                select(DBException).where(
                    DBException.case_id == case_id,
                    DBException.exception_type == "SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    DBException.status.in_(("Open", "In Review", "Pending Validation")),
                )
            )
        )
        .scalars()
        .all()
    )
    tx_rows = (
        await db.execute(
            select(CanonicalTransaction, SourceRecord)
            .join(SourceRecord, SourceRecord.id == CanonicalTransaction.source_record_id)
            .where(
                CanonicalTransaction.id.in_(body.transaction_ids),
                CanonicalTransaction.source_lineage == LINEAGE["Shopify"],
                CanonicalTransaction.transaction_type == "Order",
                CanonicalTransaction.store_id == case.store_id,
            )
        )
    ).all()
    if len({tx.id for tx, _ in tx_rows}) != 2:
        raise HTTPException(status_code=422, detail="Select two Shopify orders from this store")
    linked_ids = set(
        (
            await db.execute(
                select(ExceptionTransaction.transaction_id)
                .join(DBException, DBException.id == ExceptionTransaction.exception_id)
                .where(DBException.id.in_([row.id for row in exceptions]))
            )
        ).scalars()
    )
    if not linked_ids.intersection(body.transaction_ids):
        raise HTTPException(
            status_code=422,
            detail="At least one selected order must be linked to the possible-duplicate exception",
        )
    transactions = [tx for tx, _ in tx_rows]
    if (
        transactions[0].payment_reference == transactions[1].payment_reference
        or transactions[0].currency != transactions[1].currency
        or transactions[0].signed_amount != transactions[1].signed_amount
        or abs((transactions[0].event_timestamp - transactions[1].event_timestamp).total_seconds())
        > 600
    ):
        raise HTTPException(
            status_code=422, detail="Selected orders do not match the possible-duplicate criteria"
        )
    payloads = await order_payloads(db, transactions)
    lines = await load_lines(db, [transaction.id for transaction in transactions])
    customers = [
        payloads.get(transaction.id, {}).get("customer_id") for transaction in transactions
    ]
    item_signatures = [
        tuple(sorted((line.item_code, str(abs(line.quantity))) for line in lines.get(tx.id, [])))
        for tx in transactions
    ]
    if (
        not customers[0]
        or customers[0] != customers[1]
        or item_signatures[0] != item_signatures[1]
        or any(
            payloads.get(tx.id, {}).get("financial_status") in SETTLED_ELSEWHERE
            for tx in transactions
        )
    ):
        raise HTTPException(
            status_code=422,
            detail="Selected orders do not match the customer and basket duplicate criteria",
        )
    records = [source for _, source in tx_rows]
    key = pair_key(records)
    now = datetime.now(UTC)
    actor = user.get("email") or user.get("user") or "unknown"
    for exception in exceptions:
        linked = (
            (
                await db.execute(
                    select(ExceptionTransaction.transaction_id).where(
                        ExceptionTransaction.exception_id == exception.id,
                        ExceptionTransaction.transaction_id.in_(body.transaction_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not linked:
            continue
        prior_status = exception.status
        exception.status = "Superseded"
        db.add(
            EvidenceSnapshot(
                id=str(uuid4()),
                case_id=case_id,
                exception_id=exception.id,
                evidence_type="Shopify customer-confirmed distinct orders",
                evidence_status="Complete",
                source_system="Shopify",
                evidence_data={
                    "transaction_ids": sorted(body.transaction_ids),
                    "source_record_ids": sorted(record.id for record in records),
                    "payload_hashes": sorted(record.payload_hash for record in records),
                    "confirmation_reference": body.confirmation_reference,
                    "rationale": body.rationale,
                },
                retrieved_at=now,
                staleness_threshold=0,
            )
        )
        db.add(
            AuditEvent(
                id=str(uuid4()),
                event_type="SHOPIFY_DUPLICATE_DISTINCT_CONFIRMED",
                actor=str(actor),
                object_type="ShopifyDuplicatePair",
                object_id=key,
                case_id=case_id,
                action_description="Human confirmed the Shopify orders are distinct",
                before_state={"exception_status": prior_status},
                after_state={
                    "decision": "distinct",
                    "transaction_ids": sorted(body.transaction_ids),
                    "source_record_ids": sorted(record.id for record in records),
                    "payload_hashes": sorted(record.payload_hash for record in records),
                    "confirmation_reference": body.confirmation_reference,
                    "rationale": body.rationale,
                },
                created_at=now,
            )
        )
    remaining = (
        (
            await db.execute(
                select(DBException.id).where(
                    DBException.case_id == case_id,
                    DBException.status.not_in(("Resolved", "Superseded", "Closed")),
                )
            )
        )
        .scalars()
        .first()
    )
    if remaining is None:
        case.status = "Closed"
        exception_types = set(
            (
                await db.execute(
                    select(DBException.exception_type).where(DBException.case_id == case_id)
                )
            ).scalars()
        )
        if exception_types == {"SHOPIFY_POSSIBLE_DUPLICATE_ORDER"}:
            validations = (
                await db.execute(
                    select(ValidationObligation, Workflow)
                    .join(Workflow, Workflow.id == ValidationObligation.workflow_id)
                    .where(
                        ValidationObligation.case_id == case_id,
                        ValidationObligation.status != "Complete",
                    )
                    .with_for_update()
                )
            ).all()
            if any(
                obligation.status != "Pending" or workflow.state not in {"Reported", "Executed"}
                for obligation, workflow in validations
            ):
                raise HTTPException(
                    status_code=409,
                    detail="The case validation workflow is no longer awaiting this duplicate review",
                )
            for obligation, workflow in validations:
                obligation.status = "Complete"
                obligation.verification_result = "Verified"
                workflow.state = "Completed"
                workflow.current_step = "Closed"
                nimbus.audit(
                    db,
                    "VALIDATION_VERIFIED",
                    case_id,
                    "ValidationObligation",
                    obligation.id,
                    "Possible Shopify duplicate resolved by customer-confirmed distinct-order review",
                    actor=str(actor),
                    after={
                        "decision": "distinct",
                        "transaction_ids": sorted(body.transaction_ids),
                        "source_record_ids": sorted(record.id for record in records),
                        "payload_hashes": sorted(record.payload_hash for record in records),
                        "confirmation_reference": body.confirmation_reference,
                        "rationale": body.rationale,
                    },
                )
    await db.commit()
    return {"case_id": case_id, "status": case.status, "decision": "distinct", "pair_key": key}


@router.post("/api/cases/{case_id}/shopify-duplicates/confirm-distinct")
async def confirm_shopify_orders_distinct(
    case_id: str,
    body: DistinctOrderDecision,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_role("analyst", "finance")),
):
    return await record_distinct_order_decision(db, case_id, body, user)
