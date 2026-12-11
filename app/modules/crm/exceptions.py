"""Domain exceptions for CRM."""

from app.core.exceptions import NotFoundError, ValidationError


class CustomerNotFoundError(NotFoundError):
    """Customer record does not exist."""

    default_code = "crm.customer_not_found"


class OpportunityNotFoundError(NotFoundError):
    """Opportunity record does not exist."""

    default_code = "crm.opportunity_not_found"


class MeetingNotFoundError(NotFoundError):
    """Meeting record does not exist."""

    default_code = "crm.meeting_not_found"


class MeetingTimeRangeError(ValidationError):
    """Meeting end_at must be strictly after start_at."""

    default_code = "crm.invalid_meeting_range"


class InvalidStageTransitionError(ValidationError):
    """Requested pipeline stage transition is not valid."""

    default_code = "crm.invalid_stage"
