"""Sales Audit rules as maintained in Ontology Studio.

Sales Audit Studio does not author or approve audit rules. Every rule it evaluates is an approved ``audit_control``
business rule read from a release-pinned ontology snapshot. When no approved release with a complete,
well-formed set of controls is available, nothing is evaluated: callers get ``AuditRulesUnavailable``
and must stop (fail closed) rather than fall back to built-in defaults.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

RULE_TYPE = "audit_control"
POLICY_LIMITS = ("autonomy_limit", "timing_autonomy_limit")
AGENT_LEVELS = ("collect", "propose", "act")
# What an approved release that defines no level for a failure class falls back to. An unlisted class
# is collect, so a new code can never propose or act by accident.
DEFAULT_LEVEL = "collect"
DEFAULT_LEVELS = {
    "DUPLICATE_SALES": "act",
    "SHOPIFY_DUPLICATE_ORDER": "act",
    **{
        code: "propose"
        for code in (
            "TIMING_DIFFERENCE",
            "AMOUNT_MISMATCH",
            "UNMATCHED_SALE",
            "ORPHAN_PAYMENT",
            "BANK_VARIANCE",
            "MISSING_DEPOSIT",
            "DISC_REASON_REQ",
        )
    },
}


def default_level(exception_type: str) -> str:
    return DEFAULT_LEVELS.get(exception_type, DEFAULT_LEVEL)


COMPARISONS = {"ABS_GT", "GT", "GTE", "LT", "LTE", "EQ", "NE"}
BALANCE_LEVELS = {"Store", "Register", "Cashier"}
SEVERITIES = {"Low", "Medium", "High", "Critical"}
EVENT_COUNT_COMPARISONS = {"GT", "GTE"}
REGISTER_EVENT_COUNT_TYPES = {"no_sale": "NOSALE_EXCESS", "post_void": "EXCESSIVE_VOIDS"}
TRANSACTION_COUNT_TYPES = {"Return", "Refund"}
TRANSACTION_TEXT_FIELDS = {
    "transaction_type",
    "transaction_subtype",
    "source_lineage",
    "currency",
    "store_id",
    "chain_id",
    "banner_id",
    "register_id",
    "cashier_id",
    "salesperson_id",
    "channel_id",
    "tender_type",
    "client_tender_code",
    "payment_reference",
    "settlement_reference",
    "reconciliation_status",
    "disposition",
    "original_reference",
    "return_reason",
    "transaction_number",
    "detail_status",
}
TRANSACTION_NUMERIC_FIELDS = {"signed_amount", "quantity"}
TRANSACTION_LINE_NUMERIC_FIELDS = {
    "line_no",
    "quantity",
    "unit_price",
    "original_unit_price",
    "gross_amount",
    "tax_rate",
    "tax_amount",
    "discount_amount",
}
TRANSACTION_LINE_TEXT_FIELDS = {"item_code", "description", "tax_code", "return_reason"}
TRANSACTION_DATE_FIELDS = {"business_date", "settlement_date"}
EMPTY_OPERATORS = {"is_empty", "not_empty"}
RELATIVE_DATE_OPERATORS = {"after_store_local_intake_date"}
TEXT_OPERATORS = {"eq", "ne", "contains", "in", "not_in"}
NUMERIC_OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte"}


class AuditRulesUnavailable(RuntimeError):
    """No approved, complete set of audit controls is available from the ontology."""


@dataclass(frozen=True, slots=True)
class TotalRule:
    """A store-day total threshold. Carries the attributes the evaluator reads from a rule."""

    id: str  # the ontology rule code
    name: str
    total_name: str
    balance_level: str
    comparison: str
    threshold: Decimal
    threshold_currency: str | None
    severity: str
    start_date: str | None = None
    end_date: str | None = None
    location_traits: tuple[str, ...] = ()
    execution_order: int = 100
    stop_processing: bool = False
    owner: str | None = None
    revision: int = 1
    enabled: bool = True
    status: str = "Active"
    description: str | None = None
    error_code: str | None = None  # optional: the audit error this rule raises


@dataclass(frozen=True, slots=True)
class TransactionRule:
    id: str
    name: str
    error_code: str
    conditions: tuple[dict, ...]
    record_type: str | None = None
    match_mode: str = "Match"
    evaluation_scope: str = "Transaction"
    start_date: str | None = None
    end_date: str | None = None
    location_traits: tuple[str, ...] = ()
    execution_order: int = 100
    stop_processing: bool = False
    owner: str | None = None
    revision: int = 1
    enabled: bool = True
    status: str = "Active"
    description: str | None = None


@dataclass(frozen=True, slots=True)
class RegisterEventRule:
    """A configured count threshold over register events within a store-day scope."""

    id: str
    name: str
    event_type: str
    error_code: str
    balance_level: str
    comparison: str
    threshold: int
    start_date: str | None = None
    end_date: str | None = None
    location_traits: tuple[str, ...] = ()
    execution_order: int = 100
    owner: str | None = None
    revision: int = 1
    enabled: bool = True
    status: str = "Active"
    description: str | None = None


@dataclass(frozen=True, slots=True)
class TransactionCountRule:
    """Approved Store Day count threshold for canonical Return or Refund records."""

    id: str
    name: str
    transaction_types: tuple[str, ...]
    error_code: str
    balance_level: str
    comparison: str
    threshold: int
    start_date: str | None = None
    end_date: str | None = None
    location_traits: tuple[str, ...] = ()
    execution_order: int = 100


@dataclass(frozen=True, slots=True)
class AuditControls:
    release_id: object
    total_rules: tuple[TotalRule, ...] = ()
    transaction_rules: tuple[TransactionRule, ...] = ()
    register_event_rules: tuple[RegisterEventRule, ...] = ()
    transaction_count_rules: tuple[TransactionCountRule, ...] = ()
    limits: dict[str, Decimal] = field(default_factory=dict)
    limit_currency: str = "USD"
    levels: dict[str, str] = field(default_factory=dict)
    release_version: int | None = None

    def level_for(self, exception_type: str) -> str:
        """The agent level the approved release gives a failure class, else the documented default."""
        return self.levels.get(exception_type) or default_level(exception_type)

    @property
    def autonomy_limit(self) -> Decimal:
        return self.limits["autonomy_limit"]

    @property
    def timing_autonomy_limit(self) -> Decimal:
        return self.limits["timing_autonomy_limit"]


def _money(value, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} is not a number") from None
    if not amount.is_finite() or amount < 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValueError(f"{label} must be a non-negative amount with at most two decimal places")
    return amount


def _count(value, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100_000:
        raise ValueError(f"{label} must be a whole number between 0 and 100000")
    return value


def _day(value, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"{label} must use YYYY-MM-DD")
    return value


def _optional_error_code(value) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 100:
        raise ValueError("error_code must be a code of at most 100 characters")
    return value


def _common(config: dict) -> dict:
    traits = config.get("location_traits") or []
    order = config.get("execution_order", 100)
    if not isinstance(traits, list) or not all(isinstance(t, str) and t for t in traits):
        raise ValueError("location_traits must be a list of codes")
    if not isinstance(order, int) or isinstance(order, bool):
        raise ValueError("execution_order must be a whole number")
    start_date = _day(config.get("start_date"), "start_date")
    end_date = _day(config.get("end_date"), "end_date")
    if start_date and end_date and start_date > end_date:
        raise ValueError("end_date must be on or after start_date")
    return {
        "start_date": start_date,
        "end_date": end_date,
        "location_traits": tuple(sorted(traits)),
        "execution_order": order,
        "stop_processing": config.get("stop_processing") is True,
    }


def _transaction_condition(condition, evaluation_scope: str) -> dict:
    """Validate one condition before an approved release reaches audit execution."""
    if not isinstance(condition, dict):
        raise ValueError("each transaction condition must be an object")
    if set(condition) - {"field", "operator", "value"}:
        raise ValueError("transaction condition has unsupported fields")
    field_name = condition.get("field")
    operator = condition.get("operator")
    if field_name == "discount_total" and operator == "gt_transaction_amount":
        if evaluation_scope != "Transaction" or condition.get("value") is not None:
            raise ValueError(
                "discount_total comparison requires Transaction scope and an empty value"
            )
        return {"field": field_name, "operator": operator, "value": None}
    if evaluation_scope == "TransactionLine":
        if field_name in TRANSACTION_LINE_NUMERIC_FIELDS:
            operators = NUMERIC_OPERATORS | EMPTY_OPERATORS
            field_kind = "number"
        elif field_name in TRANSACTION_LINE_TEXT_FIELDS:
            operators = TEXT_OPERATORS | EMPTY_OPERATORS
            field_kind = "text"
        else:
            raise ValueError(f"unsupported transaction line field {field_name!r}")
    elif field_name in TRANSACTION_NUMERIC_FIELDS:
        operators = NUMERIC_OPERATORS | EMPTY_OPERATORS
        field_kind = "number"
    elif field_name in TRANSACTION_DATE_FIELDS:
        operators = {"eq", "ne"} | EMPTY_OPERATORS
        field_kind = "date"
        if field_name == "business_date":
            operators |= RELATIVE_DATE_OPERATORS
    elif field_name in TRANSACTION_TEXT_FIELDS:
        operators = TEXT_OPERATORS | EMPTY_OPERATORS
        field_kind = "text"
    else:
        raise ValueError(f"unsupported transaction field {field_name!r}")
    if evaluation_scope == "StoreDayAbsence":
        # Absence rules are compiled to SQL; only operators supported by sql_condition are valid.
        operators &= {"eq", "ne", "contains", "gt", "gte", "lt", "lte", *EMPTY_OPERATORS}
    if operator not in operators:
        raise ValueError(f"unsupported operator {operator!r} for {field_name!r}")
    if operator in EMPTY_OPERATORS:
        return {"field": field_name, "operator": operator, "value": condition.get("value")}
    value = condition.get("value")
    if operator in RELATIVE_DATE_OPERATORS:
        if value is not None:
            raise ValueError(f"{operator} condition value must be empty")
        return {"field": field_name, "operator": operator, "value": None}
    if field_kind == "number":
        if isinstance(value, bool) or value is None:
            raise ValueError(f"{field_name!r} condition value must be a number")
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise ValueError(f"{field_name!r} condition value must be a number") from None
        if not number.is_finite():
            raise ValueError(f"{field_name!r} condition value must be a finite number")
        value = str(number)
    elif field_kind == "date":
        if not isinstance(value, str):
            raise ValueError(f"{field_name!r} condition value must use YYYY-MM-DD")
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            raise ValueError(f"{field_name!r} condition value must use YYYY-MM-DD") from None
    elif not isinstance(value, str):
        raise ValueError(f"{field_name!r} condition value must be text")
    return {"field": field_name, "operator": operator, "value": value}


def parse_controls(
    release_id, rules: list[dict], release_version: int | None = None
) -> AuditControls:
    """Build controls from approved ontology rules; any malformed control rejects the release."""
    totals: list[TotalRule] = []
    transactions: list[TransactionRule] = []
    register_events: list[RegisterEventRule] = []
    transaction_counts: list[TransactionCountRule] = []
    limits: dict[str, Decimal] = {}
    levels: dict[str, str] = {}
    currencies: set[str] = set()
    seen: set[str] = set()
    for rule in rules:
        if rule.get("ruleType") != RULE_TYPE:
            continue
        code = rule.get("ruleCode")
        try:
            if not isinstance(code, str) or not code or code in seen:
                raise ValueError("a control needs a unique rule code")
            seen.add(code)
            config = rule.get("config")
            if not isinstance(config, dict):
                raise ValueError("no config")
            owner = rule.get("owner") if isinstance(rule.get("owner"), str) else None
            name = rule.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("no name")
            # The plain-language text a person reads: the rule's description, else its statement.
            description = next(
                (
                    text.strip()
                    for text in (rule.get("description"), rule.get("statement"))
                    if isinstance(text, str) and text.strip()
                ),
                None,
            )
            family = config.get("family")
            if family == "policy_limit":
                limit = config.get("limit")
                if limit not in POLICY_LIMITS or limit in limits:
                    raise ValueError("unknown or repeated policy limit")
                limits[limit] = _money(config.get("amount"), "amount")
                currencies.add(config.get("currency") or "USD")
            elif family == "agent_level":
                exception_type = config.get("exception_type")
                if not isinstance(exception_type, str) or not exception_type:
                    raise ValueError("no exception_type")
                if exception_type in levels:
                    raise ValueError("repeated exception_type")
                if config.get("level") not in AGENT_LEVELS:
                    raise ValueError("level must be collect, propose or act")
                levels[exception_type] = config["level"]
            elif family == "store_day_total":
                if config.get("comparison", "ABS_GT") not in COMPARISONS:
                    raise ValueError("unknown comparison")
                if config.get("balance_level", "Store") not in BALANCE_LEVELS:
                    raise ValueError("unknown balance level")
                if config.get("severity", "Medium") not in SEVERITIES:
                    raise ValueError("unknown severity")
                if not isinstance(config.get("total_name"), str) or not config["total_name"]:
                    raise ValueError("no total_name")
                totals.append(
                    TotalRule(
                        id=code,
                        name=name,
                        total_name=config["total_name"],
                        balance_level=config.get("balance_level", "Store"),
                        comparison=config.get("comparison", "ABS_GT"),
                        threshold=_money(config.get("threshold"), "threshold"),
                        threshold_currency=config.get("threshold_currency", "USD"),
                        severity=config.get("severity", "Medium"),
                        owner=owner,
                        description=description,
                        error_code=_optional_error_code(config.get("error_code")),
                        **_common(config),
                    )
                )
            elif family == "transaction_field":
                raw_conditions = config.get("conditions")
                if not isinstance(raw_conditions, list) or not raw_conditions:
                    raise ValueError("no conditions")
                if not isinstance(config.get("error_code"), str) or not config["error_code"]:
                    raise ValueError("no error_code")
                match_mode = config.get("match_mode", "Match")
                if match_mode not in {"Match", "No Match"}:
                    raise ValueError("match_mode must be Match or No Match")
                evaluation_scope = config.get("evaluation_scope", "Transaction")
                if evaluation_scope not in {"Transaction", "TransactionLine", "StoreDayAbsence"}:
                    raise ValueError(
                        "evaluation_scope must be Transaction, TransactionLine or StoreDayAbsence"
                    )
                record_type = config.get("record_type")
                if record_type is not None and (
                    not isinstance(record_type, str) or not record_type
                ):
                    raise ValueError("record_type must be a non-empty string")
                if evaluation_scope == "TransactionLine":
                    if record_type != "Sale":
                        raise ValueError("TransactionLine rules require record_type Sale")
                    if match_mode != "Match":
                        raise ValueError("TransactionLine rules require match_mode Match")
                conditions = tuple(
                    _transaction_condition(condition, evaluation_scope)
                    for condition in raw_conditions
                )
                if any(
                    condition["operator"] == "gt_transaction_amount" for condition in conditions
                ):
                    if (
                        evaluation_scope != "Transaction"
                        or record_type != "Sale"
                        or match_mode != "Match"
                    ):
                        raise ValueError(
                            "discount total comparisons require Transaction scope, record_type Sale and match_mode Match"
                        )
                if match_mode == "No Match" and any(
                    condition["operator"] in RELATIVE_DATE_OPERATORS for condition in conditions
                ):
                    raise ValueError("relative future-date conditions require match_mode Match")
                transactions.append(
                    TransactionRule(
                        id=code,
                        name=name,
                        error_code=config["error_code"],
                        conditions=conditions,
                        record_type=record_type,
                        match_mode=match_mode,
                        evaluation_scope=evaluation_scope,
                        owner=owner,
                        description=description,
                        **_common(config),
                    )
                )
            elif family == "register_event_count":
                scope = _common(config)
                event_type = config.get("event_type")
                error_code = REGISTER_EVENT_COUNT_TYPES.get(event_type)
                if error_code is None:
                    raise ValueError("unsupported register event type")
                if config.get("comparison", "GT") not in EVENT_COUNT_COMPARISONS:
                    raise ValueError("unknown register event count comparison")
                if config.get("balance_level", "Register") not in BALANCE_LEVELS:
                    raise ValueError("unknown register event balancing level")
                start_date = _day(config.get("start_date"), "start_date")
                end_date = _day(config.get("end_date"), "end_date")
                if start_date and end_date and start_date > end_date:
                    raise ValueError("end_date must be on or after start_date")
                register_events.append(
                    RegisterEventRule(
                        id=code,
                        name=name,
                        event_type=event_type,
                        error_code=error_code,
                        balance_level=config.get("balance_level", "Register"),
                        comparison=config.get("comparison", "GT"),
                        threshold=_count(config.get("threshold"), "threshold"),
                        owner=owner,
                        description=description,
                        start_date=start_date,
                        end_date=end_date,
                        location_traits=scope["location_traits"],
                        execution_order=scope["execution_order"],
                    )
                )
            elif family == "transaction_count":
                scope = _common(config)
                transaction_types = config.get("transaction_types")
                if (
                    not isinstance(transaction_types, list)
                    or not transaction_types
                    or any(value not in TRANSACTION_COUNT_TYPES for value in transaction_types)
                    or len(set(transaction_types)) != len(transaction_types)
                ):
                    raise ValueError("transaction_types must be unique Return or Refund values")
                if config.get("comparison", "GT") not in EVENT_COUNT_COMPARISONS:
                    raise ValueError("unknown transaction count comparison")
                if config.get("balance_level", "Register") not in BALANCE_LEVELS:
                    raise ValueError("unknown transaction count balancing level")
                transaction_counts.append(
                    TransactionCountRule(
                        id=code,
                        name=name,
                        transaction_types=tuple(transaction_types),
                        error_code="EXCESSIVE_REFUNDS",
                        balance_level=config.get("balance_level", "Register"),
                        comparison=config.get("comparison", "GT"),
                        threshold=_count(config.get("threshold"), "threshold"),
                        start_date=scope["start_date"],
                        end_date=scope["end_date"],
                        location_traits=scope["location_traits"],
                        execution_order=scope["execution_order"],
                    )
                )
            else:
                raise ValueError("unknown family")
        except (ValueError, TypeError) as exc:
            raise AuditRulesUnavailable(f"Audit control {code!r} is malformed: {exc}") from exc
    missing = [name for name in POLICY_LIMITS if name not in limits]
    if missing:
        raise AuditRulesUnavailable(
            "The approved ontology release does not define policy limit(s): " + ", ".join(missing)
        )
    if len(currencies) != 1:
        raise AuditRulesUnavailable("Policy limits must all use one currency")
    return AuditControls(
        release_id=release_id,
        total_rules=tuple(sorted(totals, key=lambda r: (r.execution_order, r.name, r.id))),
        transaction_rules=tuple(
            sorted(transactions, key=lambda r: (r.execution_order, r.name, r.id))
        ),
        register_event_rules=tuple(
            sorted(register_events, key=lambda r: (r.execution_order, r.name, r.id))
        ),
        transaction_count_rules=tuple(
            sorted(transaction_counts, key=lambda r: (r.execution_order, r.name, r.id))
        ),
        limits=limits,
        limit_currency=currencies.pop(),
        levels=levels,
        release_version=release_version if isinstance(release_version, int) else None,
    )
