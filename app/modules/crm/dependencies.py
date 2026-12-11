"""FastAPI Depends() wiring for CRM."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import EventBusDep, UnitOfWorkDep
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
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.meeting_service import MeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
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


def get_billing_service(uow: UnitOfWorkDep) -> BillingService:
    return BillingService(
        uow=uow,
        opportunities=OpportunityRepository(uow.session),
        proposals=ProposalRepository(uow.session),
        milestones=PaymentMilestoneRepository(uow.session),
    )


def get_crm_analytics_service(uow: UnitOfWorkDep) -> CrmAnalyticsService:
    return CrmAnalyticsService(uow.session)


CustomerServiceDep = Annotated[CustomerService, Depends(get_customer_service)]
OpportunityServiceDep = Annotated[OpportunityService, Depends(get_opportunity_service)]
MeetingServiceDep = Annotated[MeetingService, Depends(get_meeting_service)]
BillingServiceDep = Annotated[BillingService, Depends(get_billing_service)]
CrmAnalyticsDep = Annotated[CrmAnalyticsService, Depends(get_crm_analytics_service)]
