"""Domain-level exception hierarchy decoupled from HTTP transport."""

from typing import Any


class AppError(Exception):
    """Base application error mapped centrally to a JSON ErrorResponse."""

    status_code: int = 500
    default_code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | list[Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details = details
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(AppError):
    """Requested resource does not exist."""

    status_code = 404
    default_code = "not_found"


class ConflictError(AppError):
    """Operation violates current state or uniqueness invariant."""

    status_code = 409
    default_code = "conflict"


class ForbiddenError(AppError):
    """Authenticated actor lacks required role or object permission."""

    status_code = 403
    default_code = "forbidden"


class UnauthorizedError(AppError):
    """Missing, expired, or invalid authentication credentials."""

    status_code = 401
    default_code = "unauthorized"


class ValidationError(AppError):
    """Domain validation error outside Pydantic schema checks."""

    status_code = 422
    default_code = "validation_error"


class RateLimitError(AppError):
    """Caller exceeded sliding-window rate threshold."""

    status_code = 429
    default_code = "rate_limit_exceeded"


class ExternalServiceError(AppError):
    """Upstream third-party API or worker dependency failed."""

    status_code = 502
    default_code = "external_service_error"


class ServiceUnavailableError(AppError):
    """Platform maintenance mode or disabled capability."""

    status_code = 503
    default_code = "service_unavailable"
