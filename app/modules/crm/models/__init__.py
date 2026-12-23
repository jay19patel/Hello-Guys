"""ORM exports for CRM."""

from app.modules.crm.models.crm_models import (
    Activity,
    Customer,
    CustomerFact,
    Expense,
    ExpenseBudget,
    ExpenseCategory,
    Meeting,
    MeetingRecording,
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
    "Expense",
    "ExpenseBudget",
    "ExpenseCategory",
    "Meeting",
    "MeetingRecording",
    "MeetingTranscript",
    "Opportunity",
    "PaymentMilestone",
    "Proposal",
    "Service",
]
