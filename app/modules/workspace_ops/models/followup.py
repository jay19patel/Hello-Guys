"""FollowUpChannel and FollowUp SQLAlchemy models."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin, utc_now


class FollowUpChannel(Base):
    """Channel tag for follow-up tasks (Call, WhatsApp, Email, Meeting, etc.)."""

    __tablename__ = "workspace_followup_channels"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    icon: Mapped[str] = mapped_column(String(40), default="check", nullable=False)
    color: Mapped[str] = mapped_column(String(24), default="#6366f1", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class FollowUp(TimestampMixin, Base):
    """Unified team follow-up, reminder, or quick todo task."""

    __tablename__ = "workspace_followups"
    __table_args__ = (
        Index("ix_followup_status_due", "status", "due_at"),
        Index("ix_followup_assignee", "assigned_to_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="todo", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    remind_before_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    recurrence: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    channel_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspace_followup_channels.id", ondelete="SET NULL"), nullable=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    assigned_to_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    related_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    related_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
