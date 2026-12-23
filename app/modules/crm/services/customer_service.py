"""CustomerService with identity deduplication, fact memory, and talking-point detectors."""

from datetime import UTC, datetime

from app.core.base_service import BaseService
from app.core.events import DomainEvent, EventBus
from app.core.exceptions import NotFoundError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.exceptions import CustomerNotFoundError
from app.modules.crm.models.crm_models import Activity, Customer, CustomerFact
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    CustomerFactRepository,
    CustomerRepository,
)
from app.shared.schemas import Page, PageParams
from app.shared.text_utils import normalize_phone


class CustomerCreatedEvent(DomainEvent):
    """Published when a brand-new CRM customer is created."""

    def __init__(self, *, customer_id: int, name: str, email: str) -> None:
        super().__init__()
        object.__setattr__(self, "customer_id", customer_id)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "email", email)


def _phone_suffix(phone: str) -> str:
    digits = "".join(ch for ch in normalize_phone(phone) if ch.isdigit())
    return digits[-10:] if len(digits) >= 7 else digits


class CustomerService(BaseService):
    """Manages CRM customers, deduplication, timeline activities, and structured facts."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        customers: CustomerRepository,
        facts: CustomerFactRepository,
        activities: ActivityRepository,
        event_bus: EventBus,
    ) -> None:
        self._uow = uow
        self._customers = customers
        self._facts = facts
        self._activities = activities
        self._bus = event_bus

    async def get_or_create_customer(
        self,
        *,
        name: str,
        email: str = "",
        phone: str = "",
        company: str = "",
        job_title: str = "",
        industry: str = "",
        country: str = "",
        lifecycle_stage: str = "lead",
        tags: str = "",
        instagram_username: str = "",
        website: str = "",
        notes: str = "",
        source: str = "manual",
        owner_id: int | None = None,
        commit: bool = True,
        allow_backfill: bool = True,
    ) -> tuple[Customer, bool]:
        """One person = one customer: match by email / Instagram first, then by phone.

        A phone match is skipped when both sides have an email (a different person on a shared
        number). `allow_backfill=False` (public forms) never writes onto an existing customer.
        """
        email = email.strip().lower()
        instagram_username = instagram_username.strip().lstrip("@")
        existing = await self._customers.find_by_email_or_instagram(
            email=email, instagram=instagram_username
        )
        if existing is None:
            for candidate in await self._customers.find_by_phone_suffix(_phone_suffix(phone)):
                if not (email and candidate.email):
                    existing = candidate
                    break
        if existing is not None:
            details = {
                "email": email,
                "phone": normalize_phone(phone),
                "instagram_username": instagram_username,
                "company": company.strip(),
                "job_title": job_title.strip(),
                "industry": industry.strip(),
                "country": country.strip(),
                "tags": tags.strip(),
                "website": website.strip(),
            }
            missing = [f for f, v in details.items() if v and not getattr(existing, f)]
            if allow_backfill and missing:
                for f in missing:
                    setattr(existing, f, details[f])
                if commit:
                    await self._uow.commit()
            return existing, False

        customer = Customer(
            name=name.strip(),
            job_title=job_title.strip(),
            company=company.strip(),
            industry=industry.strip(),
            country=country.strip(),
            lifecycle_stage=(lifecycle_stage or "lead").strip(),
            tags=tags.strip(),
            email=email,
            phone=normalize_phone(phone),
            instagram_username=instagram_username,
            website=website.strip(),
            notes=notes,
            source=source,
            owner_id=owner_id,
        )
        await self._customers.add(customer)
        await self._activities.add(
            Activity(
                customer_id=customer.id,
                kind="system",
                body=(
                    "Customer added." if source == "manual" else f"Customer added from {source}."
                ),
                created_by_id=owner_id,
            )
        )
        if commit:
            await self._uow.commit()
        return customer, True

    async def get_customer(self, customer_id: int) -> Customer:
        customer = await self._customers.get_by_id(customer_id)
        if customer is None:
            raise CustomerNotFoundError(f"Customer {customer_id} not found.")
        return customer

    async def update_customer(self, customer_id: int, *, changes: dict[str, object]) -> Customer:
        customer = await self.get_customer(customer_id)
        for field_name, val in changes.items():
            if val is None or not hasattr(customer, field_name):
                continue
            if field_name == "phone":
                setattr(customer, field_name, normalize_phone(str(val)))
            elif field_name == "email":
                setattr(customer, field_name, str(val).strip().lower())
            elif isinstance(val, str):
                setattr(customer, field_name, val.strip())
        await self._uow.commit()
        return customer

    async def list_customers(self, *, query: str = "", params: PageParams) -> Page[Customer]:
        items, total = await self._customers.search(
            query, offset=params.offset, limit=params.page_size
        )
        return self.paginate(list(items), total, params)

    async def remember_fact(
        self,
        *,
        customer_id: int,
        kind: str,
        text: str,
        importance: int = 2,
        key: str = "",
        added_by_ai: bool = False,
        commit: bool = True,
    ) -> CustomerFact:
        await self.get_customer(customer_id)
        if key:
            existing = await self._facts.get_by_key(customer_id, key)
            if existing is not None:
                existing.text = text.strip()
                existing.kind = kind
                existing.importance = max(1, min(3, importance))
                existing.resolved_at = None
                if commit:
                    await self._uow.commit()
                return existing

        fact = CustomerFact(
            customer_id=customer_id,
            kind=kind,
            text=text.strip(),
            importance=max(1, min(3, importance)),
            key=key.strip(),
            added_by_ai=added_by_ai,
        )
        await self._facts.add(fact)
        if commit:
            await self._uow.commit()
        return fact

    async def get_talking_points(self, customer_id: int) -> list[CustomerFact]:
        await self.get_customer(customer_id)
        return list(await self._facts.list_active_for_customer(customer_id))

    async def resolve_fact(self, fact_id: int) -> CustomerFact:
        fact = await self._facts.get_by_id(fact_id)
        if fact is None:
            raise NotFoundError(f"CustomerFact {fact_id} not found.", code="crm.fact_not_found")
        fact.resolved_at = datetime.now(UTC)
        await self._uow.commit()
        return fact
