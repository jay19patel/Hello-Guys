"""SQLAlchemy 2.0 ORM models for provider-agnostic omnichannel messaging & Auto-DM."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import SingletonMixin, TimestampMixin, utc_now

_REQUIRED_SCOPES: dict[str, tuple[str, ...]] = {
    "instagram": (
        "instagram_basic",
        "instagram_manage_messages",
        "instagram_manage_comments",
        "pages_manage_metadata",
    ),
    "whatsapp": ("whatsapp_business_messaging", "whatsapp_business_management"),
    "facebook": ("pages_messaging", "pages_manage_metadata", "pages_read_engagement"),
}
_PLATFORM_LABELS: dict[str, str] = {
    "whatsapp": "WhatsApp Cloud API",
    "instagram": "Instagram Messaging API",
    "facebook": "Facebook Messenger",
    "messenger": "Facebook Messenger",
    "telegram": "Telegram Bot",
    "email": "Email (Gmail / SMTP)",
    "google_chat": "Google Chat",
}
_TOKEN_WARN_DAYS = 7


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize SQLite-read naive timestamps to UTC-aware datetimes."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class ChannelGlobalConfig(SingletonMixin, TimestampMixin, Base):
    """Singleton global Meta/Webhook secret configuration."""

    __tablename__ = "channel_global_configs"

    app_name: Mapped[str] = mapped_column(
        String(120), default="Hello-Guys Omnichannel", nullable=False
    )
    verify_token: Mapped[str] = mapped_column(
        String(160), default="hello-guys-verify", nullable=False
    )
    app_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    graph_api_version: Mapped[str] = mapped_column(String(24), default="v21.0", nullable=False)
    webhook_log_retention_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    signature_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ChannelAccount(TimestampMixin, Base):
    """Connected messaging account (WhatsApp, Instagram, Facebook, Telegram, etc.)."""

    __tablename__ = "channel_accounts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    access_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verify_token: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    webhook_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ai_auto_reply: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ai_require_approval: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(80), default="website_assistant", nullable=False)
    token_type: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    token_is_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    token_data_access_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    token_scopes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    token_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    @property
    def platform_label(self) -> str:
        """Human-readable channel platform name."""
        return _PLATFORM_LABELS.get(self.platform, self.platform.title())

    @property
    def token_deadline(self) -> datetime | None:
        """Earliest timestamp when the saved token stops working, or None."""
        dates = [
            d
            for d in (
                _as_utc(self.token_expires_at),
                _as_utc(self.token_data_access_expires_at),
            )
            if d is not None
        ]
        return min(dates) if dates else None

    @property
    def token_health(self) -> str:
        """Return token health state: missing | unknown | invalid | expired | expiring | ok."""
        if not self.access_token_encrypted:
            return "missing"
        if self.token_checked_at is None or self.token_is_valid is None:
            return "unknown"
        if not self.token_is_valid:
            return "invalid"
        deadline = self.token_deadline
        now = utc_now()
        if deadline is not None and deadline <= now:
            return "expired"
        if deadline is not None and (deadline - now) < timedelta(days=_TOKEN_WARN_DAYS):
            return "expiring"
        return "ok"

    @property
    def missing_scopes(self) -> list[str]:
        """Required Graph API scopes missing from the last inspected token."""
        if self.token_checked_at is None or (
            not self.token_scopes_json and not self.token_type
        ):
            return []
        canonical = "facebook" if self.platform == "messenger" else self.platform
        required = _REQUIRED_SCOPES.get(canonical, ())
        granted = set(self.token_scopes_json or [])
        return [scope for scope in required if scope not in granted]


class ChannelContact(TimestampMixin, Base):
    """External messaging user linked to a ChannelAccount."""

    __tablename__ = "channel_contacts"
    __table_args__ = (
        UniqueConstraint("account_id", "external_user_id", name="uq_channel_contact_acct_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("channel_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_user_id: Mapped[str] = mapped_column(String(160), nullable=False)
    name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    username: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    profile_pic_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ChannelMessage(Base):
    """Idempotent inbound or outbound channel message."""

    __tablename__ = "channel_messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("channel_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[int] = mapped_column(
        ForeignKey("channel_contacts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sent_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    external_message_id: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)  # incoming | outgoing
    message_type: Mapped[str] = mapped_column(String(32), default="text", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="received", nullable=False)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PendingAIReply(TimestampMixin, Base):
    """Human-in-the-loop approval queue for AI-drafted channel replies (CAS guarded)."""

    __tablename__ = "channel_pending_ai_replies"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("channel_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[int] = mapped_column(
        ForeignKey("channel_contacts.id", ondelete="CASCADE"), nullable=False
    )
    inbound_message_id: Mapped[int] = mapped_column(
        ForeignKey("channel_messages.id", ondelete="CASCADE"), nullable=False
    )
    suggested_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="pending", nullable=False
    )  # pending | sending | approved | rejected | failed
    reviewed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AutoReplyRule(TimestampMixin, Base):
    """Keyword-triggered Auto-DM rule for Instagram/Facebook post comments."""

    __tablename__ = "channel_auto_reply_rules"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("channel_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    media_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    keywords_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    reply_text: Mapped[str] = mapped_column(Text, nullable=False)
    public_reply: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AutoReplyLog(Base):
    """Idempotent execution log preventing duplicate Auto-DMs per comment_id."""

    __tablename__ = "channel_auto_reply_logs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(
        ForeignKey("channel_auto_reply_rules.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("channel_accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("channel_contacts.id", ondelete="SET NULL"), nullable=True
    )
    media_id: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    comment_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    external_trigger_id: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="sent", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
