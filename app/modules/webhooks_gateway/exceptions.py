"""Domain exceptions for webhooks_gateway."""

from app.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)


class WebhookSignatureError(ForbiddenError):
    default_code = "webhooks.invalid_signature"


class UnsupportedWebhookProviderError(ValidationError):
    default_code = "webhooks.unsupported_provider"


class WebhookLogNotFoundError(NotFoundError):
    default_code = "webhooks.log_not_found"


class WebhookNotConfiguredError(ServiceUnavailableError):
    default_code = "webhooks.not_configured"


class WebhookPayloadError(ValidationError):
    default_code = "webhooks.invalid_payload"
