"""A transaction's business date is set at receipt and never changes.

Rows that belong to a transaction (lines, tenders, taxes, discounts, adjustments, exception links,
register-event adjustments) carry a copy of it, and a linked return carries its sale's. Every insert
fills the copy here, so no insert site can forget it; nothing may change it afterwards. Postgres also
refuses the update itself (migration 0187).
"""

from model_base import Base
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session


class BusinessDateChanged(ValueError):
    """A business date is fixed once received; a move to another day is a reversal plus a new row."""


def _parent_class(name: str):
    return Base.registry._class_registry[name]


def _lookup(session: Session, pending: dict, cls, row_id):
    """The row, whether it is already stored or still waiting in this flush."""
    return pending.get((cls, row_id)) or session.get(cls, row_id)


def _copy_from_parent(session: Session, pending: dict, obj) -> None:
    parent_name, fk = type(obj).business_date_parent
    parent_id = getattr(obj, fk)
    if parent_id is None:
        return
    parent = _lookup(session, pending, _parent_class(parent_name), parent_id)
    if parent is not None:
        obj.business_date = parent.business_date


def _fixed(obj, names: tuple[str, ...]) -> None:
    state = inspect(obj)
    for name in names:
        history = state.attrs[name].history
        if history.has_changes() and any(v is not None for v in history.deleted or ()):
            raise BusinessDateChanged(f"{type(obj).__name__}.{name} cannot change after receipt")


@event.listens_for(Session, "before_flush")
def set_and_protect_business_dates(session: Session, _context, _instances) -> None:
    transaction_class = _parent_class("CanonicalTransaction")
    event_class = _parent_class("RegisterEvent")
    pending = {
        (type(o), o.id): o for o in session.new if isinstance(o, (transaction_class, event_class))
    }
    with session.no_autoflush:
        for obj in list(session.new):
            if hasattr(type(obj), "business_date_parent") and obj.business_date is None:
                _copy_from_parent(session, pending, obj)
        for obj in list(session.new) + list(session.dirty):
            if isinstance(obj, transaction_class) and obj.original_transaction_id:
                if obj.original_business_date is None:
                    sale = _lookup(session, pending, transaction_class, obj.original_transaction_id)
                    if sale is not None:
                        obj.original_business_date = sale.business_date
        for obj in session.dirty:
            if isinstance(obj, transaction_class):
                _fixed(obj, ("business_date", "original_business_date"))
            elif hasattr(type(obj), "business_date_parent"):
                _fixed(obj, ("business_date",))
