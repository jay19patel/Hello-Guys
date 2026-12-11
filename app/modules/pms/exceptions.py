"""Domain exceptions for PMS."""

from app.core.exceptions import ForbiddenError, NotFoundError, ValidationError


class ProjectNotFoundError(NotFoundError):
    default_code = "pms.project_not_found"


class TaskNotFoundError(NotFoundError):
    default_code = "pms.task_not_found"


class TaskCycleError(ValidationError):
    default_code = "pms.task_cycle"


class TreeLimitExceededError(ValidationError):
    default_code = "pms.tree_limit_exceeded"


class ProjectAccessDeniedError(ForbiddenError):
    default_code = "pms.access_denied"
