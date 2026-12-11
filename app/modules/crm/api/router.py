"""REST routers for CRM public lead intake, customers, pipeline, meetings, and billing."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from app.core.cache import cache_get_or_set_json, safe_bump_namespace_version
from app.core.dependencies import CacheDep
from app.core.rate_limit import RateLimiter
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.crm.api.schemas import (
    CustomerCreate,
    CustomerFactCreate,
    CustomerFactRead,
    CustomerRead,
    CustomerUpdate,
    LeadInquiryCreate,
    MeetingCreate,
    MeetingRead,
    MilestoneCreate,
    MilestoneRead,
    OpportunityRead,
    OpportunityStatusUpdate,
    ProposalCreate,
    ProposalRead,
    PublicLeadAck,
    ServiceCreate,
    ServiceRead,
    TranscriptCreate,
    TranscriptRead,
)
from app.modules.crm.dependencies import (
    BillingServiceDep,
    CrmAnalyticsDep,
    CustomerServiceDep,
    MeetingServiceDep,
    OpportunityServiceDep,
)
from app.shared.schemas import Page, PageParams

router = APIRouter(prefix="/crm", tags=["CRM"])

_lead_limiter = RateLimiter(scope="crm_public_leads", max_requests=10, window_seconds=3600)


@router.post(
    "/public/leads",
    response_model=PublicLeadAck,
    status_code=status.HTTP_201_CREATED,
    summary="Public website inquiry lead capture (rate-limited)",
)
async def create_public_lead(
    request: Request,
    payload: LeadInquiryCreate,
    cache: CacheDep,
    opps: OpportunityServiceDep,
) -> PublicLeadAck:
    await _lead_limiter.enforce(request, cache)
    # Anonymous input: no deal value, and never overwrite an existing customer's details.
    opp = await opps.create_lead_and_opportunity(
        customer_name=payload.customer_name,
        title=payload.title,
        email=payload.email,
        phone=payload.phone,
        company=payload.company,
        details=payload.details,
        service_id=payload.service_id,
        next_follow_up=payload.next_follow_up,
        source="website",
        allow_backfill=False,
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return PublicLeadAck(inquiry_id=opp.reference)


@router.post(
    "/services",
    response_model=ServiceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create CRM service",
)
async def create_service(
    payload: ServiceCreate, _staff: StaffPrincipalDep, opps: OpportunityServiceDep, cache: CacheDep
) -> ServiceRead:
    created = await opps.create_service(payload.name)
    await safe_bump_namespace_version(cache, "crm")
    return ServiceRead.model_validate(created)


@router.get("/customers", response_model=Page[CustomerRead], summary="List/search customers")
async def list_customers(
    _principal: CurrentPrincipalDep,
    service: CustomerServiceDep,
    q: str = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[CustomerRead]:
    res = await service.list_customers(query=q, params=PageParams(page=page, page_size=page_size))
    return Page(
        items=[CustomerRead.model_validate(c) for c in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post(
    "/customers",
    response_model=CustomerRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create or deduplicate CRM customer",
)
async def create_customer(
    payload: CustomerCreate,
    principal: StaffPrincipalDep,
    service: CustomerServiceDep,
    cache: CacheDep,
) -> CustomerRead:
    customer, _created = await service.get_or_create_customer(
        name=payload.name,
        job_title=payload.job_title,
        company=payload.company,
        industry=payload.industry,
        country=payload.country,
        lifecycle_stage=payload.lifecycle_stage,
        tags=payload.tags,
        email=payload.email,
        phone=payload.phone,
        instagram_username=payload.instagram_username,
        website=payload.website,
        notes=payload.notes,
        source=payload.source,
        owner_id=principal.user_id,
    )
    await safe_bump_namespace_version(cache, "crm")
    return CustomerRead.model_validate(customer)


@router.patch(
    "/customers/{customer_id}", response_model=CustomerRead, summary="Update CRM customer profile"
)
async def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    _staff: StaffPrincipalDep,
    service: CustomerServiceDep,
    cache: CacheDep,
) -> CustomerRead:
    updated = await service.update_customer(
        customer_id, changes=payload.model_dump(exclude_unset=True)
    )
    await safe_bump_namespace_version(cache, "crm")
    return CustomerRead.model_validate(updated)


@router.get("/customers/{customer_id}", response_model=CustomerRead, summary="Get customer detail")
async def get_customer(
    customer_id: int, _principal: CurrentPrincipalDep, service: CustomerServiceDep
) -> CustomerRead:
    return CustomerRead.model_validate(await service.get_customer(customer_id))


@router.get(
    "/customers/{customer_id}/facts",
    response_model=list[CustomerFactRead],
    summary="List active customer facts / talking points",
)
async def list_customer_facts(
    customer_id: int, _principal: CurrentPrincipalDep, service: CustomerServiceDep
) -> list[CustomerFactRead]:
    items = await service.get_talking_points(customer_id)
    return [CustomerFactRead.model_validate(f) for f in items]


@router.post(
    "/customers/{customer_id}/facts",
    response_model=CustomerFactRead,
    status_code=status.HTTP_201_CREATED,
    summary="Remember customer fact",
)
async def remember_customer_fact(
    customer_id: int,
    payload: CustomerFactCreate,
    _staff: StaffPrincipalDep,
    service: CustomerServiceDep,
) -> CustomerFactRead:
    fact = await service.remember_fact(
        customer_id=customer_id,
        kind=payload.kind,
        text=payload.text,
        importance=payload.importance,
        key=payload.key,
    )
    return CustomerFactRead.model_validate(fact)


@router.post(
    "/facts/{fact_id}/resolve",
    response_model=CustomerFactRead,
    summary="Resolve (archive) a customer fact",
)
async def resolve_customer_fact(
    fact_id: int, _staff: StaffPrincipalDep, service: CustomerServiceDep
) -> CustomerFactRead:
    return CustomerFactRead.model_validate(await service.resolve_fact(fact_id))


@router.get("/opportunities", response_model=Page[OpportunityRead], summary="List opportunities")
async def list_opportunities(
    _principal: CurrentPrincipalDep,
    opps: OpportunityServiceDep,
    status_filter: str | None = None,
    customer_id: int | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[OpportunityRead]:
    res = await opps.list_opportunities(
        status=status_filter,
        customer_id=customer_id,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[OpportunityRead.model_validate(o) for o in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post(
    "/opportunities",
    response_model=OpportunityRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create CRM lead and opportunity",
)
async def create_opportunity(
    payload: LeadInquiryCreate,
    principal: StaffPrincipalDep,
    opps: OpportunityServiceDep,
    cache: CacheDep,
) -> OpportunityRead:
    opp = await opps.create_lead_and_opportunity(
        customer_name=payload.customer_name,
        title=payload.title,
        email=payload.email,
        phone=payload.phone,
        company=payload.company,
        details=payload.details,
        estimated_value=payload.estimated_value,
        currency=payload.currency,
        service_id=payload.service_id,
        assigned_to_id=principal.user_id,
        next_follow_up=payload.next_follow_up,
        source="manual",
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return OpportunityRead.model_validate(opp)


@router.patch(
    "/opportunities/{opp_id}/status",
    response_model=OpportunityRead,
    summary="Transition opportunity stage",
)
async def update_opportunity_status(
    opp_id: int,
    payload: OpportunityStatusUpdate,
    principal: StaffPrincipalDep,
    opps: OpportunityServiceDep,
    cache: CacheDep,
) -> OpportunityRead:
    updated = await opps.set_status(
        opp_id=opp_id,
        new_status=payload.status,
        won_value=payload.won_value,
        lost_reason=payload.lost_reason,
        actor_id=principal.user_id,
    )
    await safe_bump_namespace_version(cache, "crm")
    return OpportunityRead.model_validate(updated)


@router.get("/meetings", response_model=Page[MeetingRead], summary="List CRM meetings")
async def list_meetings(
    _principal: CurrentPrincipalDep,
    service: MeetingServiceDep,
    customer_id: int | None = None,
    status_filter: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[MeetingRead]:
    res = await service.list_meetings(
        customer_id=customer_id,
        status=status_filter,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[MeetingRead.model_validate(m) for m in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post(
    "/meetings",
    response_model=MeetingRead,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule CRM meeting (auto-syncs Google Calendar + Google Meet when connected)",
)
async def create_meeting(
    payload: MeetingCreate,
    principal: StaffPrincipalDep,
    service: MeetingServiceDep,
    cache: CacheDep,
) -> MeetingRead:
    meeting = await service.schedule_meeting(
        title=payload.title,
        description=payload.description,
        customer_id=payload.customer_id,
        opportunity_id=payload.opportunity_id,
        start_at=payload.start_at,
        end_at=payload.end_at,
        timezone_name=payload.timezone,
        location=payload.location,
        attendees=payload.attendees,
        organizer_id=principal.user_id,
        sync_to_google=payload.sync_to_google,
        with_google_meet=payload.with_google_meet,
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return MeetingRead.model_validate(meeting)


@router.post(
    "/meetings/{meeting_id}/transcript",
    response_model=TranscriptRead,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and parse meeting transcript (VTT/SRT/speaker lines)",
)
async def add_transcript(
    meeting_id: int,
    payload: TranscriptCreate,
    _staff: StaffPrincipalDep,
    service: MeetingServiceDep,
) -> TranscriptRead:
    tr = await service.add_transcript(
        meeting_id=meeting_id,
        raw_text=payload.raw_text,
        source=payload.source,
        summary=payload.summary,
        language=payload.language,
    )
    return TranscriptRead.model_validate(tr)


@router.post(
    "/proposals",
    response_model=ProposalRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create commercial proposal",
)
async def create_proposal(
    payload: ProposalCreate, _staff: StaffPrincipalDep, billing: BillingServiceDep, cache: CacheDep
) -> ProposalRead:
    prop = await billing.create_proposal(
        opp_id=payload.opportunity_id,
        amount=payload.amount,
        currency=payload.currency,
        valid_until=payload.valid_until,
        document_url=payload.document_url,
        notes=payload.notes,
    )
    await safe_bump_namespace_version(cache, "crm")
    return ProposalRead.model_validate(prop)


@router.post(
    "/milestones",
    response_model=MilestoneRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create payment milestone",
)
async def create_milestone(
    payload: MilestoneCreate,
    _staff: StaffPrincipalDep,
    billing: BillingServiceDep,
    cache: CacheDep,
) -> MilestoneRead:
    ms = await billing.create_milestone(
        opp_id=payload.opportunity_id,
        amount=payload.amount,
        currency=payload.currency,
        due_date=payload.due_date,
        invoice_number=payload.invoice_number,
    )
    await safe_bump_namespace_version(cache, "crm")
    return MilestoneRead.model_validate(ms)


@router.post(
    "/milestones/{milestone_id}/paid",
    response_model=MilestoneRead,
    summary="Mark payment milestone paid",
)
async def mark_milestone_paid(
    milestone_id: int, _staff: StaffPrincipalDep, billing: BillingServiceDep, cache: CacheDep
) -> MilestoneRead:
    updated = await billing.mark_milestone_paid(milestone_id)
    await safe_bump_namespace_version(cache, "crm")
    return MilestoneRead.model_validate(updated)


@router.get("/analytics", summary="CRM pipeline & customer analytics summary")
async def crm_analytics(
    _principal: CurrentPrincipalDep, analytics: CrmAnalyticsDep, cache: CacheDep
) -> dict[str, object]:
    res = await cache_get_or_set_json(
        cache,
        "crm",
        "analytics",
        analytics.get_summary,
        ttl_seconds=60,
    )
    return dict(res)
