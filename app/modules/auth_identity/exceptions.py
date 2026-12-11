"""Domain exceptions for auth_identity."""

from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError


class InvalidCredentialsError(UnauthorizedError):
    """Username/password or refresh token failed verification."""

    default_code = "auth.invalid_credentials"


class InactiveUserError(ForbiddenError):
    """Account is disabled."""

    default_code = "auth.inactive_user"


class UsernameAlreadyExistsError(ConflictError):
    """Username or email is already registered."""

    default_code = "auth.username_conflict"
