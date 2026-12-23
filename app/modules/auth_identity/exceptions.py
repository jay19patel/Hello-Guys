"""Domain exceptions for auth_identity."""

from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError


class InvalidCredentialsError(UnauthorizedError):
    """Google identity or refresh token failed verification."""

    default_code = "auth.invalid_credentials"


class InactiveUserError(ForbiddenError):
    """Account is disabled."""

    default_code = "auth.inactive_user"


class NotInvitedError(ForbiddenError):
    """The Google account is genuine but nobody invited it to this workspace."""

    default_code = "auth.not_invited"


class EmailAlreadyExistsError(ConflictError):
    """Email is already registered."""

    default_code = "auth.email_conflict"
