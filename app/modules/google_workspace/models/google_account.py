"""SQLAlchemy models for GoogleAccount (singleton) and GoogleFile."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import SingletonMixin, TimestampMixin


class GoogleAccount(SingletonMixin, TimestampMixin, Base):
    """Singleton Google OAuth configuration and encrypted refresh token."""

    __tablename__ = "google_accounts"

    client_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    scopes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    calendar_id: Mapped[str] = mapped_column(String(255), default="primary", nullable=False)
    root_folder_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GoogleFile(TimestampMixin, Base):
    """Index of Google Drive folders, Docs, and Google Sheets linked to customers."""

    __tablename__ = "google_files"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(
        String(32), default="file", nullable=False
    )  # folder | document | spreadsheet | file
    google_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    shared_with_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
