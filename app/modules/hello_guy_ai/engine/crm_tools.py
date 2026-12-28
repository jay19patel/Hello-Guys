"""Sales & CRM tools: customers, deals, notes, pipeline, payments, estimates and follow-ups.

Customers and deals can be named instead of numbered. Changes act as the signed-in person
(view-only roles cannot write), while lead capture also works for website visitors.
"""

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.crm.models.crm_models import (
    Activity,
    Customer,
    CustomerFact,
    Opportunity,
    Proposal,
    Service,
)
from app.modules.crm.services.billing_analytics_service import BillingService, CrmAnalyticsService
from app.modules.crm.services.customer_profile_service import CustomerProfileService
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.opportunity_service import VALID_STAGES, OpportunityService
from app.modules.hello_guy_ai.engine.lookups import (
    acting_user,
    choice,
    find_customer,
    find_deal,
    find_user,
    parse_date,
    pick,
    ref_text,
)
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry, ToolResult
from app.modules.workspace_ops.services.followup_service import KINDS, FollowUpService, local_tz
from app.shared.schemas import PageParams

LIFECYCLE_STAGES = ("lead", "prospect", "customer", "vip", "churned")
_STAGE_ALIASES = {
    "closed_won": "won",
    "closed_lost": "lost",
    "proposal_sent": "proposal",
    "quoted": "proposal",
    "open": "new",
    "lead": "new",
}
_CUSTOMER_FIELDS = {
    "name": 160,
    "email": 254,
    "phone": 40,
    "company": 160,
    "job_title": 120,
    "industry": 100,
    "country": 80,
    "tags": 255,
    "instagram_username": 80,
    "website": 300,
    "notes": 10000,
}


def _money(value: Any, label: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"Invalid {label} '{value}'.") from None


def _given(args: dict[str, Any], key: str) -> bool:
    return args.get(key) is not None


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def _stage(value: Any) -> str:
    raw = str(value).strip().lower().replace(" ", "_")
    return choice(_STAGE_ALIASES.get(raw, raw), VALID_STAGES, "deal stage")


def _deal_row(o: Opportunity, customer_name: str | None = None) -> dict[str, Any]:
    return {
        "id": o.id,
        "reference": o.reference,
        "title": o.title,
        "status": o.status,
        "customer_id": o.customer_id,
        "customer": customer_name,
        "estimated_value": str(o.estimated_value),
        "won_value": str(o.won_value) if o.won_value is not None else None,
        "currency": o.currency,
        "next_follow_up": _iso(o.next_follow_up),
        "expected_close_date": _iso(o.expected_close_date),
        "url": f"/sales/deals/{o.id}",
    }


def register_crm_tools(
    registry: ToolRegistry,
    *,
    session: AsyncSession,
    customers: CustomerService,
    opportunities: OpportunityService,
    billing: BillingService,
    followups: FollowUpService,
) -> None:
    from app.modules.hello_guy_ai.engine.domain_tools import FunctionalAgentTool

    settings = get_settings()
    profiles = CustomerProfileService(session)
    analytics = CrmAnalyticsService(
        session, base_currency=settings.base_currency, timezone=settings.timezone
    )

    def _today() -> date:
        return datetime.now(local_tz()).date()

    async def _same_name(name: str) -> Customer | None:
        """Name only: reuse the one customer with exactly this name (as the CRM form does)."""
        rows = (
            (
                await session.execute(
                    select(Customer)
                    .where(func.lower(Customer.name) == name.strip().lower())
                    .limit(2)
                )
            )
            .scalars()
            .all()
        )
        return rows[0] if len(rows) == 1 else None

    async def _service_id(ref: Any) -> int | None:
        if ref is None or str(ref).strip() == "":
            return None
        raw = str(ref).strip()
        rows = (await session.execute(select(Service).where(Service.is_active.is_(True)))).scalars()
        services = list(rows)
        found = [s for s in services if (raw.isdigit() and s.id == int(raw))] or [
            s for s in services if raw.lower() in s.name.lower()
        ]
        return pick(found, raw, "service", lambda s: s.name).id

    # ---- Customers -----------------------------------------------------------

    async def _create_customer(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("Customer name is required.")
        stage = choice(args.get("lifecycle_stage") or "lead", LIFECYCLE_STAGES, "lifecycle stage")
        contact = [str(args.get(k) or "").strip() for k in ("email", "phone", "instagram_username")]
        twin = None if any(contact) else await _same_name(name)
        if twin is not None:
            customer, created = twin, False
        else:
            customer, created = await customers.get_or_create_customer(
                name=name,
                email=contact[0],
                phone=contact[1],
                instagram_username=contact[2],
                company=str(args.get("company") or ""),
                job_title=str(args.get("job_title") or ""),
                industry=str(args.get("industry") or ""),
                country=str(args.get("country") or ""),
                lifecycle_stage=stage,
                tags=str(args.get("tags") or ""),
                website=str(args.get("website") or ""),
                notes=str(args.get("notes") or ""),
                source=f"ai:{ctx.agent_id}",
                owner_id=ctx.user_id or None,
            )
        return ToolResult(
            ok=True,
            data={
                "created": created,
                "note": "" if created else "Matched an existing customer; no duplicate was made.",
                "id": customer.id,
                "name": customer.name,
                "email": customer.email,
                "phone": customer.phone,
                "company": customer.company,
                "url": f"/sales/customers/{customer.id}",
            },
        )

    async def _list_customers(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        stmt = select(Customer)
        query = str(args.get("query") or "").strip()
        if query:
            pattern = f"%{query}%"
            stmt = stmt.where(
                or_(
                    Customer.name.ilike(pattern),
                    Customer.company.ilike(pattern),
                    Customer.email.ilike(pattern),
                    Customer.phone.ilike(pattern),
                )
            )
        if _given(args, "lifecycle_stage"):
            stmt = stmt.where(
                Customer.lifecycle_stage
                == choice(args["lifecycle_stage"], LIFECYCLE_STAGES, "lifecycle stage")
            )
        if _given(args, "tag"):
            stmt = stmt.where(Customer.tags.ilike(f"%{str(args['tag']).strip()}%"))
        total = int(
            (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        )
        limit = max(1, min(int(args.get("limit") or 20), 50))
        rows = (
            await session.execute(stmt.order_by(Customer.updated_at.desc()).limit(limit))
        ).scalars()
        return ToolResult(
            ok=True,
            data={
                "total": total,
                "customers": [
                    {
                        "id": c.id,
                        "name": c.name,
                        "company": c.company,
                        "email": c.email,
                        "phone": c.phone,
                        "lifecycle_stage": c.lifecycle_stage,
                        "tags": c.tags,
                    }
                    for c in rows
                ],
            },
        )

    async def _get_customer(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        c = await find_customer(session, args.get("customer") or args.get("customer_id"))
        prof = await profiles.customer_profile(c.id)
        facts = await customers.get_talking_points(c.id)
        return ToolResult(
            ok=True,
            data={
                "id": c.id,
                "name": c.name,
                "company": c.company,
                "job_title": c.job_title,
                "email": c.email,
                "phone": c.phone,
                "instagram": c.instagram_username,
                "website": c.website,
                "industry": c.industry,
                "country": c.country,
                "lifecycle_stage": c.lifecycle_stage,
                "tags": c.tags,
                "notes": c.notes[:1500],
                "source": c.source,
                "totals": {k: str(v) for k, v in prof.totals.items()},
                "deals": [_deal_row(d, c.name) for d in prof.deals],
                "projects": [
                    {"id": p.id, "name": p.name, "status": p.status} for p in prof.projects
                ],
                "payments": [
                    {
                        "id": p.id,
                        "amount": str(p.amount),
                        "currency": p.currency,
                        "status": p.status,
                        "due_date": _iso(p.due_date),
                    }
                    for p in prof.payments
                ],
                "meetings": [
                    {"id": m.id, "title": m.title, "start_at": _iso(m.start_at), "status": m.status}
                    for m in prof.meetings[:5]
                ],
                "follow_ups": [
                    {"id": f.id, "title": f.title, "status": f.status, "due_at": _iso(f.due_at)}
                    for f in prof.followups[:10]
                ],
                "recent_activity": [
                    {"kind": a.kind, "text": a.body[:300], "at": _iso(a.created_at)}
                    for a in prof.activities[:10]
                ],
                "chats": [
                    {
                        "contact_id": ch.contact.id,
                        "platform": ch.platform,
                        "account": ch.account_name,
                        "last_messages": [
                            {
                                "direction": m.direction,
                                "text": m.text[:200],
                                "at": _iso(m.created_at),
                            }
                            for m in ch.messages
                        ],
                    }
                    for ch in prof.chats
                ],
                "facts": [
                    {"id": f.id, "kind": f.kind, "text": f.text, "importance": f.importance}
                    for f in facts
                ],
                "url": f"/sales/customers/{c.id}",
            },
        )

    async def _update_customer(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx, write=True)
        c = await find_customer(session, args.get("customer") or args.get("customer_id"))
        changes: dict[str, object] = {
            k: str(args[k])[:limit] for k, limit in _CUSTOMER_FIELDS.items() if _given(args, k)
        }
        if "name" in changes and not str(changes["name"]).strip():
            raise ValueError("Name cannot be empty.")
        if "instagram_username" in changes:
            changes["instagram_username"] = str(changes["instagram_username"]).strip().lstrip("@")
        if _given(args, "lifecycle_stage"):
            changes["lifecycle_stage"] = choice(
                args["lifecycle_stage"], LIFECYCLE_STAGES, "lifecycle stage"
            )
        if not changes:
            raise ValueError("Nothing to change: pass at least one field.")
        await customers.update_customer(c.id, changes=changes)
        return ToolResult(
            ok=True,
            data={
                "id": c.id,
                "name": c.name,
                "changed": sorted(changes),
                "url": f"/sales/customers/{c.id}",
            },
        )

    async def _add_note(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("Note text is required.")
        deal = await find_deal(session, args["deal"]) if _given(args, "deal") else None
        if deal is not None:
            customer_id = deal.customer_id
        elif _given(args, "customer"):
            customer_id = (await find_customer(session, args["customer"])).id
        else:
            raise ValueError("Say which customer or deal the note is about.")
        await profiles.add_note(
            customer_id=customer_id,
            body=text,
            opportunity_id=deal.id if deal else None,
            actor_id=actor.user_id,
        )
        return ToolResult(
            ok=True, data={"customer_id": customer_id, "deal_id": deal.id if deal else None}
        )

    async def _remember_fact(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        c = await find_customer(session, args.get("customer") or args.get("customer_id"))
        fact = await customers.remember_fact(
            customer_id=c.id,
            kind=str(args.get("kind") or "note"),
            text=str(args["text"]),
            importance=int(args.get("importance") or 2),
            key=str(args.get("key") or ""),
            added_by_ai=True,
        )
        return ToolResult(ok=True, data={"fact_id": fact.id, "customer_id": c.id})

    async def _talking_points(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        c = await find_customer(session, args.get("customer") or args.get("customer_id"))
        facts = await customers.get_talking_points(c.id)
        return ToolResult(
            ok=True,
            data={
                "customer_id": c.id,
                "name": c.name,
                "facts": [
                    {"kind": f.kind, "text": f.text, "importance": f.importance} for f in facts
                ],
            },
        )

    async def _needing_attention(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        limit = min(int(args.get("limit") or 10), 25)
        rows = (
            await session.execute(
                select(Customer.id, Customer.name, func.count(CustomerFact.id))
                .join(CustomerFact, CustomerFact.customer_id == Customer.id)
                .where(CustomerFact.resolved_at.is_(None))
                .group_by(Customer.id)
                .order_by(func.count(CustomerFact.id).desc())
                .limit(limit)
            )
        ).all()
        return ToolResult(
            ok=True,
            data=[
                {"customer_id": cid, "name": name, "open_facts": int(n)} for cid, name, n in rows
            ],
        )

    # ---- Deals ---------------------------------------------------------------

    async def _create_opportunity(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        title = str(args.get("title") or "").strip()
        if not title:
            raise ValueError("Deal title is required.")
        email = str(args.get("email") or "").strip()
        phone = str(args.get("phone") or args.get("whatsapp") or "").strip()
        instagram_username = str(args.get("instagram_username") or "").strip().lstrip("@")
        picked: Customer | None = None
        if _given(args, "customer"):
            picked = await find_customer(session, args["customer"])
        elif str(args.get("customer_name") or "").strip() and not (
            email or phone or instagram_username
        ):
            picked = await _same_name(str(args["customer_name"]))
        name = picked.name if picked else str(args.get("customer_name") or "").strip()
        if not name:
            raise ValueError("Say which customer the deal is for.")
        if picked is not None:
            twin = (
                (
                    await session.execute(
                        select(Opportunity).where(
                            Opportunity.customer_id == picked.id,
                            func.lower(Opportunity.title) == title.lower(),
                            Opportunity.status.not_in(("won", "lost")),
                        )
                    )
                )
                .scalars()
                .first()
            )
            if twin is not None:
                return ToolResult(
                    ok=True,
                    data={
                        **_deal_row(twin, picked.name),
                        "already_existed": True,
                        "note": "This customer already has this open deal; nothing new was made.",
                    },
                )
        opp = await opportunities.create_lead_and_opportunity(
            customer_id=picked.id if picked else None,
            customer_name=name,
            title=title,
            email=email,
            phone=phone,
            instagram_username=instagram_username,
            company=str(args.get("company") or ""),
            details=str(args.get("details") or ""),
            estimated_value=_money(args.get("estimated_value") or 0, "deal value"),
            currency=str(args.get("currency") or settings.base_currency).upper()[:8],
            service_id=await _service_id(args.get("service")),
            next_follow_up=parse_date(args.get("next_follow_up")),
            assigned_to_id=ctx.user_id or None,
            source=f"ai:{ctx.agent_id}",
            thread_id=ctx.thread_id,
        )
        if _given(args, "expected_close_date"):
            opp.expected_close_date = parse_date(args["expected_close_date"])
            await session.commit()
        return ToolResult(ok=True, data=_deal_row(opp, name))

    async def _list_opportunities(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        stmt = select(Opportunity, Customer.name).join(
            Customer, Customer.id == Opportunity.customer_id
        )
        if _given(args, "status"):
            raw = str(args["status"]).strip().lower()
            if raw in ("open", "active", "pipeline"):
                stmt = stmt.where(Opportunity.status.not_in(("won", "lost")))
            else:
                stmt = stmt.where(Opportunity.status == _stage(raw))
        if _given(args, "customer") or _given(args, "customer_id"):
            c = await find_customer(session, args.get("customer") or args.get("customer_id"))
            stmt = stmt.where(Opportunity.customer_id == c.id)
        query = str(args.get("query") or "").strip()
        if query:
            stmt = stmt.where(
                or_(Opportunity.title.ilike(f"%{query}%"), Customer.name.ilike(f"%{query}%"))
            )
        total = int(
            (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        )
        limit = max(1, min(int(args.get("limit") or 20), 50))
        rows = (
            await session.execute(stmt.order_by(Opportunity.updated_at.desc()).limit(limit))
        ).all()
        return ToolResult(
            ok=True, data={"total": total, "deals": [_deal_row(o, name) for o, name in rows]}
        )

    async def _get_opportunity(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        opp = await find_deal(session, args.get("deal") or args.get("reference"))
        _, prof = await profiles.deal_profile(opp.id)
        proposals = (
            await session.execute(
                select(Proposal)
                .where(Proposal.opportunity_id == opp.id)
                .order_by(Proposal.created_at.desc())
            )
        ).scalars()
        return ToolResult(
            ok=True,
            data={
                **_deal_row(opp, prof.customer.name),
                "details": opp.details[:2000],
                "lost_reason": opp.lost_reason,
                "customer": {
                    "id": prof.customer.id,
                    "name": prof.customer.name,
                    "email": prof.customer.email,
                    "phone": prof.customer.phone,
                    "company": prof.customer.company,
                },
                "proposals": [
                    {
                        "id": p.id,
                        "amount": str(p.amount),
                        "currency": p.currency,
                        "status": p.status,
                        "valid_until": _iso(p.valid_until),
                    }
                    for p in proposals
                ],
                "payments": [
                    {
                        "id": p.id,
                        "amount": str(p.amount),
                        "status": p.status,
                        "due_date": _iso(p.due_date),
                    }
                    for p in prof.payments
                ],
                "projects": [
                    {"id": p.id, "name": p.name, "status": p.status} for p in prof.projects
                ],
                "follow_ups": [
                    {"id": f.id, "title": f.title, "status": f.status, "due_at": _iso(f.due_at)}
                    for f in prof.followups[:10]
                ],
                "recent_activity": [
                    {"kind": a.kind, "text": a.body[:300], "at": _iso(a.created_at)}
                    for a in prof.activities[:10]
                ],
            },
        )

    async def _update_opportunity(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        opp = await find_deal(session, args.get("deal") or args.get("reference"))
        changed: list[str] = []
        if _given(args, "title"):
            if not str(args["title"]).strip():
                raise ValueError("Deal title cannot be empty.")
            opp.title = str(args["title"]).strip()[:240]
            changed.append("title")
        if _given(args, "details"):
            opp.details = str(args["details"])
            changed.append("details")
        if _given(args, "estimated_value"):
            opp.estimated_value = _money(args["estimated_value"], "deal value")
            changed.append("value")
        if _given(args, "currency"):
            opp.currency = str(args["currency"]).upper()[:8]
            changed.append("currency")
        for key in ("expected_close_date", "next_follow_up"):
            if _given(args, key):
                setattr(opp, key, parse_date(args[key]))
                changed.append(key.replace("_", " "))
        if _given(args, "service"):
            opp.service_id = await _service_id(args["service"])
            changed.append("service")
        if _given(args, "assigned_to"):
            opp.assigned_to_id = (await find_user(session, args["assigned_to"], ctx)).id
            changed.append("owner")
        if not changed:
            raise ValueError("Nothing to change: pass at least one field.")
        session.add(
            Activity(
                customer_id=opp.customer_id,
                opportunity_id=opp.id,
                kind="system",
                body=f"Deal updated by AI: {', '.join(changed)}.",
                created_by_id=actor.user_id,
            )
        )
        await session.commit()
        return ToolResult(ok=True, data={**_deal_row(opp), "changed": changed})

    async def _update_status(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        opp = await find_deal(session, args.get("deal") or args.get("reference"))
        updated = await opportunities.set_status(
            opp_id=opp.id,
            new_status=_stage(args["status"]),
            won_value=_money(args["won_value"], "won value") if _given(args, "won_value") else None,
            lost_reason=str(args.get("lost_reason") or args.get("note") or ""),
            actor_id=actor.user_id,
        )
        return ToolResult(ok=True, data=_deal_row(updated))

    async def _deals_needing_attention(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        idle_days = max(1, int(args.get("idle_days") or 7))
        limit = min(int(args.get("limit") or 10), 25)
        stalled = await billing.list_stalled_deals(idle_days=idle_days, limit=limit)
        due = (
            await session.execute(
                select(Opportunity, Customer.name)
                .join(Customer, Customer.id == Opportunity.customer_id)
                .where(
                    Opportunity.status.not_in(("won", "lost")),
                    Opportunity.next_follow_up.is_not(None),
                    Opportunity.next_follow_up <= _today(),
                )
                .order_by(Opportunity.next_follow_up.asc())
                .limit(limit)
            )
        ).all()
        return ToolResult(
            ok=True,
            data={
                "follow_up_due": [_deal_row(o, name) for o, name in due],
                f"no_update_for_{idle_days}_days": [_deal_row(o, c.name) for o, c in stalled],
            },
        )

    async def _crm_summary(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        summary = await analytics.get_summary()
        since = datetime.now(local_tz()).replace(hour=0, minute=0, second=0, microsecond=0)
        new_today = int(
            (
                await session.execute(
                    select(func.count(Opportunity.id)).where(Opportunity.created_at >= since)
                )
            ).scalar_one()
        )
        open_deals = int(
            (
                await session.execute(
                    select(func.count(Opportunity.id)).where(
                        Opportunity.status.not_in(("won", "lost"))
                    )
                )
            ).scalar_one()
        )
        return ToolResult(
            ok=True, data={**summary, "open_deals": open_deals, "new_deals_today": new_today}
        )

    async def _list_services(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        rows = await profiles.list_services()
        return ToolResult(ok=True, data=[{"id": s.id, "name": s.name} for s in rows])

    # ---- Money: estimates and payments --------------------------------------

    async def _save_estimate(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx, write=True)
        opp = await find_deal(session, args.get("deal") or args.get("reference"))
        rate = _money(args.get("hourly_rate") or 0, "hourly rate")
        lines: list[str] = []
        total_hours = total = Decimal(0)
        for item in args.get("line_items") or []:
            if not isinstance(item, dict):
                continue
            hours = _money(item.get("hours") or 0, "hours")
            amount = _money(item["amount"], "amount") if _given(item, "amount") else hours * rate
            total_hours += hours
            total += amount
            label = str(item.get("name") or item.get("title") or item.get("item") or "Item")
            lines.append(f"- {label}: {hours} h = {amount}")
        if not lines:
            raise ValueError("Add at least one line item with hours or an amount.")
        title = str(args.get("title") or f"Estimate for {opp.title}")
        notes = "\n".join(
            [title, *lines, f"Total: {total_hours} h = {total}"]
            + ([f"Assumptions: {args['assumptions']}"] if args.get("assumptions") else [])
        )
        proposal = await billing.create_proposal(
            opp_id=opp.id,
            amount=total,
            currency=str(args["currency"]).upper()[:8] if _given(args, "currency") else None,
            valid_until=parse_date(args.get("valid_until")),
            notes=notes,
        )
        return ToolResult(
            ok=True,
            data={
                "proposal_id": proposal.id,
                "deal": opp.title,
                "total_hours": str(total_hours),
                "total_amount": str(total),
                "currency": proposal.currency,
                "url": f"/sales/deals/{opp.id}",
            },
        )

    async def _list_payments(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        which = str(args.get("status") or "open").lower()
        rows = await billing.list_payments(
            open_only=which != "all", overdue_on=_today() if which == "overdue" else None
        )
        if _given(args, "customer"):
            c = await find_customer(session, args["customer"])
            rows = [r for r in rows if r[2].id == c.id]
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": ms.id,
                    "amount": str(ms.amount),
                    "currency": ms.currency,
                    "status": ms.status,
                    "due_date": _iso(ms.due_date),
                    "invoice_number": ms.invoice_number,
                    "deal": opp.title,
                    "customer": cust.name,
                }
                for ms, opp, cust in rows[:50]
            ],
        )

    async def _add_payment(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx, write=True)
        opp = await find_deal(session, args.get("deal"))
        amount = _money(args.get("amount"), "amount")
        if amount <= 0:
            raise ValueError("Amount must be more than 0.")
        ms = await billing.create_milestone(
            opp_id=opp.id,
            amount=amount,
            currency=str(args["currency"]).upper()[:8] if _given(args, "currency") else None,
            due_date=parse_date(args.get("due_date")),
            invoice_number=str(args.get("invoice_number") or "")[:80],
        )
        return ToolResult(
            ok=True,
            data={
                "payment_id": ms.id,
                "deal": opp.title,
                "amount": str(ms.amount),
                "status": ms.status,
            },
        )

    async def _mark_paid(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx, write=True)
        ms = await billing.mark_milestone_paid(int(ref_text(args.get("payment_id"), "payment")))
        return ToolResult(
            ok=True, data={"payment_id": ms.id, "status": ms.status, "paid_at": _iso(ms.paid_at)}
        )

    # ---- Follow-ups ----------------------------------------------------------

    async def _create_followup(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        raw_due = str(args.get("due_at_iso") or "").strip()
        due_at: datetime | None = None
        if raw_due:
            try:
                parsed = datetime.fromisoformat(raw_due.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError(f"Invalid due_at_iso '{raw_due}'. Pass ISO-8601.") from None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo(ctx.timezone))
            due_at = parsed.astimezone(UTC)
        label, url, entity_type, entity_id = "", "/my-day/follow-ups", "", ""
        if _given(args, "deal"):
            deal = await find_deal(session, args["deal"])
            label, url = deal.title, f"/sales/deals/{deal.id}"
            entity_type, entity_id = "opportunity", str(deal.id)
        elif _given(args, "customer"):
            c = await find_customer(session, args["customer"])
            label, url = c.name, f"/sales/customers/{c.id}"
            entity_type, entity_id = "customer", str(c.id)
        assignee = (
            (await find_user(session, args["assignee"], ctx)).id
            if _given(args, "assignee")
            else ctx.user_id
        )
        fu = await followups.create_follow_up(
            title=str(args.get("title") or ""),
            note=str(args.get("note") or ""),
            kind=str(args.get("kind") or "follow_up"),
            priority=str(args.get("priority") or "normal"),
            due_at=due_at,
            assigned_to_id=assignee,
            created_by_id=ctx.user_id,
            source=f"ai:{ctx.agent_id}",
            related_label=label,
            related_url=url,
            entity_type=entity_type,
            entity_id=entity_id,
        )
        return ToolResult(
            ok=True,
            data={
                "id": fu.id,
                "title": fu.title,
                "kind": fu.kind,
                "priority": fu.priority,
                "status": fu.status,
                "due_at": _iso(fu.due_at),
                "related": fu.related_label,
                "url": "/my-day/follow-ups",
            },
        )

    async def _list_follow_ups(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx)
        status = str(args.get("status") or "pending")
        page = await followups.list_follow_ups(
            actor=actor,
            status=status if status in ("pending", "done", "snoozed") else None,
            query=str(args.get("query") or "") or None,
            params=PageParams(page=1, page_size=min(int(args.get("limit") or 20), 50)),
        )
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": f.id,
                    "title": f.title,
                    "status": f.status,
                    "priority": f.priority,
                    "kind": f.kind,
                    "due_at": _iso(f.due_at),
                    "related": f.related_label,
                }
                for f in page.items
            ],
        )

    customer = {"type": "string", "description": "Customer id, name, email or phone"}
    deal = {"type": "string", "description": "Deal id, reference, title or customer name"}
    day = {"type": "string", "description": "YYYY-MM-DD ('none' clears it)"}
    stages = {"type": "string", "enum": list(VALID_STAGES)}
    lifecycle = {"type": "string", "enum": list(LIFECYCLE_STAGES)}
    customer_props = {
        "email": {"type": "string"},
        "phone": {"type": "string"},
        "company": {"type": "string"},
        "job_title": {"type": "string"},
        "industry": {"type": "string"},
        "country": {"type": "string"},
        "lifecycle_stage": lifecycle,
        "tags": {"type": "string", "description": "Comma separated"},
        "instagram_username": {"type": "string"},
        "website": {"type": "string"},
        "notes": {"type": "string"},
    }

    def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required or []}

    specs: list[tuple[str, str, dict[str, Any], Any]] = [
        (
            "create_customer",
            "Add a CRM customer. Matches an existing one by email/phone/Instagram (or exact "
            "name when no contact detail is given) instead of making a duplicate.",
            _obj({"name": {"type": "string"}, **customer_props}, ["name"]),
            _create_customer,
        ),
        (
            "list_customers",
            "Search customers by name/company/email/phone, lifecycle stage or tag. Returns total.",
            _obj(
                {
                    "query": {"type": "string"},
                    "lifecycle_stage": lifecycle,
                    "tag": {"type": "string"},
                    "limit": {"type": "integer"},
                }
            ),
            _list_customers,
        ),
        (
            "get_customer",
            "Customer 360: details, deals, projects, payments, meetings, follow-ups, notes, "
            "linked WhatsApp/Instagram chats and remembered facts.",
            _obj({"customer": customer}, ["customer"]),
            _get_customer,
        ),
        (
            "update_customer",
            "Change customer details (only the fields you pass), e.g. lifecycle stage or phone.",
            _obj(
                {"customer": customer, "name": {"type": "string"}, **customer_props}, ["customer"]
            ),
            _update_customer,
        ),
        (
            "add_crm_note",
            "Add a note to a customer's (or deal's) timeline, e.g. call summary.",
            _obj({"customer": customer, "deal": deal, "text": {"type": "string"}}, ["text"]),
            _add_note,
        ),
        (
            "remember_customer_fact",
            "Save a preference/risk/personal fact about a customer for future talking points.",
            _obj(
                {
                    "customer": customer,
                    "text": {"type": "string"},
                    "kind": {"type": "string"},
                    "importance": {"type": "integer", "description": "1 low to 3 high"},
                    "key": {"type": "string", "description": "Stable key to overwrite a fact"},
                },
                ["customer", "text"],
            ),
            _remember_fact,
        ),
        (
            "get_talking_points",
            "Remembered facts and talking points for a customer.",
            _obj({"customer": customer}, ["customer"]),
            _talking_points,
        ),
        (
            "customers_needing_attention",
            "Customers with the most unresolved talking-point facts.",
            _obj({"limit": {"type": "integer"}}),
            _needing_attention,
        ),
        (
            "create_opportunity",
            "Create a lead/deal. Pass `customer` for an existing customer, or customer_name "
            "(+ email, phone/whatsapp, or instagram_username) to add one. Returns the existing "
            "deal if it is already open.",
            _obj(
                {
                    "customer": customer,
                    "customer_name": {"type": "string"},
                    "title": {"type": "string"},
                    "email": {"type": "string"},
                    "phone": {"type": "string"},
                    "whatsapp": {"type": "string"},
                    "instagram_username": {"type": "string"},
                    "company": {"type": "string"},
                    "details": {"type": "string"},
                    "estimated_value": {"type": "number"},
                    "currency": {"type": "string"},
                    "service": {"type": "string", "description": "Service id or name"},
                    "next_follow_up": day,
                    "expected_close_date": day,
                },
                ["title"],
            ),
            _create_opportunity,
        ),
        (
            "list_opportunities",
            "List deals by status ('open' = not won/lost), customer, or text. Returns total.",
            _obj(
                {
                    "status": {
                        "type": "string",
                        "description": "open, new, contacted, qualified, proposal, won or lost",
                    },
                    "customer": customer,
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                }
            ),
            _list_opportunities,
        ),
        (
            "get_opportunity",
            "Deal 360: details, customer, proposals, payments, projects, follow-ups, notes.",
            _obj({"deal": deal}, ["deal"]),
            _get_opportunity,
        ),
        (
            "update_opportunity",
            "Change deal fields (only those passed): title, details, value, currency, dates, "
            "service, owner. Use update_opportunity_status for the stage.",
            _obj(
                {
                    "deal": deal,
                    "title": {"type": "string"},
                    "details": {"type": "string"},
                    "estimated_value": {"type": "number"},
                    "currency": {"type": "string"},
                    "expected_close_date": day,
                    "next_follow_up": day,
                    "service": {"type": "string"},
                    "assigned_to": {"type": "string", "description": "Team member or 'me'"},
                },
                ["deal"],
            ),
            _update_opportunity,
        ),
        (
            "update_opportunity_status",
            "Move a deal to a stage: new, contacted, qualified, proposal, won (optional "
            "won_value) or lost (optional lost_reason).",
            _obj(
                {
                    "deal": deal,
                    "status": stages,
                    "won_value": {"type": "number"},
                    "lost_reason": {"type": "string"},
                },
                ["deal", "status"],
            ),
            _update_status,
        ),
        (
            "deals_needing_attention",
            "Open deals whose follow-up date has come, and deals untouched for idle_days.",
            _obj({"idle_days": {"type": "integer"}, "limit": {"type": "integer"}}),
            _deals_needing_attention,
        ),
        (
            "crm_summary",
            "Pipeline totals by stage, customers count, payments collected/pending/overdue.",
            _obj({}),
            _crm_summary,
        ),
        ("list_crm_services", "List the services we sell.", _obj({}), _list_services),
        (
            "save_estimate",
            "Save an hour-based estimate as a draft proposal on a deal.",
            _obj(
                {
                    "deal": deal,
                    "title": {"type": "string"},
                    "hourly_rate": {"type": "number"},
                    "line_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "hours": {"type": "number"},
                                "amount": {"type": "number"},
                            },
                        },
                    },
                    "assumptions": {"type": "string"},
                    "currency": {"type": "string"},
                    "valid_until": day,
                },
                ["deal", "line_items"],
            ),
            _save_estimate,
        ),
        (
            "list_payments",
            "Payment milestones: status open (default), overdue or all; optional customer.",
            _obj(
                {
                    "status": {"type": "string", "enum": ["open", "overdue", "all"]},
                    "customer": customer,
                }
            ),
            _list_payments,
        ),
        (
            "add_payment_milestone",
            "Add an expected payment (invoice milestone) to a deal.",
            _obj(
                {
                    "deal": deal,
                    "amount": {"type": "number"},
                    "due_date": day,
                    "invoice_number": {"type": "string"},
                    "currency": {"type": "string"},
                },
                ["deal", "amount"],
            ),
            _add_payment,
        ),
        (
            "mark_payment_paid",
            "Mark a payment milestone as paid.",
            _obj({"payment_id": {"type": "integer"}}, ["payment_id"]),
            _mark_paid,
        ),
        (
            "create_followup",
            "Create a follow-up reminder, optionally about a customer or deal and for "
            "another team member. kind: " + ", ".join(KINDS) + ".",
            _obj(
                {
                    "title": {"type": "string"},
                    "note": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]},
                    "due_at_iso": {"type": "string", "description": "ISO-8601 date-time"},
                    "customer": customer,
                    "deal": deal,
                    "assignee": {"type": "string", "description": "Team member or 'me'"},
                },
                ["title"],
            ),
            _create_followup,
        ),
        (
            "list_follow_ups",
            "List follow-ups you can see (status pending/done/snoozed, optional text).",
            _obj(
                {
                    "status": {"type": "string", "enum": ["pending", "done", "snoozed", "all"]},
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                }
            ),
            _list_follow_ups,
        ),
    ]
    for name, desc, schema, fn in specs:
        registry.register(
            FunctionalAgentTool(name=name, description=desc, parameters_schema=schema, handler=fn)
        )
