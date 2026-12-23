"""Customer 360 / Deal 360: everything linked to one customer or one deal, in one read.

Chats have no foreign key to customers, so WhatsApp/Instagram contacts are matched by the
same rules the CRM uses to dedupe customers: email, Instagram username, or phone (last 10 digits).
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.crm.exceptions import CustomerNotFoundError, OpportunityNotFoundError
from app.modules.crm.models.crm_models import (
    Activity,
    Customer,
    Expense,
    Meeting,
    Opportunity,
    PaymentMilestone,
    Service,
)
from app.modules.crm.services.customer_service import _phone_suffix
from app.modules.hello_guy_ai.models.ai_models import Message, Thread
from app.modules.pms.models.pms_models import Project
from app.modules.workspace_ops.models.followup import FollowUp

_CHAT_MESSAGES = 6  # newest messages shown per linked chat
_CONTACT_LIMIT = 10


@dataclass
class LinkedChat:
    contact: ChannelContact
    platform: str
    account_name: str
    matched_by: str
    messages: list[ChannelMessage]


@dataclass
class WebsiteChat:
    thread: Thread
    deal_title: str
    messages: list[Message]


@dataclass
class CustomerProfile:
    customer: Customer
    deals: list[Opportunity]
    services: dict[int, str]
    payments: list[PaymentMilestone]
    projects: list[Project]
    meetings: list[Meeting]
    followups: list[FollowUp]
    activities: list[Activity]
    chats: list[LinkedChat]
    website_chats: list[WebsiteChat]
    expenses: list[Expense] = field(default_factory=list)
    totals: dict[str, Decimal] = field(default_factory=dict)

    def deal_title(self, opp_id: int | None) -> str:
        return next((d.title for d in self.deals if d.id == opp_id), "")


def contact_match_reason(customer: Customer, contact: ChannelContact) -> str:
    """Why a chat contact belongs to a customer ('' = it does not)."""
    if customer.email and contact.email.strip().lower() == customer.email:
        return "email"
    ig = customer.instagram_username.strip().lstrip("@").lower()
    if ig and contact.username.strip().lstrip("@").lower() == ig:
        return "Instagram username"
    suffix = _phone_suffix(customer.phone)
    if len(suffix) >= 7 and _phone_suffix(contact.phone or contact.external_user_id) == suffix:
        return "phone"
    return ""


class CustomerProfileService:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def _all(self, stmt: Any) -> list[Any]:
        return list((await self._s.execute(stmt)).scalars().all())

    async def names_for(self, customer_ids: set[int]) -> dict[int, str]:
        if not customer_ids:
            return {}
        rows = await self._s.execute(
            select(Customer.id, Customer.name).where(Customer.id.in_(customer_ids))
        )
        return {cid: name for cid, name in rows.all()}

    async def customer_for_contact(self, contact_id: int) -> Customer | None:
        """The CRM customer a WhatsApp/Instagram chat belongs to, if any."""
        contact = await self._s.get(ChannelContact, contact_id)
        if contact is None:
            return None
        conds = []
        if contact.email:
            conds.append(Customer.email == contact.email.strip().lower())
        if contact.username:
            conds.append(Customer.instagram_username.ilike(contact.username.strip().lstrip("@")))
        suffix = _phone_suffix(contact.phone or contact.external_user_id)
        if len(suffix) >= 7:
            conds.append(Customer.phone.like(f"%{suffix}"))
        if not conds:
            return None
        matches: list[Customer] = await self._all(select(Customer).where(or_(*conds)).limit(10))
        return next((c for c in matches if contact_match_reason(c, contact)), None)

    async def list_services(self) -> list[Service]:
        return await self._all(
            select(Service).where(Service.is_active.is_(True)).order_by(Service.name)
        )

    async def add_note(
        self, *, customer_id: int, body: str, opportunity_id: int | None, actor_id: int | None
    ) -> None:
        text = body.strip()
        if not text:
            return
        self._s.add(
            Activity(
                customer_id=customer_id,
                opportunity_id=opportunity_id,
                kind="note",
                body=text[:4000],
                created_by_id=actor_id,
            )
        )
        await self._s.commit()

    async def customer_profile(self, customer_id: int) -> CustomerProfile:
        customer = await self._s.get(Customer, customer_id)
        if customer is None:
            raise CustomerNotFoundError(f"Customer {customer_id} not found.")
        deals = await self._all(
            select(Opportunity)
            .where(Opportunity.customer_id == customer_id)
            .order_by(Opportunity.updated_at.desc())
        )
        return await self._build(customer, deals, deal_scope=None)

    async def deal_profile(self, opp_id: int) -> tuple[Opportunity, CustomerProfile]:
        opp = await self._s.get(Opportunity, opp_id)
        if opp is None:
            raise OpportunityNotFoundError(f"Deal {opp_id} not found.")
        customer = await self._s.get(Customer, opp.customer_id)
        if customer is None:
            raise CustomerNotFoundError(f"Customer {opp.customer_id} not found.")
        return opp, await self._build(customer, [opp], deal_scope=opp.id)

    async def _build(
        self, customer: Customer, deals: list[Opportunity], *, deal_scope: int | None
    ) -> CustomerProfile:
        deal_ids = [d.id for d in deals]
        service_ids = {d.service_id for d in deals if d.service_id}
        services = (
            {
                s.id: s.name
                for s in await self._all(select(Service).where(Service.id.in_(service_ids)))
            }
            if service_ids
            else {}
        )
        payments = (
            await self._all(
                select(PaymentMilestone)
                .where(PaymentMilestone.opportunity_id.in_(deal_ids))
                .order_by(PaymentMilestone.due_date.is_(None), PaymentMilestone.due_date)
            )
            if deal_ids
            else []
        )

        def scoped(col_customer: Any, col_deal: Any) -> Any:
            if deal_scope is not None:
                return col_deal == deal_scope
            return col_customer == customer.id

        projects = await self._all(
            select(Project)
            .where(scoped(Project.customer_id, Project.opportunity_id))
            .order_by(Project.id.desc())
        )
        meetings = await self._all(
            select(Meeting)
            .where(scoped(Meeting.customer_id, Meeting.opportunity_id))
            .order_by(Meeting.start_at.desc())
            .limit(20)
        )
        expenses = await self._all(
            select(Expense)
            .where(scoped(Expense.customer_id, Expense.opportunity_id))
            .order_by(Expense.spent_on.desc(), Expense.id.desc())
            .limit(50)
        )
        cost = (
            await self._s.execute(
                select(func.coalesce(func.sum(Expense.amount), 0)).where(
                    scoped(Expense.customer_id, Expense.opportunity_id)
                )
            )
        ).scalar_one()
        activities = await self._all(
            select(Activity)
            .where(scoped(Activity.customer_id, Activity.opportunity_id))
            .order_by(Activity.created_at.desc(), Activity.id.desc())
            .limit(30)
        )

        fu_filters: list[Any] = [
            (FollowUp.entity_type == "opportunity") & FollowUp.entity_id.in_(map(str, deal_ids)),
            FollowUp.related_url.in_([f"/sales/deals/{i}" for i in deal_ids]),
            FollowUp.related_url.in_([f"/sales/invoices/{p.id}" for p in payments]),
        ]
        if deal_scope is None:
            fu_filters += [
                (FollowUp.entity_type == "customer") & (FollowUp.entity_id == str(customer.id)),
                FollowUp.related_url == f"/sales/customers/{customer.id}",
            ]
        followups = await self._all(
            select(FollowUp)
            .where(or_(*fu_filters))
            .order_by(FollowUp.status != "pending", FollowUp.due_at.is_(None), FollowUp.due_at)
            .limit(30)
        )

        chats = [] if deal_scope is not None else await self._linked_chats(customer)
        website_chats = await self._website_chats(deals)

        open_value = sum(
            (d.estimated_value or Decimal(0) for d in deals if d.status not in ("won", "lost")),
            Decimal(0),
        )
        won_value = sum(
            ((d.won_value or d.estimated_value or Decimal(0)) for d in deals if d.status == "won"),
            Decimal(0),
        )
        paid = sum((p.amount for p in payments if p.status == "paid"), Decimal(0))
        due = sum((p.amount for p in payments if p.status != "paid"), Decimal(0))
        return CustomerProfile(
            customer=customer,
            deals=deals,
            services=services,
            payments=payments,
            projects=projects,
            meetings=meetings,
            followups=followups,
            activities=activities,
            chats=chats,
            website_chats=website_chats,
            expenses=expenses,
            totals={
                "open": open_value,
                "won": won_value,
                "paid": paid,
                "due": due,
                "cost": Decimal(cost),
            },
        )

    async def _linked_chats(self, customer: Customer) -> list[LinkedChat]:
        conds = []
        if customer.email:
            conds.append(ChannelContact.email == customer.email)
        ig = customer.instagram_username.strip().lstrip("@")
        if ig:
            conds.append(ChannelContact.username.ilike(ig))
        suffix = _phone_suffix(customer.phone)
        if len(suffix) >= 7:
            # shortcut: leading-wildcard LIKE scans contacts; add a phone_suffix column if slow.
            conds += [
                ChannelContact.phone.like(f"%{suffix}"),
                ChannelContact.external_user_id.like(f"%{suffix}"),
            ]
        if not conds:
            return []
        rows = (
            await self._s.execute(
                select(ChannelContact, ChannelAccount)
                .join(ChannelAccount, ChannelAccount.id == ChannelContact.account_id)
                .where(or_(*conds))
                .limit(_CONTACT_LIMIT)
            )
        ).all()
        out: list[LinkedChat] = []
        for contact, account in rows:
            reason = contact_match_reason(customer, contact)
            if not reason:  # the SQL match is broader (e.g. LIKE); confirm in Python
                continue
            msgs = await self._all(
                select(ChannelMessage)
                .where(ChannelMessage.contact_id == contact.id)
                .order_by(ChannelMessage.created_at.desc())
                .limit(_CHAT_MESSAGES)
            )
            out.append(
                LinkedChat(
                    contact=contact,
                    platform=account.platform_label,
                    account_name=account.name,
                    matched_by=reason,
                    messages=list(reversed(msgs)),
                )
            )
        return out

    async def _website_chats(self, deals: list[Opportunity]) -> list[WebsiteChat]:
        by_thread = {d.thread_id: d.title for d in deals if d.thread_id}
        if not by_thread:
            return []
        threads = await self._all(select(Thread).where(Thread.id.in_(list(by_thread))))
        out = []
        for t in threads:
            msgs = await self._all(
                select(Message)
                .where(Message.thread_id == t.id, Message.role.in_(("user", "assistant")))
                .order_by(Message.created_at.desc())
                .limit(_CHAT_MESSAGES)
            )
            out.append(
                WebsiteChat(thread=t, deal_title=by_thread[t.id], messages=list(reversed(msgs)))
            )
        return out
