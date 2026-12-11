"""Domain exceptions for CMS."""

from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    RateLimitError,
    ServiceUnavailableError,
)


class MaintenanceModeError(ServiceUnavailableError):
    """Site is currently in maintenance mode."""

    default_code = "cms.maintenance_mode"


class CmsFeatureDisabledError(NotFoundError):
    """Granular CMS API section is toggled off in SiteSettings."""

    default_code = "cms.endpoint_disabled"


class SlugConflictError(ConflictError):
    """Slug already exists."""

    default_code = "cms.slug_conflict"


class EngagementCooldownError(RateLimitError):
    """Visitor commented too recently."""

    default_code = "cms.comment_cooldown"
