"""Persistence models owned by canonical transaction processing."""

from datetime import datetime
from decimal import Decimal

from model_base import Base, business_date_check, utcnow
from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from apps.ingest.pos_formats.standard import client_tender_code
from apps.transactions.detail import voucher_kind_for


class CanonicalTransaction(Base):
    """Normalized business record with complete lineage"""

    __tablename__ = "canonical_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    business_date: Mapped[str] = mapped_column(String(10), index=True)
    transaction_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processing_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settlement_date: Mapped[str] = mapped_column(String(10))
    transaction_type: Mapped[str] = mapped_column(String(50), index=True)
    transaction_subtype: Mapped[str | None] = mapped_column(String(50))
    source_lineage: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    signed_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    quantity: Mapped[int | None] = mapped_column(Integer)
    store_id: Mapped[str] = mapped_column(String(50), index=True)
    chain_id: Mapped[str | None] = mapped_column(String(100), index=True)
    banner_id: Mapped[str | None] = mapped_column(String(100), index=True)
    customer_id: Mapped[str | None] = mapped_column(String(100), index=True)
    customer_identification_type: Mapped[str | None] = mapped_column(String(50))
    customer_details: Mapped[dict | None] = mapped_column(JSON)
    customer_attributes: Mapped[dict | None] = mapped_column(JSON)
    user_references: Mapped[dict | None] = mapped_column(JSON)
    paid_out_details: Mapped[dict | None] = mapped_column(JSON)
    register_id: Mapped[str | None] = mapped_column(String(50))
    cashier_id: Mapped[str | None] = mapped_column(String(100))
    salesperson_id: Mapped[str | None] = mapped_column(String(100))
    channel_id: Mapped[str] = mapped_column(String(50))
    tender_type: Mapped[str | None] = mapped_column(String(50), index=True)
    payment_reference: Mapped[str | None] = mapped_column(String(255), index=True)
    settlement_reference: Mapped[str | None] = mapped_column(String(255))
    reconciliation_status: Mapped[str] = mapped_column(String(50), default="Unmatched", index=True)
    source_record_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("source_records.id"), index=True
    )
    disposition: Mapped[str] = mapped_column(String(50), default="Open")
    # Returns point at the sale they reverse. The reference is what the feed sent; the id is set once that sale is found.
    original_reference: Mapped[str | None] = mapped_column(String(255))
    original_transaction_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("canonical_transactions.id")
    )
    # The reversed sale's business date, set whenever original_transaction_id is.
    original_business_date: Mapped[str | None] = mapped_column(String(10))
    return_reason: Mapped[str | None] = mapped_column(String(255))
    # The register's own transaction number, used to find numbers missing from its sequence.
    transaction_number: Mapped[str | None] = mapped_column(String(30))
    # Opaque source transaction identifier used when one source event maps to multiple records.
    source_transaction_group_id: Mapped[str | None] = mapped_column(String(255), index=True)
    detail_status: Mapped[str] = mapped_column(
        String(20), default="No detail", server_default="No detail"
    )  # No detail | Balanced | Unbalanced
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        business_date_check("canonical_transactions"),
        business_date_check("canonical_transactions", "original_business_date", nullable=True),
        CheckConstraint(
            "original_transaction_id IS NULL OR original_business_date IS NOT NULL",
            name="ck_ct_original_business_date",
        ),
        Index("ix_ct_store_business_date_type", "store_id", "business_date", "transaction_type"),
        Index("ix_ct_store_type_event_id", "store_id", "transaction_type", "event_timestamp", "id"),
        Index(
            "ix_ct_source_settlement_store",
            "source_lineage",
            "settlement_date",
            "store_id",
        ),
        Index("ix_ct_original_reference", "original_reference"),
        Index("ix_ct_original_transaction_id", "original_transaction_id"),
        Index("ix_ct_detail_status", "detail_status"),
        Index(
            "ix_ct_pending_return_link",
            "store_id",
            "original_reference",
            "id",
            postgresql_where=text(
                "transaction_type = 'Return' AND original_transaction_id IS NULL"
            ),
            sqlite_where=text("transaction_type = 'Return' AND original_transaction_id IS NULL"),
        ),
    )


class TransactionLine(Base):
    """One item sold or returned. Amounts are signed like the transaction (returns are negative)."""

    __tablename__ = "transaction_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_transactions.id"), index=True
    )
    # A copy of the transaction's business date, filled when the row is inserted and never changed.
    business_date: Mapped[str] = mapped_column(String(10))
    business_date_parent = ("CanonicalTransaction", "transaction_id")
    __table_args__ = (business_date_check("transaction_lines"),)
    line_no: Mapped[int] = mapped_column(Integer)
    item_code: Mapped[str] = mapped_column(String(100), index=True)
    description: Mapped[str | None] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    original_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    price_override_reason: Mapped[str | None] = mapped_column(String(255))
    source_attributes: Mapped[dict | None] = mapped_column(JSON)
    # GIFTCARD, MCR or VIRTUAL when the line sells or issues a voucher, from its number range.
    voucher_kind: Mapped[str | None] = mapped_column(String(12))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    tax_code: Mapped[str | None] = mapped_column(String(30))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=0, server_default="0")
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0, server_default="0")
    return_reason: Mapped[str | None] = mapped_column(String(255))

    @property
    def item_type(self) -> str:
        attributes = self.source_attributes or {}
        return attributes.get("item_type") or ("GCN" if self.voucher_kind else "ITEM")

    @property
    def item_status(self) -> str:
        attributes = self.source_attributes or {}
        return (
            attributes.get("item_status")
            or attributes.get("item_status_code")
            or ("Return" if self.quantity < 0 else "Sale")
        )

    @property
    def item_voucher_kind(self) -> str | None:
        return voucher_kind_for(self.item_code)


class TransactionTax(Base):
    """Tax (VAT) summarized by code for a transaction."""

    __tablename__ = "transaction_taxes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_transactions.id"), index=True
    )
    # A copy of the transaction's business date, filled when the row is inserted and never changed.
    business_date: Mapped[str] = mapped_column(String(10))
    business_date_parent = ("CanonicalTransaction", "transaction_id")
    __table_args__ = (business_date_check("transaction_taxes"),)
    tax_code: Mapped[str] = mapped_column(String(30))
    tax_name: Mapped[str] = mapped_column(String(100))
    rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=0, server_default="0")
    taxable_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0, server_default="0")
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=0, server_default="0")


class TransactionDiscount(Base):
    """A reduction applied to the sale: promotion, coupon, voucher or manual. line_no is null when it applies to the whole sale."""

    __tablename__ = "transaction_discounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_transactions.id"), index=True
    )
    # A copy of the transaction's business date, filled when the row is inserted and never changed.
    business_date: Mapped[str] = mapped_column(String(10))
    business_date_parent = ("CanonicalTransaction", "transaction_id")
    __table_args__ = (business_date_check("transaction_discounts"),)
    line_no: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20), index=True)
    code: Mapped[str | None] = mapped_column(String(100), index=True)
    description: Mapped[str | None] = mapped_column(String(255))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))


class TransactionTender(Base):
    """How the sale was paid. Several tenders can split one transaction (for example card plus voucher)."""

    __tablename__ = "transaction_tenders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_transactions.id"), index=True
    )
    # A copy of the transaction's business date, filled when the row is inserted and never changed.
    business_date: Mapped[str] = mapped_column(String(10))
    business_date_parent = ("CanonicalTransaction", "transaction_id")
    __table_args__ = (business_date_check("transaction_tenders"),)
    tender_type: Mapped[str] = mapped_column(String(30), index=True)
    # The client's own tender code (VISA, AMEX, MCRISSUE...) that the per-tender totals separate.
    client_tender_code: Mapped[str | None] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    reference: Mapped[str | None] = mapped_column(String(255))
    authorization: Mapped[str | None] = mapped_column(String(100))
    source_attributes: Mapped[dict | None] = mapped_column(JSON)

    @property
    def effective_client_tender_code(self) -> str | None:
        if self.client_tender_code:
            return self.client_tender_code
        attributes = self.source_attributes or {}
        group = attributes.get("tender_group")
        type_id = attributes.get("tender_type_id")
        if isinstance(group, str) and type_id is not None:
            return client_tender_code(group, str(type_id), self.amount)
        return None


from apps.transactions import (
    business_date as _business_date,  # noqa: E402,F401  (registers the hooks)
)
