"""SQLAlchemy models for connected Google accounts and GoogleFile."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import SingletonMixin, TimestampMixin


class GoogleConnectionMixin:
    """Columns of one connected Google account (encrypted refresh token, granted scopes)."""

    refresh_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    scopes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    calendar_id: Mapped[str] = mapped_column(String(255), default="primary", nullable=False)
    root_folder_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GoogleAccount(SingletonMixin, GoogleConnectionMixin, TimestampMixin, Base):
    """The business account used when no person is signed in (WhatsApp/website bot)."""

    __tablename__ = "google_accounts"

    client_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GoogleUserAccount(GoogleConnectionMixin, TimestampMixin, Base):
    """One person's own Google account, connected when they sign in."""

    __tablename__ = "google_user_accounts"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )


class GoogleCalendarSync(Base):
    """When a person's calendar was last read, and why it failed if it did."""

    __tablename__ = "google_calendar_syncs"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    # Set while a sync runs, so the worker and "Sync now" never do the same calendar twice.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GoogleCalendarEvent(Base):
    """Copy of one person's calendar event. Private: only ever shown to `user_id`."""

    __tablename__ = "google_calendar_events"
    __table_args__ = (Index("ix_google_calendar_events_user_end", "user_id", "end_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    google_event_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    location: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    event_url: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    meet_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class GoogleFile(TimestampMixin, Base):
    """Index of Google Drive folders, Docs, and Google Sheets linked to customers."""

    __tablename__ = "google_files"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Whose Drive holds the file; NULL = the business account (shown to everyone).
    owner_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(
        String(32), default="file", nullable=False
    )  # folder | document | spreadsheet | file
    google_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    shared_with_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
