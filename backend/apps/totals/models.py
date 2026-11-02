"""Persistence models for configured totals and sales-audit errors."""

from datetime import datetime
from decimal import Decimal

from model_base import Base, utcnow
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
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

from apps.totals.identifiers import total_id_from_insert


class AuditTotalDefinition(Base):
    """Retailer-defined total evaluated against immutable canonical transactions."""

    __tablename__ = "audit_total_definitions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    # Stable ReSA-style identifier shared by every revision of the logical total.
    total_id: Mapped[str | None] = mapped_column(
        String(10), default=total_id_from_insert, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    description: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[str | None] = mapped_column(String(10))
    end_date: Mapped[str | None] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(
        String(50), default="Miscellaneous", server_default="Miscellaneous"
    )
    reporting_category: Mapped[str] = mapped_column(
        String(50), default="Miscellaneous", server_default="Miscellaneous"
    )
    over_short_group: Mapped[str | None] = mapped_column(String(32))
    over_short_operator: Mapped[str | None] = mapped_column(String(8))
    calculation_basis: Mapped[str] = mapped_column(String(32), default="Raw", server_default="Raw")
    # Worksheet (draft) and Pending Approval revisions are stored and audited, never calculated.
    status: Mapped[str] = mapped_column(String(24), default="Active", server_default="Active")
    aggregation: Mapped[str] = mapped_column(String(16), default="Sum")
    measure: Mapped[str] = mapped_column(
        String(16), default="Amount", server_default="Amount"
    )  # Amount (header amount) | Tax (tax recorded in the detail)
    source_system: Mapped[str | None] = mapped_column(String(50))
    transaction_types: Mapped[list] = mapped_column(JSON, default=list)
    tender_type: Mapped[str | None] = mapped_column(String(50))
    level: Mapped[str] = mapped_column(String(24), default="Store")
    corresponds_to_rtlog: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    store_override_allowed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    hq_override_allowed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    system_calculated: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_with_wizard: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    required_by_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    display_group: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    realms: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    joins: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    parameters: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    rollups: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    restrictions: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    combined_total_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    combined_total_operators: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    combined_operator: Mapped[str | None] = mapped_column(String(1))
    location_traits: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    usages: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    report_usages: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    sql_statement: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    # Set when the editor submits a draft for approval; the approver must be someone else.
    submitted_by: Mapped[str | None] = mapped_column(String(255))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_impact_fingerprint: Mapped[str | None] = mapped_column(String(64))
    activation_group_id: Mapped[str | None] = mapped_column(String(36))
    approved_by: Mapped[str | None] = mapped_column(String(255))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_audit_total_definitions_name_revision", "name", "revision", unique=True),
    )


class TotalDefinitionActivationGroup(Base):
    """Atomic approval record for interdependent total-definition revisions."""

    __tablename__ = "total_definition_activation_groups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    member_definition_ids: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="Pending Approval")
    impact_fingerprint: Mapped[str] = mapped_column(String(64))
    submitted_by: Mapped[str] = mapped_column(String(255))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    approved_by: Mapped[str | None] = mapped_column(String(255))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_by: Mapped[str | None] = mapped_column(String(255))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    return_reason: Mapped[str | None] = mapped_column(Text)


class SalesAuditErrorDefinition(Base):
    __tablename__ = "sales_audit_error_definitions"
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    short_description: Mapped[str] = mapped_column(String(255))
    form: Mapped[str | None] = mapped_column(String(100))
    tab: Mapped[str | None] = mapped_column(String(100))
    recommended_solution: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Store or HQ request = Sales Auditor. Finance remains the independent approver.
    override_authority: Mapped[str] = mapped_column(
        String(10), default="HQ", server_default="HQ", nullable=False
    )
    # When configured, only listed destinations are blocked by this error. An empty list
    # explicitly means the error is informational for downstream systems.
    export_impact_configured: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    export_block_destinations: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")

    __table_args__ = (
        CheckConstraint(
            "override_authority IN ('Store', 'HQ', 'Both')",
            name="ck_sales_audit_error_override_authority",
        ),
    )


class ExternalTotalAdjustmentImport(Base):
    """One submitted Oracle IntCon000047 file, including its rejected rows."""

    __tablename__ = "external_total_adjustment_imports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    header_timestamp: Mapped[str] = mapped_column(String(14))
    source_sha256: Mapped[str] = mapped_column(String(64))
    record_count: Mapped[int] = mapped_column(Integer)
    staged_count: Mapped[int] = mapped_column(Integer)
    rejected_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    rejects: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("source_sha256", name="uq_external_total_adjustment_file"),)


class ExternalTotalAdjustment(Base):
    """Immutable SA_HQ_VALUE intake row awaiting explicit local total mapping."""

    __tablename__ = "external_total_adjustments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    import_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("external_total_adjustment_imports.id"), index=True
    )
    line_id: Mapped[int] = mapped_column(Integer)
    source_system: Mapped[str] = mapped_column(String(6))
    sign: Mapped[str] = mapped_column(String(1))
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    total_sequence: Mapped[str] = mapped_column(String(20))
    store_id: Mapped[str] = mapped_column(String(50), index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    total_id: Mapped[str] = mapped_column(String(10))
    reference_1: Mapped[str] = mapped_column(String(30), default="")
    reference_2: Mapped[str] = mapped_column(String(30), default="")
    reference_3: Mapped[str] = mapped_column(String(30), default="")
    status: Mapped[str] = mapped_column(String(20), default="Unmapped", server_default="Unmapped")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("import_id", "line_id", name="uq_external_total_adjustment_line"),
        Index("ix_external_total_adjustment_day", "store_id", "business_date", "status"),
    )
