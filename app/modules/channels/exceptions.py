"""Domain exceptions for channels."""

from app.core.exceptions import ConflictError, ExternalServiceError, NotFoundError, ValidationError


class ChannelAccountNotFoundError(NotFoundError):
    default_code = "channels.account_not_found"


class ContactNotFoundError(NotFoundError):
    default_code = "channels.contact_not_found"


class ApprovalStateConflictError(ConflictError):
    default_code = "channels.approval_conflict"


class ChannelDeliveryError(ExternalServiceError):
    default_code = "channels.delivery_failed"


class ContactBlockedError(ValidationError):
    default_code = "channels.contact_blocked"
