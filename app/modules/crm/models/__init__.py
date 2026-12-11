"""ORM exports for CRM."""

from app.modules.crm.models.crm_models import (
    Activity,
    Customer,
    CustomerFact,
    Meeting,
    MeetingTranscript,
    Opportunity,
    PaymentMilestone,
    Proposal,
    Service,
)

__all__ = [
    "Activity",
    "Customer",
    "CustomerFact",
    "Meeting",
    "MeetingTranscript",
    "Opportunity",
    "PaymentMilestone",
    "Proposal",
    "Service",
]
