"""Which stored transactions count in sales audit."""

from sqlalchemy import and_, exists, func, or_

from apps.ingest.models import RegisterEvent
from apps.ingest.pos_formats.standard import POST_VOID
from apps.transactions.models import CanonicalTransaction

EXCLUDED_DISPOSITIONS = ("Duplicate", "Deleted")


def post_voided():
    """SQL predicate: a post void on the same store day names this transaction as its original.

    Read from the register events each time, so it holds whichever of the two arrives first and follows
    approved corrections to the post void's original register or transaction number.
    """
    return exists().where(
        RegisterEvent.event_type == POST_VOID,
        RegisterEvent.store_id == CanonicalTransaction.store_id,
        RegisterEvent.business_date == CanonicalTransaction.business_date,
        func.coalesce(RegisterEvent.original_register_id, RegisterEvent.register_id)
        == CanonicalTransaction.register_id,
        or_(
            RegisterEvent.original_transaction_number == CanonicalTransaction.transaction_number,
            # Workstation-prefixed numbers are stored with their leading zeros.
            RegisterEvent.original_transaction_number
            == func.ltrim(CanonicalTransaction.transaction_number, "0"),
        ),
    )


def counts_in_audit():
    """SQL predicate for transactions that belong in totals, summaries, matching and exports.

    Duplicate copies, deleted transactions and post-voided originals stay on file as evidence only.
    """
    return and_(CanonicalTransaction.disposition.not_in(EXCLUDED_DISPOSITIONS), ~post_voided())
