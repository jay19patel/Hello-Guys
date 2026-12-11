"""Domain exceptions for conversations."""

from app.core.exceptions import ConflictError, NotFoundError


class ConversationNotFoundError(NotFoundError):
    default_code = "conversations.not_found"


class HandoffStateError(ConflictError):
    default_code = "conversations.handoff_conflict"
