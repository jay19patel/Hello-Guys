"""FastAPI Depends() wiring for CRM."""

from typing import Annotated

from fastapi import Depends

from app.core.config import get_settings
from app.core.dependencies import CacheDep, EventBusDep, StorageDep, UnitOfWorkDep
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    CustomerFactRepository,
    CustomerRepository,
    MeetingRepository,
    MeetingTranscriptRepository,
    OpportunityRepository,
    PaymentMilestoneRepository,
    ProposalRepository,
    ServiceRepository,
)
from app.modules.crm.services.billing_analytics_service import (
    BillingService,
    CrmAnalyticsService,
)
from app.modules.crm.services.calendar_sync_service import CalendarSyncService
from app.modules.crm.services.customer_profile_service import CustomerProfileService
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.expense_service import ExpenseService
from app.modules.crm.services.meeting_service import MeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.crm.services.recording_service import RecordingService
from app.modules.google_workspace.dependencies import GoogleCalendarDep


def get_customer_service(uow: UnitOfWorkDep, bus: EventBusDep) -> CustomerService:
    return CustomerService(
        uow=uow,
        customers=CustomerRepository(uow.session),
        facts=CustomerFactRepository(uow.session),
        activities=ActivityRepository(uow.session),
        event_bus=bus,
    )


def get_opportunity_service(
    uow: UnitOfWorkDep,
    customer_svc: Annotated[CustomerService, Depends(get_customer_service)],
) -> OpportunityService:
    return OpportunityService(
        uow=uow,
        opportunities=OpportunityRepository(uow.session),
        services=ServiceRepository(uow.session),
        activities=ActivityRepository(uow.session),
        customer_service=customer_svc,
    )


def get_meeting_service(
    uow: UnitOfWorkDep,
    calendar: GoogleCalendarDep,
) -> MeetingService:
    return MeetingService(
        uow=uow,
        meetings=MeetingRepository(uow.session),
        transcripts=MeetingTranscriptRepository(uow.session),
        activities=ActivityRepository(uow.session),
        customers=CustomerRepository(uow.session),
        opportunities=OpportunityRepository(uow.session),
        calendar_port=calendar,
    )


def get_calendar_sync_service(
    uow: UnitOfWorkDep, calendar: GoogleCalendarDep, cache: CacheDep
) -> CalendarSyncService:
    return CalendarSyncService(uow=uow, calendar=calendar, cache=cache)


CalendarSyncDep = Annotated[CalendarSyncService, Depends(get_calendar_sync_service)]


def get_recording_service(uow: UnitOfWorkDep, storage: StorageDep) -> RecordingService:
    return RecordingService(uow=uow, storage=storage)


RecordingServiceDep = Annotated[RecordingService, Depends(get_recording_service)]


def get_billing_service(uow: UnitOfWorkDep) -> BillingService:
    return BillingService(
        uow=uow,
        opportunities=OpportunityRepository(uow.session),
        proposals=ProposalRepository(uow.session),
        milestones=PaymentMilestoneRepository(uow.session),
    )


def get_crm_analytics_service(uow: UnitOfWorkDep) -> CrmAnalyticsService:
    settings = get_settings()
    return CrmAnalyticsService(
        uow.session, base_currency=settings.base_currency, timezone=settings.timezone
    )


def get_customer_profile_service(uow: UnitOfWorkDep) -> CustomerProfileService:
    return CustomerProfileService(uow.session)


CustomerProfileDep = Annotated[CustomerProfileService, Depends(get_customer_profile_service)]
CustomerServiceDep = Annotated[CustomerService, Depends(get_customer_service)]
OpportunityServiceDep = Annotated[OpportunityService, Depends(get_opportunity_service)]
MeetingServiceDep = Annotated[MeetingService, Depends(get_meeting_service)]
BillingServiceDep = Annotated[BillingService, Depends(get_billing_service)]
CrmAnalyticsDep = Annotated[CrmAnalyticsService, Depends(get_crm_analytics_service)]


def get_expense_service(uow: UnitOfWorkDep) -> ExpenseService:
    settings = get_settings()
    return ExpenseService(uow, base_currency=settings.base_currency, timezone=settings.timezone)


ExpenseServiceDep = Annotated[ExpenseService, Depends(get_expense_service)]
