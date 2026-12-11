"""ORM exports for webhooks_gateway."""

from app.modules.webhooks_gateway.models.webhook_models import (
    OutboundWebhookEndpoint,
    WebhookEventLog,
)

__all__ = ["OutboundWebhookEndpoint", "WebhookEventLog"]
