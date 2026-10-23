"""Return and refund lineage calculations for transaction detail views."""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from apps.ingest.models import SourceRecord
from apps.security import scope
from apps.transactions.limits import MAX_RELATED_RETURNS, MAX_RETURN_ITEM_ROWS
from apps.transactions.models import CanonicalTransaction, TransactionLine


def fmt_qty(q) -> str:
    return format(Decimal(q).normalize(), "f")


async def return_context(
    db,
    tx: CanonicalTransaction,
    *,
    user: dict | None = None,
    item_offset: int = 0,
    item_limit: int = MAX_RETURN_ITEM_ROWS,
    return_offset: int = 0,
    return_limit: int = MAX_RELATED_RETURNS,
) -> dict:
    """For a return: the sale it reverses and how much of each item came back. For a sale: the returns made against it."""
    if tx.transaction_type == "Return":
        original_query = (
            select(CanonicalTransaction, SourceRecord)
            .outerjoin(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
            .where(CanonicalTransaction.id == tx.original_transaction_id)
        )
        if user is not None:
            original_query = scope.restrict(
                original_query, user, CanonicalTransaction.store_id
            )
        original = (
            (
                await db.execute(
                    original_query
                )
            ).first()
            if tx.original_transaction_id
            else None
        )
        original_store_id = (
            await db.scalar(
                select(CanonicalTransaction.store_id).where(
                    CanonicalTransaction.id == tx.original_transaction_id
                )
            )
            if tx.original_transaction_id and original is None
            else None
        )
        original_restricted = bool(
            user is not None
            and original_store_id
            and not scope.store_allowed(user, original_store_id)
        )
        cross_store_candidates = []
        cross_store_candidates_truncated = False
        if original is None and not original_restricted and tx.original_reference:
            return_source_system = (
                await db.execute(
                    select(SourceRecord.source_system).where(SourceRecord.id == tx.source_record_id)
                )
            ).scalar_one_or_none()
            candidate_rows = []
            if return_source_system:
                candidate_query = (
                    select(CanonicalTransaction, SourceRecord.source_record_id)
                    .join(SourceRecord, CanonicalTransaction.source_record_id == SourceRecord.id)
                    .where(
                        CanonicalTransaction.transaction_type == "Sale",
                        CanonicalTransaction.store_id != tx.store_id,
                        SourceRecord.source_system == return_source_system,
                        or_(
                            SourceRecord.source_record_id == tx.original_reference,
                            CanonicalTransaction.payment_reference == tx.original_reference,
                        ),
                    )
                )
                if user is not None:
                    candidate_query = scope.restrict(
                        candidate_query, user, CanonicalTransaction.store_id
                    )
                candidate_rows = (
                    await db.execute(
                        candidate_query.order_by(
                            CanonicalTransaction.event_timestamp, CanonicalTransaction.id
                        ).limit(6)
                    )
                ).all()
            cross_store_candidates_truncated = len(candidate_rows) > 5
            cross_store_candidates = [
                {
                    "id": row[0].id,
                    "store_id": row[0].store_id,
                    "business_date": row[0].business_date,
                    "amount": row[0].signed_amount,
                    "currency": row[0].currency,
                    "source_record_id": row[1],
                }
                for row in candidate_rows[:5]
            ]
        current_items = (
            select(
                TransactionLine.item_code.label("item_code"),
                func.sum(func.abs(TransactionLine.quantity)).label("quantity"),
                func.max(TransactionLine.description).label("description"),
                func.max(TransactionLine.return_reason).label("return_reason"),
            )
            .where(TransactionLine.transaction_id == tx.id)
            .group_by(TransactionLine.item_code)
            .subquery()
        )
        sold_items = None
        return_history_limited = False
        if original:
            sold_items = (
                select(
                    TransactionLine.item_code.label("item_code"),
                    func.sum(func.abs(TransactionLine.quantity)).label("quantity"),
                )
                .where(TransactionLine.transaction_id == original[0].id)
                .group_by(TransactionLine.item_code)
                .subquery()
            )
            prior_return_totals = (
                select(
                    TransactionLine.item_code.label("item_code"),
                    func.sum(func.abs(TransactionLine.quantity)).label("quantity"),
                )
                .join(
                    CanonicalTransaction, CanonicalTransaction.id == TransactionLine.transaction_id
                )
                .where(
                    CanonicalTransaction.original_transaction_id == original[0].id,
                    CanonicalTransaction.id != tx.id,
                )
                .group_by(TransactionLine.item_code)
                .subquery()
            )
            if user is not None:
                all_prior_returns = select(CanonicalTransaction).where(
                    CanonicalTransaction.original_transaction_id == original[0].id,
                    CanonicalTransaction.id != tx.id,
                    CanonicalTransaction.transaction_type == "Return",
                )
                visible_prior_returns = scope.restrict(
                    all_prior_returns, user, CanonicalTransaction.store_id
                )
                all_prior_count = await db.scalar(
                    select(func.count()).select_from(all_prior_returns.subquery())
                )
                visible_prior_count = await db.scalar(
                    select(func.count()).select_from(visible_prior_returns.subquery())
                )
                return_history_limited = visible_prior_count < all_prior_count
            current_query = current_items.outerjoin(
                sold_items, sold_items.c.item_code == current_items.c.item_code
            ).outerjoin(
                prior_return_totals, prior_return_totals.c.item_code == current_items.c.item_code
            )
            over_returned_query = (
                select(func.count())
                .select_from(current_query)
                .where(
                    or_(
                        sold_items.c.item_code.is_(None),
                        func.coalesce(prior_return_totals.c.quantity, 0) + current_items.c.quantity
                        > sold_items.c.quantity,
                    )
                )
            )
            over_returned = bool((await db.execute(over_returned_query)).scalar_one())
        else:
            prior_return_totals = None
            current_query = current_items
            over_returned = False

        current_query = select(current_items)
        if sold_items is not None:
            current_query = select(
                current_items.c.item_code,
                current_items.c.quantity,
                current_items.c.description,
                current_items.c.return_reason,
                sold_items.c.quantity.label("sold_quantity"),
                prior_return_totals.c.quantity.label("prior_quantity"),
            ).select_from(
                current_items.outerjoin(
                    sold_items, sold_items.c.item_code == current_items.c.item_code
                ).outerjoin(
                    prior_return_totals,
                    prior_return_totals.c.item_code == current_items.c.item_code,
                )
            )
        current_item_count = await db.scalar(
            select(func.count()).select_from(current_items)
        )
        current_rows = (
            await db.execute(
                current_query.order_by(current_items.c.item_code)
                .offset(item_offset)
                .limit(item_limit + 1)
            )
        ).all()
        items_truncated = len(current_rows) > item_limit
        items = []
        for row in current_rows[:item_limit]:
            sold_q = row.sold_quantity if sold_items is not None else None
            before = row.prior_quantity or Decimal("0") if sold_items is not None else Decimal("0")
            now = row.quantity
            items.append(
                {
                    "item_code": row.item_code,
                    "description": row.description,
                    "returned_qty": fmt_qty(now),
                    "sold_qty": None if sold_q is None else fmt_qty(sold_q),
                    "already_returned_qty": fmt_qty(before),
                    "reason": row.return_reason or tx.return_reason,
                    "over_returned": original is not None
                    and (sold_q is None or before + now > sold_q),
                }
            )
        return {
            "is_return": True,
            "original_reference": tx.original_reference,
            "original_restricted": original_restricted,
            "return_history_limited": return_history_limited,
            "reason": tx.return_reason,
            "original": None
            if not original
            else {
                "id": original[0].id,
                "store_id": original[0].store_id,
                "business_date": original[0].business_date,
                "amount": original[0].signed_amount,
                "currency": original[0].currency,
                "source_record_id": original[1].source_record_id if original[1] else None,
            },
            "cross_store_candidates": cross_store_candidates,
            "cross_store_candidates_truncated": cross_store_candidates_truncated,
            "items": items,
            "items_truncated": items_truncated,
            "items_offset": item_offset,
            "items_total": int(current_item_count or 0),
            "over_returned": over_returned,
        }
    base_returns = select(CanonicalTransaction).where(
            CanonicalTransaction.original_transaction_id == tx.id,
            CanonicalTransaction.transaction_type == "Return",
        )
    return_count = await db.scalar(
        select(func.count()).select_from(base_returns.subquery())
    )
    visible_returns = base_returns
    if user is not None:
        visible_returns = scope.restrict(visible_returns, user, CanonicalTransaction.store_id)
    visible_return_count = await db.scalar(
        select(func.count()).select_from(visible_returns.subquery())
    )
    rets = (
        (
            await db.execute(
                visible_returns
                .order_by(CanonicalTransaction.event_timestamp, CanonicalTransaction.id)
                .offset(return_offset)
                .limit(return_limit + 1)
            )
        )
        .scalars()
        .all()
    )
    returns_truncated = len(rets) > return_limit
    rets = rets[:return_limit]
    return_ids = [item.id for item in rets]
    return_lines: dict[str, list[TransactionLine]] = defaultdict(list)
    return_lines_truncated: set[str] = set()
    return_line_counts = {}
    if return_ids:
        return_line_counts = dict(
            (
                await db.execute(
                    select(TransactionLine.transaction_id, func.count())
                    .where(TransactionLine.transaction_id.in_(return_ids))
                    .group_by(TransactionLine.transaction_id)
                )
            ).all()
        )
        ranked_lines = (
            select(
                TransactionLine,
                func.row_number()
                .over(
                    partition_by=TransactionLine.transaction_id,
                    order_by=(TransactionLine.line_no, TransactionLine.id),
                )
                .label("row_number"),
            )
            .where(TransactionLine.transaction_id.in_(return_ids))
            .subquery()
        )
        ranked_line = aliased(TransactionLine, ranked_lines)
        line_rows = (
            await db.execute(
                select(ranked_line, ranked_lines.c.row_number)
                .where(
                    ranked_lines.c.row_number <= MAX_RETURN_ITEM_ROWS + 1,
                )
                .order_by(ranked_line.transaction_id, ranked_line.line_no, ranked_line.id)
            )
        ).all()
        for line, row_number in line_rows:
            if row_number > MAX_RETURN_ITEM_ROWS:
                return_lines_truncated.add(line.transaction_id)
            else:
                return_lines[line.transaction_id].append(line)
    out = []
    for r in rets:
        rl = return_lines[r.id]
        out.append(
            {
                "id": r.id,
                "business_date": r.business_date,
                "amount": r.signed_amount,
                "currency": r.currency,
                "reason": r.return_reason,
                "status": r.reconciliation_status,
                "items": [
                    {"item_code": line.item_code, "quantity": fmt_qty(abs(line.quantity))}
                    for line in rl
                ],
                "items_truncated": r.id in return_lines_truncated,
                "item_count": return_line_counts.get(r.id, 0),
            }
        )
    return {
        "is_return": False,
        "returns": out,
        "returns_truncated": returns_truncated,
        "returns_access_limited": visible_return_count < return_count,
        "returns_offset": return_offset,
        "returns_total": int(visible_return_count or 0),
    }
