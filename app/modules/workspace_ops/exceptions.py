"""Domain exceptions for workspace_ops."""

from app.core.exceptions import NotFoundError, ValidationError


class FollowUpNotFoundError(NotFoundError):
    """Follow-up task does not exist."""

    default_code = "workspace.followup_not_found"


class FollowUpTransitionError(ValidationError):
    """Invalid status transition or action on a follow-up."""

    default_code = "workspace.invalid_followup_action"


class BriefNotFoundError(NotFoundError):
    """Brief record does not exist."""

    default_code = "workspace.brief_not_found"
