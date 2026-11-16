"""Capture each human decision as a flat signal the judgment-rule learning loop reads.

Capture is read-only with respect to the case: it copies facts into `decision_signals`, and a failure here never
blocks or changes the decision it describes.
"""

import logging
import uuid

from sqlalchemy import select

from apps.agents.models import DecisionSignal
from apps.cases.models import Exception as CaseException

log = logging.getLogger(__name__)


async def exception_type_of(db, case) -> str:
    """The exception code that opened the case; the case type when the case has no exception rows."""
    code = (
        await db.execute(
            select(CaseException.exception_type)
            .where(CaseException.case_id == case.id)
            .order_by(CaseException.created_at, CaseException.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    return code or case.case_type


async def record_decision_signal(db, case, recommendation, decision) -> DecisionSignal | None:
    """Add the signal for `decision` to the current transaction, inside a savepoint so it cannot break it."""
    try:
        async with db.begin_nested():
            signal = DecisionSignal(
                id=str(uuid.uuid4()),
                human_decision_id=decision.id,
                case_id=case.id,
                recommendation_id=recommendation.id,
                exception_type=await exception_type_of(db, case),
                store_id=case.store_id,
                currency=case.currency,
                amount=case.total_exception_amount or 0,
                disposition_type=recommendation.disposition_type,
                action_class=recommendation.action_class,
                expected_workflow=recommendation.expected_workflow,
                confidence=recommendation.confidence,
                decision=decision.decision,
                reason=decision.override_reason,
                actor=decision.actor,
            )
            db.add(signal)
            await db.flush()
        return signal
    except Exception:  # noqa: BLE001 - learning data must never block a decision
        log.exception("could not record decision signal for case %s", case.id)
        return None


async def record_decision(db, case, recommendation, decision) -> None:
    """Capture the signal, then tell any judgment rule that shaped this recommendation how it went."""
    signal = await record_decision_signal(db, case, recommendation, decision)
    try:
        async with db.begin_nested():
            from apps.agents import agent_settings, judgment_rules

            await judgment_rules.record_outcome(
                db, recommendation.id, decision.decision, signal, await agent_settings.load(db)
            )
    except Exception:  # noqa: BLE001 - a rule's bookkeeping must never block a decision
        log.exception("could not record judgment-rule outcome for case %s", case.id)
