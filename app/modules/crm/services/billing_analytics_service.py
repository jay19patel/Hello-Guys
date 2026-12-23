"""CRM billing (Proposals & PaymentMilestones) and pipeline analytics service."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.models.crm_models import (
    Customer,
    Meeting,
    Opportunity,
    PaymentMilestone,
    Proposal,
)
from app.modules.crm.repositories.crm_repository import (
    OpportunityRepository,
    PaymentMilestoneRepository,
    ProposalRepository,
)


class BillingService:
    """Manages proposals and billing payment milestones."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        opportunities: OpportunityRepository,
        proposals: ProposalRepository,
        milestones: PaymentMilestoneRepository,
    ) -> None:
        self._uow = uow
        self._opps = opportunities
        self._proposals = proposals
        self._milestones = milestones

    async def create_proposal(
        self,
        *,
        opp_id: int,
        amount: Decimal,
        currency: str | None = None,
        valid_until: date | None = None,
        document_url: str = "",
        notes: str = "",
    ) -> Proposal:
        opp = await self._opps.get_by_id(opp_id)
        if opp is None:
            raise NotFoundError(f"Opportunity {opp_id} not found.", code="crm.opp_not_found")
        proposal = Proposal(
            opportunity_id=opp_id,
            amount=amount,
            currency=currency or opp.currency,
            valid_until=valid_until,
            document_url=document_url,
            notes=notes,
        )
        await self._proposals.add(proposal)
        if not opp.estimated_value:  # Django add_proposal: first quote prices an unpriced deal
            opp.estimated_value = amount
            opp.currency = proposal.currency
        await self._uow.commit()
        return proposal

    async def create_milestone(
        self,
        *,
        opp_id: int,
        amount: Decimal,
        currency: str | None = None,
        due_date: date | None = None,
        invoice_number: str = "",
    ) -> PaymentMilestone:
        opp = await self._opps.get_by_id(opp_id)
        if opp is None:
            raise NotFoundError(f"Opportunity {opp_id} not found.", code="crm.opp_not_found")
        ms = PaymentMilestone(
            opportunity_id=opp_id,
            amount=amount,
            currency=currency or opp.currency,
            due_date=due_date,
            invoice_number=invoice_number,
        )
        await self._milestones.add(ms)
        await self._uow.commit()
        return ms

    async def mark_milestone_paid(self, milestone_id: int) -> PaymentMilestone:
        ms = await self._milestones.get_by_id(milestone_id)
        if ms is None:
            raise NotFoundError(
                f"Milestone {milestone_id} not found.", code="crm.milestone_not_found"
            )
        if ms.status == "paid":
            return ms  # idempotent: a double-click must not move paid_at
        ms.status = "paid"
        ms.paid_at = datetime.now(UTC)
        await self._uow.commit()
        return ms

    async def mark_invoiced(self, milestone_id: int) -> None:
        ms = await self._milestones.get_by_id(milestone_id)
        if ms is not None and ms.status == "pending":
            ms.status = "invoiced"
            await self._uow.commit()

    async def list_payments(
        self, *, open_only: bool = False, overdue_on: date | None = None, limit: int = 100
    ) -> list[tuple[PaymentMilestone, Opportunity, Customer]]:
        return await self._milestones.list_with_context(
            open_only=open_only or overdue_on is not None, due_before=overdue_on, limit=limit
        )

    async def get_payment(
        self, milestone_id: int
    ) -> tuple[PaymentMilestone, Opportunity, Customer]:
        rows = await self._milestones.list_with_context(milestone_id=milestone_id, limit=1)
        if not rows:
            raise NotFoundError(
                f"Milestone {milestone_id} not found.", code="crm.milestone_not_found"
            )
        return rows[0]

    async def list_stalled_deals(
        self, *, idle_days: int = 7, limit: int = 10
    ) -> list[tuple[Opportunity, Customer]]:
        before = datetime.now(UTC) - timedelta(days=idle_days)
        return await self._opps.list_stalled(before=before, limit=limit)


class CrmAnalyticsService:
    """Computes pipeline stage counts, totals, and active meeting counts."""

    def __init__(
        self, session: AsyncSession, *, base_currency: str = "INR", timezone: str = "Asia/Kolkata"
    ) -> None:
        self._session = session
        self._currency = base_currency.upper()
        self._tz = ZoneInfo(timezone)

    async def get_summary(self) -> dict[str, object]:
        total_customers = int(
            (await self._session.execute(select(func.count(Customer.id)))).scalar_one()
        )
        # Django Opportunity.effective_value: a won deal counts at won_value when set.
        effective = case(
            (
                (Opportunity.status == "won") & Opportunity.won_value.is_not(None),
                Opportunity.won_value,
            ),
            else_=Opportunity.estimated_value,
        )
        stage_rows = (
            await self._session.execute(
                select(
                    Opportunity.status,
                    func.count(Opportunity.id),
                    func.coalesce(func.sum(effective), 0),
                )
                .where(func.upper(Opportunity.currency) == self._currency)
                .group_by(Opportunity.status)
            )
        ).all()
        other_currency_deals = int(
            (
                await self._session.execute(
                    select(func.count(Opportunity.id)).where(
                        func.upper(Opportunity.currency) != self._currency
                    )
                )
            ).scalar_one()
        )
        today = datetime.now(self._tz).date()
        open_ms = PaymentMilestone.status.in_(("pending", "invoiced"))
        pay = (
            await self._session.execute(
                select(
                    func.coalesce(
                        func.sum(PaymentMilestone.amount).filter(PaymentMilestone.status == "paid"),
                        0,
                    ),
                    func.coalesce(func.sum(PaymentMilestone.amount).filter(open_ms), 0),
                    func.coalesce(
                        func.sum(PaymentMilestone.amount).filter(
                            open_ms, PaymentMilestone.due_date < today
                        ),
                        0,
                    ),
                ).where(func.upper(PaymentMilestone.currency) == self._currency)
            )
        ).one()
        scheduled_meetings = int(
            (
                await self._session.execute(
                    select(func.count(Meeting.id)).where(Meeting.status == "scheduled")
                )
            ).scalar_one()
        )

        # SQLite SUM over NUMERIC returns float; quantize back to 2dp money strings.
        def _money(v: object) -> str:
            return str(Decimal(str(v)).quantize(Decimal("0.01")))

        stages = {
            row[0]: {"count": int(row[1]), "estimated_value": _money(row[2])} for row in stage_rows
        }
        return {
            "total_customers": total_customers,
            "currency": self._currency,
            "other_currency_deals": other_currency_deals,
            "scheduled_meetings": scheduled_meetings,
            "pipeline_by_stage": stages,
            "payments": {
                "collected": _money(pay[0]),
                "pending": _money(pay[1]),
                "overdue": _money(pay[2]),
            },
        }
