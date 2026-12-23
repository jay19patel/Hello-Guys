"""Opportunity pipeline orchestration and lead capture service."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.core.base_service import BaseService
from app.core.exceptions import ValidationError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.exceptions import (
    InvalidStageTransitionError,
    OpportunityNotFoundError,
)
from app.modules.crm.models.crm_models import Activity, Opportunity, Service
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    OpportunityRepository,
    ServiceRepository,
)
from app.modules.crm.services.customer_service import CustomerService
from app.shared.schemas import Page, PageParams

VALID_STAGES: tuple[str, ...] = ("new", "contacted", "qualified", "proposal", "won", "lost")


class OpportunityService(BaseService):
    """Manages CRM sales pipeline deals, stage transitions, and services."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        opportunities: OpportunityRepository,
        services: ServiceRepository,
        activities: ActivityRepository,
        customer_service: CustomerService,
    ) -> None:
        self._uow = uow
        self._opps = opportunities
        self._services = services
        self._activities = activities
        self._customers = customer_service

    async def create_service(self, name: str) -> Service:
        existing = await self._services.get_by_name(name)
        if existing is not None:
            return existing
        svc = Service(name=name.strip())
        await self._services.add(svc)
        await self._uow.commit()
        return svc

    async def create_lead_and_opportunity(
        self,
        *,
        customer_name: str,
        title: str,
        email: str = "",
        phone: str = "",
        company: str = "",
        details: str = "",
        estimated_value: Decimal = Decimal("0.00"),
        currency: str = "INR",
        service_id: int | None = None,
        assigned_to_id: int | None = None,
        next_follow_up: date | None = None,
        source: str = "manual",
        thread_id: str = "",
        allow_backfill: bool = True,
        customer_id: int | None = None,
        instagram_username: str = "",
    ) -> Opportunity:
        if service_id is not None and await self._services.get_by_id(service_id) is None:
            raise ValidationError(
                f"Service {service_id} does not exist.", code="crm.invalid_service"
            )
        if customer_id is not None:
            # Caller picked an exact customer (Customer 360 page): never match or create.
            customer, _created = await self._customers.get_customer(customer_id), False
        else:
            customer, _created = await self._customers.get_or_create_customer(
                name=customer_name,
                email=email,
                phone=phone,
                instagram_username=instagram_username,
                company=company,
                source=source,
                owner_id=assigned_to_id,
                commit=False,
                allow_backfill=allow_backfill,
            )
        if not _created and source == "website":
            # A double-click or refresh on the public form must not open a second deal.
            recent, _ = await self._opps.list_filtered(customer_id=customer.id, limit=5)
            cutoff = datetime.now(UTC) - timedelta(hours=24)
            for prev in recent:
                created_at = prev.created_at
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                if (
                    prev.status not in ("won", "lost")
                    and prev.title.strip().lower() == title.strip().lower()
                    and created_at >= cutoff
                ):
                    return prev
        opp = Opportunity(
            customer_id=customer.id,
            service_id=service_id,
            title=title.strip(),
            details=details,
            estimated_value=estimated_value,
            currency=currency,
            source=source,
            status="new",
            assigned_to_id=assigned_to_id,
            next_follow_up=next_follow_up,
            thread_id=thread_id,
        )
        await self._opps.add(opp)
        await self._activities.add(
            Activity(
                customer_id=customer.id,
                opportunity_id=opp.id,
                kind="status",
                body=f"New deal: {opp.title}.",
                created_by_id=assigned_to_id,
            )
        )
        await self._uow.commit()
        return opp

    async def get_opportunity(self, opp_id: int) -> Opportunity:
        opp = await self._opps.get_by_id(opp_id)
        if opp is None:
            raise OpportunityNotFoundError(f"Opportunity {opp_id} not found.")
        return opp

    async def list_opportunities(
        self, *, status: str | None = None, customer_id: int | None = None, params: PageParams
    ) -> Page[Opportunity]:
        items, total = await self._opps.list_filtered(
            status=status,
            customer_id=customer_id,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    async def set_status(
        self,
        *,
        opp_id: int,
        new_status: str,
        won_value: Decimal | None = None,
        lost_reason: str = "",
        actor_id: int | None = None,
    ) -> Opportunity:
        if new_status not in VALID_STAGES:
            raise InvalidStageTransitionError(f"Unsupported stage '{new_status}'.")
        opp = await self.get_opportunity(opp_id)
        old_status = opp.status
        if new_status == old_status:
            return opp  # no-op: keeps the timeline free of fake stage changes
        # Reopening a closed deal clears the outcome it no longer has.
        if old_status == "lost":
            opp.lost_reason = ""
        if old_status == "won" and new_status != "won":
            opp.won_value = None
        if new_status == "won":
            # Django set_status: an unpriced win is booked at the estimate.
            if won_value is not None:
                opp.won_value = won_value
            elif opp.won_value is None:
                opp.won_value = opp.estimated_value
        if new_status == "lost" and lost_reason:
            opp.lost_reason = lost_reason.strip()[:120]
        opp.status = new_status
        await self._activities.add(
            Activity(
                customer_id=opp.customer_id,
                opportunity_id=opp.id,
                kind="status",
                body=(
                    f"Deal reopened: '{old_status}' to '{new_status}'."
                    if old_status in ("won", "lost")
                    else f"Stage changed from '{old_status}' to '{new_status}'."
                ),
                created_by_id=actor_id,
            )
        )
        await self._uow.commit()
        return opp
