"""Backward-compatible re-export of core.roles."""

from core.roles import (  # noqa: F401
    ADMIN,
    AGENT,
    LEVEL,
    ROLES,
    VIEWER,
    HasRole,
    RoleRequiredMixin,
    get_role,
    has_role,
    notify_team,
    set_role,
    team,
)
