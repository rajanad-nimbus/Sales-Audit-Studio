"""Audit jobs: queued units of store-day work that worker processes claim and run."""

from datetime import datetime

from model_base import Base, utcnow
from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

PENDING, RUNNING, DONE, FAILED = "Pending", "Running", "Done", "Failed"
JOB_STATUSES = (PENDING, RUNNING, DONE, FAILED)
# Lower runs first: a person is waiting on these (manual retries, intra-day audit requests).
PERSON_WAITING, ORDINARY = 0, 1
# What asked for the job: an event (import, DCLOSE, close), a cutoff timer, or the safety-net
# sweep, which only finds work the events missed.
EVENT, CUTOFF, SWEEP = "event", "cutoff", "sweep"


class AuditJob(Base):
    """One queued unit of work for a store and business date (or settlement date)."""

    __tablename__ = "audit_jobs"
    __table_args__ = (
        # At most one job waits per kind and store-day; enqueuing again is a no-op.
        Index(
            "uq_audit_jobs_one_pending",
            "kind",
            "store_id",
            "business_date",
            unique=True,
            postgresql_where=text("status = 'Pending'"),
            sqlite_where=text("status = 'Pending'"),
        ),
        Index("ix_audit_jobs_claim", "status", "priority", "enqueued_at"),
        Index("ix_audit_jobs_scope", "kind", "store_id", "business_date", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(50))
    store_id: Mapped[str] = mapped_column(String(50))
    business_date: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default=PENDING)
    priority: Mapped[int] = mapped_column(Integer, default=ORDINARY)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_by: Mapped[str | None] = mapped_column(String(100))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    rerun_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # When the first rerun was asked for: the follow-up job is enqueued as of then.
    rerun_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(20), default=EVENT, server_default=EVENT)
    # Specific transactions a job must look at, for kinds that need them (return re-audits).
    transaction_ids: Mapped[list[str] | None] = mapped_column(JSON)
    policy_id: Mapped[str | None] = mapped_column(String(36))
    last_error: Mapped[str | None] = mapped_column(Text)
    enqueued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
