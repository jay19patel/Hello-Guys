"""SQLAlchemy ORM models for WebhookEventLog and OutboundWebhookEndpoint."""

from typing import Any

from sqlalchemy import JSON, Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin


class WebhookEventLog(TimestampMixin, Base):
    """Idempotent audit log + replay queue for every inbound provider webhook."""

    __tablename__ = "webhook_event_logs"
    __table_args__ = (
        UniqueConstraint("provider", "idempotency_key", name="uq_webhook_provider_idemp"),
        Index("ix_webhook_provider_status", "provider", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    account_ref: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="received", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    headers_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class OutboundWebhookEndpoint(TimestampMixin, Base):
    """Customer/automation webhook subscriptions (e.g., n8n/Zapier/custom integrations)."""

    __tablename__ = "webhook_outbound_endpoints"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    subscribed_events_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
