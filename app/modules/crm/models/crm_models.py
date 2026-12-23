"""SQLAlchemy 2.0 ORM models for CRM."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.constants import DEFAULT_TIMEZONE
from app.shared.mixins import TimestampMixin, utc_now


class Service(TimestampMixin, Base):
    """Offered agency service catalog linked to CRM opportunities."""

    __tablename__ = "crm_services"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Customer(TimestampMixin, Base):
    """CRM Customer / Contact account."""

    __tablename__ = "crm_customers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    job_title: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    company: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    industry: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    country: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    lifecycle_stage: Mapped[str] = mapped_column(String(32), default="lead", nullable=False)
    tags: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="", nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(40), default="", nullable=False, index=True)
    instagram_username: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    website: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="manual", nullable=False)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    drive_folder_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    drive_folder_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class CustomerFact(TimestampMixin, Base):
    """Structured memory/talking-point facts linked to a CRM customer."""

    __tablename__ = "crm_customer_facts"
    __table_args__ = (
        Index(
            "uq_crm_customer_fact_key",
            "customer_id",
            "key",
            unique=True,
            sqlite_where=text("key != ''"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("crm_customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), default="note", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    key: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    added_by_ai: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Opportunity(TimestampMixin, Base):
    """CRM sales pipeline deal / lead opportunity."""

    __tablename__ = "crm_opportunities"
    __table_args__ = (Index("ix_opp_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    reference: Mapped[str] = mapped_column(
        String(32),
        unique=True,
        default=lambda: f"opp_{uuid4().hex[:12]}",
        nullable=False,
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("crm_customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_services.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    estimated_value: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    won_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    expected_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    lost_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="new", nullable=False)
    assigned_to_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    next_follow_up: Mapped[date | None] = mapped_column(Date, nullable=True)
    thread_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class Activity(Base):
    """Timeline activity entry on a CRM customer/opportunity."""

    __tablename__ = "crm_activities"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("crm_customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_opportunities.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), default="note", nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class Meeting(TimestampMixin, Base):
    """Customer/opportunity meeting synced optionally with Google Calendar + Google Meet."""

    __tablename__ = "crm_meetings"
    __table_args__ = (
        CheckConstraint("end_at > start_at", name="meeting_end_after_start"),
        Index("ix_meeting_start_status", "start_at", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default=DEFAULT_TIMEZONE, nullable=False)
    location: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    attendees_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    organizer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # The project (and task) this meeting was about; seen only by people on that project.
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="scheduled", nullable=False)
    outcome: Mapped[str] = mapped_column(Text, default="", nullable=False)
    google_event_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    google_event_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    meet_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    sync_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MeetingTranscript(TimestampMixin, Base):
    """Uploaded or parsed transcript associated with a CRM Meeting."""

    __tablename__ = "crm_meeting_transcripts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("crm_meetings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(40), default="manual", nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    segments_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    action_items_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    key_decisions_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)


class MeetingRecording(TimestampMixin, Base):
    """Audio of a meeting. `status`: stored, queued, processing, done or failed (speech to text)."""

    __tablename__ = "crm_meeting_recordings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    meeting_id: Mapped[int] = mapped_column(
        ForeignKey("crm_meetings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(300), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="stored", nullable=False, index=True)
    error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    uploaded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Proposal(TimestampMixin, Base):
    """Commercial proposal sent for an opportunity."""

    __tablename__ = "crm_proposals"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("crm_opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    document_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class PaymentMilestone(TimestampMixin, Base):
    """Scheduled or paid billing milestone for an opportunity."""

    __tablename__ = "crm_payment_milestones"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("crm_opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    invoice_number: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Expense(TimestampMixin, Base):
    """Money spent, recorded by hand. Linked to a customer/deal when it is a client cost."""

    __tablename__ = "crm_expenses"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # shortcut: amounts are in BASE_CURRENCY only; add a currency column if you bill abroad.
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(24), default="other", nullable=False)
    vendor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    recurring: Mapped[str] = mapped_column(String(10), default="", nullable=False)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ExpenseBudget(TimestampMixin, Base):
    """Spending limit per day or month; an optional category narrows what counts."""

    __tablename__ = "crm_expense_budgets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    period: Mapped[str] = mapped_column(String(10), default="monthly", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(24), default="", nullable=False)


class ExpenseCategory(TimestampMixin, Base):
    """A category you created (built-in ones live in code)."""

    __tablename__ = "crm_expense_categories"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(60), nullable=False)
