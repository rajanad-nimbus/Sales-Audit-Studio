"""Missing transaction numbers: a gap in a register's numbering means a transaction never arrived.

Registers number their transactions one after another through the business day. Sales and
returns, and register events such as voids and no-sales, all draw from that one sequence, so
the numbers seen across both should have no holes between the first and the last.
"""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select, tuple_, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from apps.audit.models import AuditEvent
from apps.cases.models import Case
from apps.ingest.common import LINEAGE
from apps.ingest.models import RegisterEvent
from apps.store_days.models import StoreDay
from apps.system.options import workstation_transaction_number_enabled
from apps.transactions.models import CanonicalTransaction

CODE = "MISSING_TRAN"
MAX_GAP_SPAN = 100_000  # a larger hole is a numbering reset, not missing transactions
CHUNK = 250


def missing_numbers(numbers: set[int]) -> list[int]:
    """Numbers absent between the lowest and highest seen, when the span is plausible."""
    if len(numbers) < 2:
        return []
    low, high = min(numbers), max(numbers)
    if high - low > MAX_GAP_SPAN:
        return []
    return [n for n in range(low + 1, high) if n not in numbers]


GAP_DISMISSED = "REGISTER_SEQUENCE_GAP_DISMISSED"
GAP_RESTORED = "REGISTER_SEQUENCE_GAP_RESTORED"
GAP_DECISION_EVENTS = (GAP_DISMISSED, GAP_RESTORED)


def gap_decision_numbers(state: dict) -> range:
    """Transaction numbers one gap decision covers: a single number or an inclusive range."""
    try:
        if state.get("transaction_number") is not None:
            number = int(state["transaction_number"])
            return range(number, number + 1)
        low, high = int(state["transaction_number_from"]), int(state["transaction_number_to"])
    except (KeyError, TypeError, ValueError):
        return range(0)
    if high < low or high - low > MAX_GAP_SPAN:
        return range(0)
    return range(low, high + 1)


class GapDecisions:
    """Audited gap decisions by store day and register, answering "what was decided for this number".

    Built from events listed newest first. A range decision is kept as one range rather than one
    entry per number, so a numbering reset of thousands of numbers costs one lookup step; the
    newest decision covering a number wins, so a later single-number restore beats an older range.
    """

    def __init__(self, events=()):
        self._by_register: dict[tuple[str, str], list[tuple[range, AuditEvent]]] = defaultdict(list)
        for event in events:
            self.add(event)

    def add(self, event: AuditEvent) -> None:
        """Record an event older than every event added before it."""
        state = event.after_state or {}
        register = state.get("register_id")
        numbers = gap_decision_numbers(state)
        if register is None or register == "" or not numbers:
            return
        self._by_register[(event.object_id, str(register))].append((numbers, event))

    def latest(self, day_id: str, register: str, number: int) -> AuditEvent | None:
        for numbers, event in self._by_register.get((day_id, register), ()):
            if number in numbers:
                return event
        return None

    def is_dismissed(self, day_id: str, register: str, number: int) -> bool:
        event = self.latest(day_id, register, number)
        return event is not None and event.event_type == GAP_DISMISSED

    def registers(self, day_id: str) -> set[str]:
        """Registers with at least one decision on this store day."""
        return {register for key_day, register in self._by_register if key_day == day_id}


async def load_gap_decisions(db: AsyncSession, day_ids) -> GapDecisions:
    """Every gap decision for these store days."""
    decisions = GapDecisions()
    day_ids = [day_id for day_id in day_ids if day_id]
    for offset in range(0, len(day_ids), CHUNK):
        events = await db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.object_type == "RegisterSequenceGap",
                AuditEvent.object_id.in_(day_ids[offset : offset + CHUNK]),
                AuditEvent.event_type.in_(GAP_DECISION_EVENTS),
            )
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        )
        for event in events.scalars():
            decisions.add(event)
    return decisions


def parse(number: str | None) -> int | None:
    """Real transaction numbers only; "0" marks records that carry none (till totals)."""
    if number is None or not number.isdigit():
        return None
    value = int(number)
    return value or None


async def find_sequences(
    db: AsyncSession,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
    store_id: str | None = None,
    day_keys: set[tuple[str, str]] | None = None,
) -> dict[tuple[str, str], dict[str, set[int]]]:
    """Observed transaction numbers by store day and register."""
    workstation_prefix = await workstation_transaction_number_enabled(db)
    sales = select(
        CanonicalTransaction.store_id.label("store_id"),
        CanonicalTransaction.business_date.label("business_date"),
        CanonicalTransaction.register_id.label("register_id"),
        CanonicalTransaction.transaction_number.label("number"),
    ).where(
        CanonicalTransaction.source_lineage == LINEAGE["POS"],
        CanonicalTransaction.transaction_number.is_not(None),
        CanonicalTransaction.register_id.is_not(None),
        CanonicalTransaction.disposition != "Deleted",
    )
    events = select(
        RegisterEvent.store_id,
        RegisterEvent.business_date,
        RegisterEvent.register_id,
        RegisterEvent.transaction_number,
    ).where(RegisterEvent.register_id.is_not(None))
    if business_date:
        sales = sales.where(CanonicalTransaction.business_date == business_date)
        events = events.where(RegisterEvent.business_date == business_date)
    if store_ids is not None:
        sales = sales.where(CanonicalTransaction.store_id.in_(store_ids))
        events = events.where(RegisterEvent.store_id.in_(store_ids))
    if store_id:
        sales = sales.where(CanonicalTransaction.store_id == store_id)
        events = events.where(RegisterEvent.store_id == store_id)
    if day_keys is not None:
        sales = sales.where(
            tuple_(CanonicalTransaction.store_id, CanonicalTransaction.business_date).in_(day_keys)
        )
        events = events.where(
            tuple_(RegisterEvent.store_id, RegisterEvent.business_date).in_(day_keys)
        )

    seen: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    for store, day, register, number in (await db.execute(union_all(sales, events))).all():
        value = parse(number)
        if value is not None:
            if workstation_prefix and len(str(number)) == 10:
                workstation, value = str(number)[:3], value % 10_000_000
                register = f"{register}/{workstation}"
            seen[(store, day, register)].add(value)

    found: dict[tuple[str, str], dict[str, set[int]]] = defaultdict(dict)
    for (store, day, register), numbers in sorted(seen.items()):
        found[(store, day)][register] = numbers
    return dict(found)


async def find_gaps(
    db: AsyncSession,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
    store_id: str | None = None,
    day_keys: set[tuple[str, str]] | None = None,
) -> dict[tuple[str, str], dict[str, list[int]]]:
    """Missing numbers by store day, then register."""
    sequences = await find_sequences(db, business_date, store_ids, store_id, day_keys)
    found: dict[tuple[str, str], dict[str, list[int]]] = defaultdict(dict)
    for (store, day), registers in sequences.items():
        for register, numbers in registers.items():
            gaps = missing_numbers(numbers)
            if gaps:
                found[(store, day)][register] = gaps
    return dict(found)


async def undismissed_gaps(
    db: AsyncSession, by_day: dict[tuple[str, str], dict[str, list[int]]]
) -> dict[tuple[str, str], dict[str, list[int]]]:
    """Remove gaps whose latest audited disposition says the number was not a transaction."""
    if not by_day:
        return {}
    keys = list(by_day)
    day_id_by_key: dict[tuple[str, str], str] = {}
    for offset in range(0, len(keys), CHUNK):
        rows = await db.execute(
            select(StoreDay.id, StoreDay.store_id, StoreDay.business_date).where(
                tuple_(StoreDay.store_id, StoreDay.business_date).in_(keys[offset : offset + CHUNK])
            )
        )
        day_id_by_key.update({(store, day): day_id for day_id, store, day in rows})
    if not day_id_by_key:
        return by_day

    decisions = await load_gap_decisions(db, list(day_id_by_key.values()))
    active: dict[tuple[str, str], dict[str, list[int]]] = {}
    for key, registers in by_day.items():
        day_id = day_id_by_key.get(key)
        kept = {
            register: [
                number
                for number in numbers
                if day_id is None or not decisions.is_dismissed(day_id, register, number)
            ]
            for register, numbers in registers.items()
        }
        kept = {register: numbers for register, numbers in kept.items() if numbers}
        if kept:
            active[key] = kept
    return active


async def run_sequence_rules(
    db: AsyncSession,
    add,
    business_date: str | None = None,
    store_ids: set[str] | None = None,
) -> int:
    """Raise one MISSING_TRAN finding per store day with gaps. Returns how many it raised."""
    by_day = await undismissed_gaps(db, await find_gaps(db, business_date, store_ids))
    if not by_day:
        return 0

    # A day already holding an open gap case is not raised again on every run.
    open_cases = {
        (store, day)
        for store, day in (
            await db.execute(
                select(Case.store_id, Case.business_date).where(
                    Case.case_type == "Missing Transaction Number",
                    Case.status != "Closed",
                    Case.store_id.in_({store for store, _ in by_day}),
                )
            )
        ).all()
    }
    raised = 0
    for store, day in by_day:
        if (store, day) in open_cases:
            continue
        currency = (
            await db.execute(
                select(CanonicalTransaction.currency)
                .where(
                    CanonicalTransaction.store_id == store,
                    CanonicalTransaction.business_date == day,
                )
                .limit(1)
            )
        ).scalar_one_or_none() or "USD"
        add(CODE, store, day, Decimal("0"), currency)
        raised += 1
    return raised
