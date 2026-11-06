"""What activating a draft total-definition revision would change.

Both sides of the comparison are recalculated from the same canonical
transactions, so a difference is caused by the definition change alone and not
by data that arrived after the store day was last re-totaled.
"""

import hashlib
import json
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.security import scope
from apps.store_days.models import StoreDay, StoreDayClosureRequest
from apps.store_days.rule_evaluation import current_controls, rule_breaches
from apps.totals.calculation import (
    NOT_LIVE_STATUSES,
    calculate_store_day,
    effective_definitions,
    effective_level,
    store_location_traits,
)
from apps.totals.currency import single_currency
from apps.totals.models import AuditTotalDefinition
from apps.totals.over_short import calculate as calculate_over_short
from apps.totals.over_short import missing_accounted_for

IMPACT_STORE_DAY_LIMIT = 500


async def live_revision(
    db: AsyncSession, draft: AuditTotalDefinition
) -> AuditTotalDefinition | None:
    """The newest non-draft revision of the same total, which activation replaces."""
    return (
        await db.execute(
            select(AuditTotalDefinition)
            .where(
                AuditTotalDefinition.name == draft.name,
                AuditTotalDefinition.status.not_in(NOT_LIVE_STATUSES),
                AuditTotalDefinition.revision < draft.revision,
            )
            .order_by(AuditTotalDefinition.revision.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def affected_dates(
    draft: AuditTotalDefinition, live: AuditTotalDefinition | None
) -> tuple[str | None, str | None]:
    """The widest range in which the effective revision can differ; None is unbounded."""
    revisions = [draft] if live is None else [draft, live]
    starts = [row.start_date for row in revisions]
    ends = [row.end_date for row in revisions]
    return (
        None if None in starts else min(starts),
        None if None in ends else max(ends),
    )


async def _side(db, store_id, business_date, drafts):
    """Configured totals by name for one side of the comparison, or the error it raises.

    Also returns the Store-level value of each total, which is what audit rules read,
    and the store day's currency.
    """
    try:
        definitions = await effective_definitions(
            db,
            business_date,
            store_id,
            validate_all_combined=True,
            drafts=drafts or None,
        )
        calculation = await calculate_store_day(db, store_id, business_date, definitions)
    except ValueError as exc:
        return None, str(exc), {}, None, None
    try:
        currency = single_currency(calculation.currencies)
    except ValueError:
        currency = None
    by_id = {row.id: row for row in definitions}
    values = {
        by_id[identifier].name: sum(dimensions.values(), Decimal("0"))
        for identifier, dimensions in calculation.configured_totals.items()
    }
    # A defined Store-level total that matched nothing is zero to a rule, as in re-totaling.
    store_level = {
        row.name: values.get(row.name, Decimal("0"))
        for row in definitions
        if effective_level(row) == "Store"
    }
    over_short = calculate_over_short(definitions, calculation.configured_totals)
    over_short_values = (
        None
        if over_short is None
        else {
            "accountable": over_short.accountable,
            "accounted": over_short.accounted,
            "variance": over_short.variance,
            "missing_accounted_for": missing_accounted_for(definitions),
        }
    )
    return values, None, store_level, currency, over_short_values


def rule_changes(rules, current: dict, proposed: dict, currency: str | None) -> list[dict]:
    """Audit rules whose pass or fail result differs between the two sides."""
    changes = []
    for rule in rules:
        if rule.threshold_currency is not None and rule.threshold_currency != currency:
            continue
        name = rule.total_name.removeprefix("Configured: ")
        before, after = current.get(name), proposed.get(name)
        breached_before = before is not None and rule_breaches(
            before, rule.threshold, rule.comparison
        )
        breached_after = after is not None and rule_breaches(after, rule.threshold, rule.comparison)
        if breached_before != breached_after:
            changes.append(
                {
                    "rule_id": rule.id,
                    "rule": rule.name,
                    "total": name,
                    "threshold": rule.threshold,
                    "current": before,
                    "proposed": after,
                    "effect": "Newly breaches" if breached_after else "Clears",
                }
            )
    return changes


async def change_impact(
    db: AsyncSession,
    draft: AuditTotalDefinition | list[AuditTotalDefinition],
    user: dict,
) -> dict:
    """Compare live and proposed totals for every store day affected by one or more drafts."""
    drafts = draft if isinstance(draft, list) else [draft]
    if not drafts:
        raise ValueError("At least one draft is required for impact preview")
    lives = [await live_revision(db, item) for item in drafts]
    starts = [item.start_date for item in [*drafts, *[row for row in lives if row]]]
    ends = [item.end_date for item in [*drafts, *[row for row in lives if row]]]
    start = None if None in starts else min(starts)
    end = None if None in ends else max(ends)
    query = select(StoreDay).order_by(StoreDay.business_date, StoreDay.store_id)
    if start is not None:
        query = query.where(StoreDay.business_date >= start)
    if end is not None:
        query = query.where(StoreDay.business_date <= end)
    query = scope.restrict(query, user, StoreDay.store_id)
    days = list((await db.execute(query.limit(IMPACT_STORE_DAY_LIMIT + 1))).scalars())
    truncated = len(days) > IMPACT_STORE_DAY_LIMIT
    days = days[:IMPACT_STORE_DAY_LIMIT]

    pending = dict(
        (
            await db.execute(
                select(StoreDayClosureRequest.store_day_id, func.count())
                .where(
                    StoreDayClosureRequest.store_day_id.in_([day.id for day in days]),
                    StoreDayClosureRequest.status == "Pending",
                )
                .group_by(StoreDayClosureRequest.store_day_id)
            )
        ).all()
    )

    # Rules read configured totals by their "Configured: <name>" total name.
    rules = [
        rule
        for rule in current_controls().total_rules
        if rule.total_name.startswith("Configured: ")
    ]

    rows = []
    for day in days:
        day_rules = [
            rule
            for rule in rules
            if rule.balance_level == "Store"
            and (rule.start_date is None or rule.start_date <= day.business_date)
            and (rule.end_date is None or rule.end_date >= day.business_date)
        ]
        if any(rule.location_traits for rule in day_rules):
            traits = await store_location_traits(db, day.store_id)
            day_rules = [
                rule
                for rule in day_rules
                if not rule.location_traits or set(rule.location_traits).intersection(traits)
            ]
        current, current_error, current_store, currency, current_over_short = await _side(
            db, day.store_id, day.business_date, None
        )
        (
            proposed,
            proposed_error,
            proposed_store,
            proposed_currency,
            proposed_over_short,
        ) = await _side(db, day.store_id, day.business_date, drafts)
        rules_changed = (
            rule_changes(day_rules, current_store, proposed_store, currency or proposed_currency)
            if current is not None and proposed is not None
            else []
        )
        draft_changes = [
            {
                "definition_id": item.id,
                "name": item.name,
                "revision": item.revision,
                "current": (current or {}).get(item.name),
                "proposed": (proposed or {}).get(item.name),
            }
            for item in drafts
        ]
        before = draft_changes[0]["current"]
        after = draft_changes[0]["proposed"]
        draft_names = {item.name for item in drafts}
        other_names = sorted(((current or {}).keys() | (proposed or {}).keys()) - draft_names)
        changed_totals = [
            {
                "name": name,
                "current": (current or {}).get(name),
                "proposed": (proposed or {}).get(name),
            }
            for name in other_names
            if current is not None
            and proposed is not None
            and current.get(name) != proposed.get(name)
        ]
        rows.append(
            {
                "store_id": day.store_id,
                "business_date": day.business_date,
                "store_day_status": day.status,
                "current": before,
                "proposed": after,
                "change": sum(
                    (
                        (change["proposed"] or Decimal("0")) - (change["current"] or Decimal("0"))
                        for change in draft_changes
                    ),
                    Decimal("0"),
                ),
                "draft_changes": draft_changes,
                "changed_totals": changed_totals,
                "current_over_short": current_over_short,
                "proposed_over_short": proposed_over_short,
                "current_error": current_error,
                "proposed_error": proposed_error,
                "rule_changes": rules_changed,
                "would_go_stale": day.audit_version > 0 and not day.totals_stale,
                "closure_requests_superseded": pending.get(day.id, 0),
            }
        )

    changed = [
        row
        for row in rows
        if row["change"]
        or any(change["current"] != change["proposed"] for change in row["draft_changes"])
        or row["changed_totals"]
        or row["current_over_short"] != row["proposed_over_short"]
        or row["rule_changes"]
        or row["proposed_error"] != row["current_error"]
    ]
    summary = {
        "store_days": len(rows),
        "changed": len(changed),
        "net_change": sum(
            (
                sum(
                    ((change["proposed"] or Decimal("0")) - (change["current"] or Decimal("0")))
                    for change in row["draft_changes"]
                )
                for row in rows
            ),
            Decimal("0"),
        ),
        "absolute_change": sum(
            (
                sum(
                    (
                        abs(
                            (change["proposed"] or Decimal("0"))
                            - (change["current"] or Decimal("0"))
                        )
                        for change in row["draft_changes"]
                    ),
                    Decimal("0"),
                )
                for row in rows
            ),
            Decimal("0"),
        ),
        "closed": sum(1 for row in changed if row["store_day_status"] == "Closed"),
        "would_go_stale": sum(1 for row in rows if row["would_go_stale"]),
        "closure_requests_superseded": sum(row["closure_requests_superseded"] for row in rows),
        "errors": sum(1 for row in rows if row["proposed_error"]),
        "rules_newly_breached": sum(
            1 for row in rows for item in row["rule_changes"] if item["effect"] == "Newly breaches"
        ),
        "rules_cleared": sum(
            1 for row in rows for item in row["rule_changes"] if item["effect"] == "Clears"
        ),
        "over_short_changed": sum(
            1 for row in rows if row["current_over_short"] != row["proposed_over_short"]
        ),
    }
    report = {
        "definition_id": drafts[0].id,
        "name": drafts[0].name,
        "revision": drafts[0].revision,
        "definitions": [
            {
                "definition_id": item.id,
                "name": item.name,
                "revision": item.revision,
                "replaces_definition_id": live.id if live else None,
                "replaces_revision": live.revision if live else None,
            }
            for item, live in zip(drafts, lives, strict=True)
        ],
        "replaces_definition_id": lives[0].id if lives[0] else None,
        "replaces_revision": lives[0].revision if lives[0] else None,
        "date_range": {"start": start, "end": end},
        "limit": IMPACT_STORE_DAY_LIMIT,
        "truncated": truncated,
        "summary": summary,
        "rows": rows,
    }
    report["fingerprint"] = fingerprint(report)
    return report


def fingerprint(report: dict) -> str:
    """Hash everything the reviewer saw, so activation can prove nothing moved since."""
    content = {key: value for key, value in report.items() if key != "fingerprint"}
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
