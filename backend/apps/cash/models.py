"""Persistence models owned by cash-office controls."""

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
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column


class CashControl(Base):
    """Cash-office declaration for one store day, register/cashier and tender."""

    __tablename__ = "cash_controls"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(50), index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    register_id: Mapped[str | None] = mapped_column(String(50), index=True)
    cashier_id: Mapped[str | None] = mapped_column(String(100), index=True)
    tender_type: Mapped[str] = mapped_column(String(50), default="Cash")
    declared_cash: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0)
    paid_out: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0)
    safe_drop: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0)
    expected_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    variance_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    status: Mapped[str] = mapped_column(String(24), default="Declared")
    declared_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        Index("ix_cash_controls_store_date_tender", "store_id", "business_date", "tender_type"),
    )


class CashDeposit(Base):
    """Banked cash deposit reconciled to declared cash controls."""

    __tablename__ = "cash_deposits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(50), index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    deposit_reference: Mapped[str] = mapped_column(String(100), unique=True)
    bank_account: Mapped[str | None] = mapped_column(String(100))
    deposited_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    expected_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    variance_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    status: Mapped[str] = mapped_column(String(24), default="Recorded")
    recorded_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_cash_deposits_store_date", "store_id", "business_date"),)


class ACHAdjustment(Base):
    """Audited next-day ACH movement adjustment for a bank or store."""

    __tablename__ = "ach_adjustments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    record_type: Mapped[str] = mapped_column(String(10), index=True)
    store_id: Mapped[str | None] = mapped_column(String(50), index=True)
    bank_id: Mapped[str] = mapped_column(String(50), index=True)
    account_reference: Mapped[str | None] = mapped_column(String(100))
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD")
    adjustment_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    note: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(
        String(12), default="Active", server_default="Active", index=True
    )
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reversed_by: Mapped[str | None] = mapped_column(String(255))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_ach_adjustments_bank_day", "bank_id", "business_date"),
        Index("ix_ach_adjustments_store_day", "store_id", "business_date"),
        CheckConstraint("record_type IN ('Bank', 'Store')", name="ck_ach_adjustment_type"),
        CheckConstraint(
            "status IN ('Active', 'Reversed', 'Deleted')", name="ck_ach_adjustment_status"
        ),
        CheckConstraint(
            "(record_type = 'Bank' AND store_id IS NULL) OR (record_type = 'Store' AND store_id IS NOT NULL)",
            name="ck_ach_adjustment_scope",
        ),
    )


class ACHStoreEstimate(Base):
    """Versioned Finance estimate for one store's next-day transfer calculation."""

    __tablename__ = "ach_store_estimates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(50), index=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD", server_default="USD")
    estimated_deposit: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    today_estimated_adjustment: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    rationale: Mapped[str] = mapped_column(String(500))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_ach_store_estimates_latest", "store_id", "business_date", "version"),
        CheckConstraint("estimated_deposit >= 0", name="ck_ach_estimate_nonnegative"),
    )


class ACHTransferConfiguration(Base):
    """Singleton ACH transfer classification metadata; bank credentials remain external."""

    __tablename__ = "ach_transfer_configuration"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    originator_name: Mapped[str | None] = mapped_column(String(100))
    originator_id: Mapped[str | None] = mapped_column(String(20))
    banks: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    updated_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Bank(Base):
    """A bank the retailer deposits with. Account credentials never live here."""

    __tablename__ = "banks"
    bank_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    updated_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BankStore(Base):
    """One store's account at one bank. The consolidating account is where its ACH transfer lands.

    ``account_reference`` names the account in the deployment secret manager; the account and
    routing numbers themselves are never stored or shown here.
    """

    __tablename__ = "bank_stores"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    bank_id: Mapped[str] = mapped_column(String(50), ForeignKey("banks.bank_id"))
    store_id: Mapped[str] = mapped_column(String(50))
    account_type: Mapped[str] = mapped_column(String(10))
    consolidating: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    account_reference: Mapped[str] = mapped_column(String(100))
    partner_country: Mapped[str] = mapped_column(String(2))
    partner_currency: Mapped[str] = mapped_column(String(3))
    updated_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("bank_id", "store_id", name="uq_bank_store"),
        CheckConstraint("account_type IN ('Checking', 'Savings')", name="ck_bank_store_type"),
        Index("ix_bank_stores_store", "store_id"),
        # A store has at most one consolidating account.
        Index(
            "uq_bank_store_consolidating",
            "store_id",
            unique=True,
            sqlite_where=text("consolidating"),
            postgresql_where=text("consolidating"),
        ),
    )
