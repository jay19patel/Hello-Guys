"""Async SQLAlchemy repositories for Customers, Facts, Opportunities, Meetings & Billing."""

from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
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


class ServiceRepository(SQLAlchemyRepository[Service, int]):
    """CRM Service catalog repository."""

    model = Service

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Service)

    async def get_by_name(self, name: str) -> Service | None:
        stmt = select(Service).where(func.lower(Service.name) == name.strip().lower())
        return (await self._session.execute(stmt)).scalar_one_or_none()


class CustomerRepository(SQLAlchemyRepository[Customer, int]):
    """Customer persistence & deduplication lookup."""

    model = Customer

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Customer)

    async def find_by_email_or_instagram(
        self, *, email: str = "", instagram: str = ""
    ) -> Customer | None:
        clauses = []
        if email:
            clauses.append(func.lower(Customer.email) == email.strip().lower())
        if instagram:
            clauses.append(
                func.lower(Customer.instagram_username) == instagram.strip().lstrip("@").lower()
            )
        if not clauses:
            return None
        stmt = select(Customer).where(or_(*clauses)).order_by(Customer.id.asc()).limit(1)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_by_phone_suffix(self, phone_suffix: str) -> Sequence[Customer]:
        if len(phone_suffix) < 7:
            return []
        stmt = (
            select(Customer)
            .where(Customer.phone.endswith(phone_suffix))
            .order_by(Customer.id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def search(
        self, query: str, *, offset: int = 0, limit: int = 20
    ) -> tuple[Sequence[Customer], int]:
        stmt = select(Customer)
        count_stmt = select(func.count(Customer.id))
        if query:
            pattern = f"%{query.strip()}%"
            cond = or_(
                Customer.name.ilike(pattern),
                Customer.company.ilike(pattern),
                Customer.email.ilike(pattern),
                Customer.phone.ilike(pattern),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        stmt = stmt.order_by(Customer.created_at.desc()).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total


class CustomerFactRepository(SQLAlchemyRepository[CustomerFact, int]):
    """Customer fact & talking-point storage."""

    model = CustomerFact

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, CustomerFact)

    async def get_by_key(self, customer_id: int, key: str) -> CustomerFact | None:
        if not key:
            return None
        stmt = select(CustomerFact).where(
            CustomerFact.customer_id == customer_id, CustomerFact.key == key
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_active_for_customer(self, customer_id: int) -> Sequence[CustomerFact]:
        stmt = (
            select(CustomerFact)
            .where(CustomerFact.customer_id == customer_id, CustomerFact.resolved_at.is_(None))
            .order_by(CustomerFact.importance.desc(), CustomerFact.created_at.desc())
        )
        return (await self._session.execute(stmt)).scalars().all()


class OpportunityRepository(SQLAlchemyRepository[Opportunity, int]):
    """Sales pipeline repository."""

    model = Opportunity

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Opportunity)

    async def list_filtered(
        self,
        *,
        status: str | None = None,
        customer_id: int | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[Sequence[Opportunity], int]:
        stmt = select(Opportunity)
        count_stmt = select(func.count(Opportunity.id))
        if status:
            stmt = stmt.where(Opportunity.status == status)
            count_stmt = count_stmt.where(Opportunity.status == status)
        if customer_id is not None:
            stmt = stmt.where(Opportunity.customer_id == customer_id)
            count_stmt = count_stmt.where(Opportunity.customer_id == customer_id)
        stmt = stmt.order_by(Opportunity.created_at.desc()).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def list_stalled(
        self, *, before: datetime, limit: int = 10
    ) -> list[tuple[Opportunity, Customer]]:
        """Open deals whose last change is older than `before` (oldest first)."""
        stmt = (
            select(Opportunity, Customer)
            .join(Customer, Opportunity.customer_id == Customer.id)
            .where(Opportunity.status.not_in(("won", "lost")), Opportunity.updated_at < before)
            .order_by(Opportunity.updated_at.asc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(r[0], r[1]) for r in rows]


class ActivityRepository(SQLAlchemyRepository[Activity, int]):
    """Activity log repository."""

    model = Activity

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Activity)


class MeetingRepository(SQLAlchemyRepository[Meeting, int]):
    """Meetings and transcripts repository."""

    model = Meeting

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Meeting)

    async def list_upcoming_or_all(
        self,
        *,
        customer_id: int | None = None,
        status: str | None = None,
        upcoming_after: datetime | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[Sequence[Meeting], int]:
        stmt = select(Meeting)
        count_stmt = select(func.count(Meeting.id))
        if upcoming_after is not None:
            cond = (Meeting.status == "scheduled") & (Meeting.end_at >= upcoming_after)
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        if customer_id is not None:
            stmt = stmt.where(Meeting.customer_id == customer_id)
            count_stmt = count_stmt.where(Meeting.customer_id == customer_id)
        if status:
            stmt = stmt.where(Meeting.status == status)
            count_stmt = count_stmt.where(Meeting.status == status)
        order = Meeting.start_at.asc() if upcoming_after is not None else Meeting.start_at.desc()
        stmt = stmt.order_by(order).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total


class MeetingTranscriptRepository(SQLAlchemyRepository[MeetingTranscript, int]):
    """Transcript storage repository."""

    model = MeetingTranscript

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, MeetingTranscript)


class ProposalRepository(SQLAlchemyRepository[Proposal, int]):
    """Proposal persistence."""

    model = Proposal

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Proposal)


class PaymentMilestoneRepository(SQLAlchemyRepository[PaymentMilestone, int]):
    """PaymentMilestone persistence."""

    model = PaymentMilestone

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PaymentMilestone)

    async def list_with_context(
        self,
        *,
        open_only: bool = False,
        due_before: date | None = None,
        milestone_id: int | None = None,
        limit: int = 100,
    ) -> list[tuple[PaymentMilestone, Opportunity, Customer]]:
        """Milestones with their deal and customer, unpaid and soonest-due first."""
        stmt = (
            select(PaymentMilestone, Opportunity, Customer)
            .join(Opportunity, PaymentMilestone.opportunity_id == Opportunity.id)
            .join(Customer, Opportunity.customer_id == Customer.id)
        )
        if milestone_id is not None:
            stmt = stmt.where(PaymentMilestone.id == milestone_id)
        if open_only:
            stmt = stmt.where(PaymentMilestone.status.in_(("pending", "invoiced")))
        if due_before is not None:
            stmt = stmt.where(PaymentMilestone.due_date < due_before)
        stmt = stmt.order_by(
            (PaymentMilestone.status == "paid").asc(),
            PaymentMilestone.due_date.is_(None).asc(),
            PaymentMilestone.due_date.asc(),
            PaymentMilestone.id.desc(),
        ).limit(limit)
        rows = (await self._session.execute(stmt)).all()
        return [(r[0], r[1], r[2]) for r in rows]
