"""Persistence model for IT Admin-controlled agent settings."""

from datetime import datetime
from decimal import Decimal

from model_base import Base, utcnow
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column


class AgentSetting(Base):
    """IT Admin-controlled agent configuration. Overrides environment defaults; every change is audited."""

    __tablename__ = "agent_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_by: Mapped[str] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class JudgmentRule(Base):
    """An agent judgment rule: guidance that steers a recommendation, never an audit rule and never a decision."""

    __tablename__ = "judgment_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exception_type: Mapped[str] = mapped_column(String(64), index=True)
    state: Mapped[str] = mapped_column(String(16), default="Candidate", index=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    origin: Mapped[str] = mapped_column(String(16), default="learned")
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    promoted_by: Mapped[str | None] = mapped_column(String(255))
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_by: Mapped[str | None] = mapped_column(String(255))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_judgment_rules_type_state", "exception_type", "state"),)


class JudgmentRuleVersion(Base):
    """One immutable version of a judgment rule. An edit adds a version and never changes an older one."""

    __tablename__ = "judgment_rule_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(36), ForeignKey("judgment_rules.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    # Conditions the rule applies under: store traits, amount band, tender, source system, currency.
    scope: Mapped[dict] = mapped_column(JSON, default=dict)
    # preferred_cause, proposed_action_class, required_evidence (tool names), handoff (bool).
    guidance: Mapped[dict] = mapped_column(JSON, default=dict)
    text: Mapped[str] = mapped_column(Text)
    change_note: Mapped[str | None] = mapped_column(Text)
    edited_by: Mapped[str] = mapped_column(String(255))
    edited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("rule_id", "version", name="uq_judgment_rule_version"),)


class JudgmentRuleEvidence(Base):
    """A decision that supports or contradicts a rule: the rule's provenance."""

    __tablename__ = "judgment_rule_evidence"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(36), ForeignKey("judgment_rules.id"), index=True)
    decision_signal_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    relation: Mapped[str] = mapped_column(String(16))  # supports | contradicts
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("rule_id", "decision_signal_id", name="uq_judgment_rule_evidence"),
    )


class JudgmentRuleApplication(Base):
    """Each time an agent used a rule, and what a person later decided about the recommendation it shaped."""

    __tablename__ = "judgment_rule_applications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(36), ForeignKey("judgment_rules.id"), index=True)
    rule_version: Mapped[int] = mapped_column(Integer)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    recommendation_id: Mapped[str] = mapped_column(String(36), index=True)
    effect: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[str | None] = mapped_column(String(16))  # accepted | overridden | rejected
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DecisionSignal(Base):
    """A flattened, queryable copy of one human decision, written when the decision is recorded.

    The learning loop reads these instead of the case tables, so it never touches the decision path.
    """

    __tablename__ = "decision_signals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    human_decision_id: Mapped[str] = mapped_column(String(36), unique=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    recommendation_id: Mapped[str] = mapped_column(String(36), index=True)
    exception_type: Mapped[str] = mapped_column(String(64), index=True)
    store_id: Mapped[str] = mapped_column(String(50))
    currency: Mapped[str | None] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0)
    disposition_type: Mapped[str] = mapped_column(String(50))
    action_class: Mapped[str] = mapped_column(String(50))
    expected_workflow: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(String(20))
    decision: Mapped[str] = mapped_column(String(50))
    reason: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(255))
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )

    __table_args__ = (Index("ix_decision_signals_type_decided", "exception_type", "decided_at"),)


class ApprovalPolicy(Base):
    """How one scenario (an exception type, optionally narrowed by scope) is approved: by a person, or automatically.

    A scenario starts as needs_approval. Switching it to auto is a request that a second person approves; narrowing it
    back takes effect at once.
    """

    __tablename__ = "approval_policies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scenario_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exception_type: Mapped[str] = mapped_column(String(64), index=True)
    scope: Mapped[dict] = mapped_column(JSON, default=dict)
    mode: Mapped[str] = mapped_column(String(20), default="needs_approval")  # needs_approval | auto
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    daily_cap: Mapped[int | None] = mapped_column(Integer)
    requested_mode: Mapped[str | None] = mapped_column(
        String(20)
    )  # a pending change to auto, awaiting approval
    requested_by: Mapped[str | None] = mapped_column(String(255))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str | None] = mapped_column(String(255))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_reason: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ApprovalPolicyUse(Base):
    """Each time a case was handled automatically under a policy, for the daily cap and the Auto-handled view."""

    __tablename__ = "approval_policy_uses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("approval_policies.id"), index=True
    )
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    recommendation_id: Mapped[str] = mapped_column(String(36), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[str | None] = mapped_column(String(255))
    undo_reason: Mapped[str | None] = mapped_column(Text)


class PromptVersion(Base):
    """One saved wording of an agent prompt. Exactly one version per prompt name is active; older ones stay for rollback."""

    __tablename__ = "agent_prompt_versions"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_agent_prompt_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(String(300), default="")
    is_active: Mapped[bool] = mapped_column(default=False)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromptProposal(Base):
    """A requested change to an agent prompt: new wording or a restore of an earlier version.
    Nothing changes for the agents until a different IT Admin approves it."""

    __tablename__ = "agent_prompt_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # "edit" or "restore"
    text: Mapped[str] = mapped_column(Text)
    restore_version: Mapped[int | None] = mapped_column(Integer)
    base_version: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default="Pending", index=True)
    proposed_by: Mapped[str] = mapped_column(String(255))
    proposed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(255))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(500))
    resulting_version: Mapped[int | None] = mapped_column(Integer)
