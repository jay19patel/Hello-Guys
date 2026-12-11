"""Role-based access control enums and FastAPI permission guard abstractions."""

from dataclasses import dataclass
from enum import StrEnum

from app.core.exceptions import ForbiddenError, UnauthorizedError


class UserRole(StrEnum):
    """Canonical platform roles replacing Django Auth groups."""

    ADMIN = "Admin"
    AGENT = "Agent"
    VIEWER = "Viewer"
    SYSTEM_BOT = "SystemBot"


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Lightweight immutable identity attached to authenticated requests."""

    user_id: int
    username: str
    role: UserRole
    is_active: bool = True
    is_system_bot: bool = False


class RoleGuard:
    """Reusable callable policy checking whether a principal satisfies required roles."""

    def __init__(self, *allowed_roles: UserRole) -> None:
        self.allowed_roles = frozenset(allowed_roles)

    def verify(self, principal: AuthenticatedPrincipal | None) -> AuthenticatedPrincipal:
        if principal is None:
            raise UnauthorizedError("Authentication credentials were not provided.")
        if not principal.is_active:
            raise ForbiddenError("User account is inactive.", code="inactive_user")
        if self.allowed_roles and principal.role not in self.allowed_roles:
            raise ForbiddenError(
                "You do not have permission to perform this action.",
                code="insufficient_role",
            )
        return principal
