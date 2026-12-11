"""BriefCategory and Brief SQLAlchemy models (replacing Django GenericForeignKey)."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin, utc_now


class BriefCategory(Base):
    """Category grouping workspace briefs (Meeting Prep, Daily Digest, Customer Brief)."""

    __tablename__ = "workspace_brief_categories"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    icon: Mapped[str] = mapped_column(String(40), default="file-text", nullable=False)
    color: Mapped[str] = mapped_column(String(24), default="#0ea5e9", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class Brief(TimestampMixin, Base):
    """AI- or rule-generated operational brief linked via typed target_type + target_id."""

    __tablename__ = "workspace_briefs"
    __table_args__ = (
        Index("ix_brief_target", "target_type", "target_id"),
        Index("ix_brief_date_status", "brief_date", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspace_brief_categories.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    app_scope: Mapped[str] = mapped_column(String(64), default="workspace", nullable=False)
    agent_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    target_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    key_points_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    next_plan_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    brief_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="new", nullable=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    for_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
