"""AI tools over CRM Customers and Opportunities (autodiscovered by hello_guy_ai).

Checks the run user's Django model permissions for reads/updates, and captures leads directly into CRM.
"""

from datetime import date as dt_date
from typing import Any, Literal

from django.contrib.auth import get_permission_codename
from django.core.validators import validate_email
from django.db.models import Count, Model, Q
from django.utils import timezone as dj_tz

from crm import services
from crm.models import Customer, EmailMessage, Meeting, Opportunity, Proposal, Service, Source
from hello_guy_ai import ToolError, current_context, tool
from hello_guy_ai.services.scheduling import resolve_requested_slot, zone

MAX_LIMIT = 50
OPPORTUNITY_FIELDS = (
    "reference",
    "title",
    "customer_id",
    "customer__name",
    "customer__email",
    "service__name",
    "source",
    "status",
    "form_type",
    "created_at",
)
STATUSES = Literal["new", "contacted", "qualified", "proposal", "won", "lost"]


def _require(action: str, model: type[Model]) -> None:
    user = current_context().user
    if not user.has_perm(f"{model._meta.app_label}.{get_permission_codename(action, model._meta)}"):
        raise ToolError(f"You don't have permission to {action} {model._meta.verbose_name_plural}.")


def _limit(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


@tool
def list_opportunities(
    status: Literal["open", "new", "contacted", "qualified", "proposal", "won", "lost", "all"] = "open",
    query: str = "",
    unreplied_only: bool = False,
    limit: int = 10,
) -> list[dict]:
    """List inquiries / opportunities, newest first. status "open" = not won or lost yet;
    unreplied_only=true returns only status "new". query matches title, details, service or customer fields.
    Contains personal data: only share it with the user who asked."""
    _require("view", Opportunity)
    qs = Opportunity.objects.order_by("-created_at")
    if unreplied_only:
        qs = qs.filter(status=Opportunity.Status.NEW)
    elif status == "open":
        qs = qs.filter(status__in=Opportunity.OPEN)
    elif status != "all":
        qs = qs.filter(status=status)
    if query:
        qs = qs.filter(
            Q(title__icontains=query)
            | Q(details__icontains=query)
            | Q(service__name__icontains=query)
            | Q(customer__name__icontains=query)
            | Q(customer__email__icontains=query)
            | Q(customer__company__icontains=query)
        )
    return list(qs.values(*OPPORTUNITY_FIELDS)[: _limit(limit)])


@tool
def get_opportunity(reference: str) -> dict:
    """Get one opportunity / inquiry with its details, customer, services and activity timeline by reference."""
    _require("view", Opportunity)
    opp = Opportunity.objects.select_related("customer", "service", "assigned_to").filter(reference=reference).first()
    if opp is None:
        raise ToolError(f"No opportunity {reference!r}. Use list_opportunities to find the reference.")
    c = opp.customer
    return {
        "reference": opp.reference,
        "title": opp.title,
        "details": opp.details,
        "status": opp.status,
        "service": opp.service.name if opp.service else None,
        "services": list(opp.services.values_list("name", flat=True)),
        "source": opp.source,
        "form_type": opp.form_type,
        "created_at": opp.created_at,
        "customer": {"id": c.pk, "name": c.name, "email": c.email, "phone": c.phone, "company": c.company},
        "assigned_to": opp.assigned_to.get_username() if opp.assigned_to else None,
        "activity": list(opp.activities.values("kind", "body", "created_at")[:20]),
    }


def _confirm_status(args: dict) -> str:
    note = f"\nNote: {args['note']}" if args.get("note") else ""
    return f"Set opportunity {args['reference']} to {args['status']}.{note}"


@tool(requires_confirmation=True, confirm_prompt=_confirm_status)
def update_opportunity_status(reference: str, status: STATUSES, note: str = "") -> dict:
    """Change an opportunity's status (e.g. contacted after replying) and log an optional note. Needs approval."""
    _require("change", Opportunity)
    opp = Opportunity.objects.select_related("customer").filter(reference=reference).first()
    if opp is None:
        raise ToolError(f"No opportunity {reference!r}.")
    services.set_status(opp, status, current_context().user, note=note[:1000])
    return {"reference": reference, "status": status}


def _match_services(raw_service: str) -> list[Service]:
    matched: list[Service] = []
    for part in (raw_service or "").split(","):
        if term := part.strip():
            if svc := Service.objects.filter(is_active=True, name__icontains=term).first():
                if svc not in matched:
                    matched.append(svc)
    return matched


@tool
def create_inquiry(
    name: str,
    message: str,
    email: str = "",
    phone: str = "",
    subject: str = "",
    service: str = "",
    preferred_date: str = "",
    preferred_time: str = "",
) -> dict:
    """Save a visitor's project inquiry / contact request directly into CRM as Customer + Opportunity.
    Name, email AND mobile number are required on every channel (on WhatsApp the chat's number is used
    if `phone` is blank). Supports comma-separated `service` names, `preferred_date` ('YYYY-MM-DD'), and
    optional 24h `preferred_time` ('HH:MM' — leave blank to auto-schedule a day-before confirmation follow-up).
    Returns the reference / inquiry_id to share with the visitor."""
    from cms.views import check_maintenance  # same switch as the website's contact form
    from hello_guy_ai.models import Message, Thread

    _require("add", Opportunity)
    ctx = current_context()
    done = Message.objects.filter(run_id=ctx.run_id, name="create_inquiry").exclude(content__startswith="Error:")
    if ctx.run_id and done.exists():
        raise ToolError("An inquiry was already submitted in this reply. Do not submit it again.")

    thread = Thread.objects.filter(pk=ctx.thread_id).first() if ctx.thread_id else None
    contact = services.contact_for_thread(thread) if thread else None
    if contact is None and check_maintenance("inquiries") is not None:
        raise ToolError("Inquiries are temporarily closed. Ask the visitor to try again later.")

    name, message = name.strip(), message.strip()
    # Every customer needs both: email for proposals/invites, mobile for WhatsApp/calls. A WhatsApp contact already has a phone.
    email = email.strip() or (getattr(contact, "email", "") or "").strip()
    phone = phone.strip() or (getattr(contact, "phone", "") or "").strip()
    if len(name) < 2:
        raise ToolError("Ask the visitor for their name.")
    if not email:
        raise ToolError("Ask the visitor for their email address (required).")
    try:
        validate_email(email)
    except Exception:
        raise ToolError("That email address looks invalid. Ask the visitor to check it.") from None
    if sum(ch.isdigit() for ch in phone) < 10:
        raise ToolError("Ask the visitor for their mobile number with country code (required).")
    if len(message) < 5:
        raise ToolError("Ask the visitor to describe what they need.")

    tz = zone(ctx.timezone)
    slot_dt, day_before = None, False
    pref_date, pref_time = (preferred_date or "").strip(), (preferred_time or "").strip()
    if pref_date:
        try:
            slot_dt, day_before = resolve_requested_slot(date_str=pref_date, time_str=pref_time, tz=tz)
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    matched_services = _match_services(service)
    opp = services.create_opportunity(
        name=name[:150],
        email=email,
        phone=phone[:50],
        title=(subject.strip() or message.split("\n")[0])[:255],
        details=message[:5000],
        services_list=matched_services,
        source=services.THREAD_SOURCES.get(contact.platform, Source.WEBSITE_CHAT) if contact else Source.WEBSITE_CHAT,
        form_type=f"{contact.platform_account.get_platform_display()} Bot" if contact else "AI Chat Assistant",
        thread=thread,
        contact=contact,
        default_followup=slot_dt is None,
        allow_backfill=bool(getattr(ctx.user, "is_staff", False) or contact is not None),
    )

    out: dict[str, Any] = {
        "inquiry_id": opp.reference,
        "reference": opp.reference,
        "customer_id": opp.customer_id,
        "services": [s.name for s in matched_services],
        "status": "received",
    }
    if slot_dt is not None:
        req_date_str = pref_date.split("T")[0]
        try:
            req_label = dt_date.fromisoformat(req_date_str).strftime("%d %b %Y")
        except ValueError:
            req_label = req_date_str
        if day_before:
            fu_note = (
                f"Visitor requested meeting on {req_label} (no time specified) — "
                "follow up to ask and confirm a time for tomorrow."
            )
        else:
            local_slot = dj_tz.localtime(slot_dt, tz)
            fu_note = f"Requested meeting for {local_slot:%d %b %Y} at {local_slot.strftime('%I:%M %p').lstrip('0')}."
        fu = services.schedule_follow_up(
            customer=opp.customer,
            opportunity=opp,
            due_at=slot_dt,
            channel="Meeting",
            note=fu_note,
            assigned_to=services.default_staff_assignee(),
        )
        out.update({
            "follow_up_id": fu.pk,
            "follow_up_at": fu.due_at.astimezone(tz).isoformat(),
            "follow_up_note": fu_note,
            "scheduled_for_day_before": day_before,
            "needs_time_confirmation": day_before,
        })
    return out


@tool
def list_crm_services(active_only: bool = True) -> list[dict]:
    """List the CRM services configured for customer opportunities and estimates."""
    _require("view", Service)
    qs = Service.objects.order_by("name")
    if active_only:
        qs = qs.filter(is_active=True)
    return list(qs.values("id", "name", "description", "is_active"))


@tool
def list_customers(query: str = "", limit: int = 10) -> list[dict]:
    """List customers by name, with how many open opportunities each has. query matches name, company, email,
    phone or Instagram username."""
    _require("view", Customer)
    qs = Customer.objects.all()
    if query:
        qs = qs.filter(
            Q(name__icontains=query)
            | Q(company__icontains=query)
            | Q(email__icontains=query)
            | Q(phone__icontains=query)
            | Q(instagram_username__icontains=query)
        )
    qs = qs.annotate(open_opportunities=Count("opportunities", filter=Q(opportunities__status__in=Opportunity.OPEN)))
    return [
        {
            "id": c.pk,
            "customer_id": c.pk,
            "name": c.name,
            "company": c.company,
            "email": c.email,
            "phone": c.phone,
            "source": c.source,
            "open_opportunities": c.open_opportunities,
        }
        for c in qs.order_by("-created_at")[: _limit(limit)]
    ]


@tool
def list_meetings(upcoming_only: bool = True, limit: int = 10) -> list[dict]:
    """List scheduled CRM meetings with customers."""
    from datetime import timedelta

    _require("view", Meeting)
    qs = Meeting.objects.select_related("customer", "opportunity").order_by("start_at")
    if upcoming_only:
        qs = qs.filter(status=Meeting.Status.SCHEDULED, end_at__gte=dj_tz.now() - timedelta(hours=2))
    return [
        {
            "id": m.pk,
            "title": m.title,
            "customer": m.customer.name if m.customer else None,
            "start_at": m.start_at.isoformat(),
            "status": m.status,
            "meet_url": m.meet_url,
        }
        for m in qs[: _limit(limit)]
    ]


def _resolve_meeting_customer(customer_name: str, opportunity_reference: str) -> tuple[Customer | None, Opportunity | None]:
    opp = None
    if (opportunity_reference or "").strip():
        opp = Opportunity.objects.select_related("customer").filter(reference=opportunity_reference.strip()).first()
        if opp is None:
            raise ToolError(f"No opportunity {opportunity_reference!r}. Call list_opportunities first.")
    customer = opp.customer if opp else None
    if customer is None and (customer_name or "").strip():
        matches = list(Customer.objects.filter(name__icontains=customer_name.strip())[:5])
        if not matches:
            raise ToolError(f"Customer '{customer_name}' not found. Call list_customers first to get the exact name.")
        if len(matches) > 1:
            exact = [c for c in matches if c.name.lower() == customer_name.strip().lower()]
            if len(exact) == 1:
                customer = exact[0]
            else:
                names = ", ".join(f"{c.name} (#{c.pk})" for c in matches)
                raise ToolError(f"Multiple customers match '{customer_name}': {names}. Pass opportunity_reference or exact name.")
        else:
            customer = matches[0]
    return customer, opp


def _confirm_meeting(args: dict) -> str:
    cust = None
    opp = None
    ref_arg = (args.get("opportunity_reference") or "").strip()
    if ref_arg:
        opp = Opportunity.objects.select_related("customer").filter(reference=ref_arg).first()
        cust = opp.customer if opp else None
    elif (args.get("customer_name") or "").strip():
        cust = Customer.objects.filter(name__icontains=args["customer_name"].strip()).first()
    who = f" with {cust.name} ({cust.email or 'no email'})" if cust else (
        f" with {args.get('customer_name')}" if args.get("customer_name") else ""
    )
    ref = f" (opportunity {ref_arg})" if ref_arg else ""
    when = args.get("start_at") or "tomorrow, same time"
    return (f"Schedule CRM meeting '{args.get('title')}'{who}{ref} at {when} ({args.get('duration_minutes') or 30} min)? "
            "The customer gets a Google Calendar invite if Google is connected.")


@tool(requires_confirmation=True, confirm_prompt=_confirm_meeting)
def create_meeting(
    title: str,
    customer_name: str = "",
    start_at: str = "",
    duration_minutes: int = 30,
    description: str = "",
    opportunity_reference: str = "",
) -> dict:
    """Schedule a CRM meeting, linked to a customer by name and/or an opportunity by reference. start_at is ISO
    datetime (YYYY-MM-DDTHH:MM). Put the agenda in `description`, one topic per line. Syncs to Google Calendar
    (with a Meet link and the customer invited) when Google is connected; a prep brief is created automatically."""
    from datetime import timedelta

    from django.utils.dateparse import parse_datetime

    from google_workspace import services as google
    from google_workspace.models import GoogleAccount

    _require("add", Meeting)
    if not (title or "").strip():
        raise ToolError("Meeting title is required.")
    customer, opp = _resolve_meeting_customer(customer_name, opportunity_reference)

    ctx = current_context()
    tz = zone(ctx.timezone)
    dt = parse_datetime(start_at.strip()) if start_at.strip() else None
    if dt is None:
        dt = dj_tz.now() + timedelta(days=1)
    if dj_tz.is_naive(dt):
        dt = dj_tz.make_aware(dt, tz)

    mins = max(15, min(int(duration_minutes or 30), 480))
    user = ctx.user
    meeting_obj = Meeting(
        title=title.strip()[:200],
        description=description.strip()[:5000],
        customer=customer,
        opportunity=opp,
        start_at=dt,
        end_at=dt + timedelta(minutes=mins),
        timezone=tz.key,
        attendees=[customer.email] if customer and customer.email else [],
        organizer=user if getattr(user, "is_staff", False) else None,
    )
    meeting_obj.full_clean()
    meeting_obj.save()
    if GoogleAccount.get_solo().is_connected:
        google.sync_meeting(meeting_obj)
    if customer is not None:
        services.add_note(
            user=user,
            customer=customer,
            opportunity=opp,
            kind="meeting",
            body=f"Scheduled meeting '{meeting_obj.title}' at {meeting_obj.start_at.astimezone(tz):%d %b %Y, %I:%M %p}.",
        )
    return {
        "id": meeting_obj.pk,
        "title": meeting_obj.title,
        "customer": customer.name if customer else None,
        "opportunity": opp.reference if opp else None,
        "start_at": meeting_obj.start_at.isoformat(),
        "status": meeting_obj.status,
        "meet_url": meeting_obj.meet_url,
        "google_sync_error": meeting_obj.sync_error,
    }


def _confirm_email(args: dict) -> str:
    cust = Customer.objects.filter(pk=args.get("customer_id")).first()
    target = (args.get("to_email") or (cust.email if cust else "") or "").strip() or "<missing email>"
    body = args.get("body") or ""
    suffix = "…" if len(body) > 400 else ""
    return f"Send email to {target}\nSubject: {args.get('subject')}\n\n{body[:400]}{suffix}"


@tool(requires_confirmation=True, confirm_prompt=_confirm_email)
def send_customer_email(
    customer_id: int,
    subject: str,
    body: str,
    to_email: str = "",
    opportunity_reference: str = "",
) -> dict:
    """Send an email to a CRM customer (via Gmail API if connected, else SMTP) and log it. Needs approval."""
    from crm import email_service

    _require("add", EmailMessage)
    customer = Customer.objects.filter(pk=customer_id).first()
    if customer is None:
        raise ToolError(f"No customer #{customer_id}.")
    clean_subject = (subject or "").replace("\r", " ").replace("\n", " ").strip()
    target = (to_email or "").replace("\r", "").replace("\n", "").strip() or (customer.email or "").strip()
    if not target:
        raise ToolError("Customer has no email address.")
    try:
        validate_email(target)
    except Exception:
        raise ToolError(f"Invalid recipient email address: {target!r}") from None
    opp = Opportunity.objects.filter(reference=opportunity_reference.strip(), customer=customer).first() if opportunity_reference.strip() else None
    try:
        msg = email_service.send_crm_email(
            customer=customer,
            to_email=target,
            subject=clean_subject,
            body=body,
            opportunity=opp,
            user=current_context().user,
        )
    except Exception as exc:
        raise ToolError(f"Could not send email: {type(exc).__name__}") from None
    return {"email_id": msg.pk, "to": msg.recipient, "subject": msg.subject, "status": "sent"}


def _confirm_estimate(args: dict) -> str:
    items = args.get("line_items") or []
    total = 0.0
    lines_list = []
    for i in items[:12]:
        if not isinstance(i, dict):
            continue
        try:
            h, r = float(i.get("hours") or 0), float(i.get("rate") or 0)
            total += h * r
        except (TypeError, ValueError):
            pass
        lines_list.append(f"- {i.get('title')}: {i.get('hours')}h × {i.get('rate')}")
    lines = "\n".join(lines_list)
    return f"Save estimate draft for {args.get('reference')} — total {args.get('currency') or 'INR'} {total:,.0f}?\n{lines}"


@tool(requires_confirmation=True, confirm_prompt=_confirm_estimate)
def save_estimate(
    reference: str,
    line_items: list[dict],
    assumptions: str = "",
    currency: Literal["INR", "USD", "EUR", "GBP"] = "INR",
    valid_days: int = 15,
) -> dict:
    """Save a cost estimate for an opportunity as a DRAFT proposal and set the opportunity's estimated value.
    line_items: [{"title": "Milestone or module", "hours": 40, "rate": 1500}] (rate per hour in `currency`).
    assumptions: scope, exclusions, and what the client must provide. Nothing is sent to the customer."""
    from datetime import timedelta
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

    from django.db import transaction

    _require("change", Opportunity)
    _require("add", Proposal)
    opp = Opportunity.objects.select_related("customer").filter(reference=reference.strip()).first()
    if opp is None:
        raise ToolError(f"No opportunity {reference!r}. Call list_opportunities first.")
    rows, total, total_hours = [], Decimal("0"), Decimal("0")
    for item in line_items or []:
        if not isinstance(item, dict):
            raise ToolError("Each line item must be an object with title, hours, and rate.")
        try:
            hours, rate = Decimal(str(item.get("hours") or 0)), Decimal(str(item.get("rate") or 0))
        except (InvalidOperation, AttributeError):
            raise ToolError("Each line item needs numeric hours and rate.") from None
        title = str(item.get("title") or "").strip()
        if not title or not hours.is_finite() or not rate.is_finite() or hours <= 0 or rate < 0:
            raise ToolError("Each line item needs a title, finite hours > 0 and finite rate ≥ 0.")
        line_total = (hours * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rows.append(f"- {title}: {hours}h × {rate} = {line_total:,.0f}")
        total += line_total
        total_hours += hours
    if not rows:
        raise ToolError("Give at least one line item.")
    total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    notes = "\n".join(rows) + (f"\n\nAssumptions:\n{assumptions.strip()}" if assumptions.strip() else "")
    with transaction.atomic():
        prop = services.add_proposal(
            opportunity=opp,
            title=f"Estimate · {opp.title}"[:200],
            amount=total,
            currency=currency,
            valid_until=dj_tz.localdate() + timedelta(days=max(1, min(int(valid_days), 90))),
            notes=notes,
            user=current_context().user,
        )
        # add_proposal only fills an empty value; a fresh estimate should replace an old one
        opp.estimated_value, opp.currency = total, currency
        opp.save(update_fields=["estimated_value", "currency", "updated_at"])
    return {"proposal_id": prop.pk, "status": prop.status, "total": f"{total:,.2f}", "currency": currency,
            "hours": float(total_hours)}


def _confirm_doc(args: dict) -> str:
    return f"Create Google Doc '{args.get('doc_type')}' for {args.get('reference')} in the customer's Drive folder?"


@tool(requires_confirmation=True, confirm_prompt=_confirm_doc)
def create_requirements_doc(
    reference: str,
    doc_type: Literal["BRD", "FRD", "SOW", "Meeting Notes"],
    content: str,
) -> dict:
    """Create a requirements document (BRD = business requirements, FRD = functional requirements, SOW = scope
    of work) as a Google Doc in the customer's Drive folder, and log it on the opportunity. `content` is the full
    plain-text document with numbered sections. Needs Google Workspace connected."""
    from google_workspace import services as google
    from google_workspace.models import GoogleAccount, GoogleFile

    _require("change", Opportunity)
    _require("add", GoogleFile)
    opp = Opportunity.objects.select_related("customer").filter(reference=reference.strip()).first()
    if opp is None:
        raise ToolError(f"No opportunity {reference!r}. Call list_opportunities first.")
    if len(content.strip()) < 50:
        raise ToolError("Write the full document content first.")
    if not GoogleAccount.get_solo().is_connected:
        raise ToolError("Google Workspace is not connected. Ask an admin to connect it under Google Workspace.")
    user = current_context().user
    try:
        gfile = google.upload_text_as_doc(opp.customer, f"{doc_type} · {opp.title}", content.strip(), user=user)
    except google.GoogleError as exc:
        raise ToolError(str(exc)) from None
    services.add_note(user=user, customer=opp.customer, opportunity=opp, body=f"{doc_type} created: {gfile.url}")
    return {"doc_type": doc_type, "name": gfile.name, "url": gfile.url}


def _customer_by_ref(customer: str) -> Customer:
    """A customer by id, or the single best name/company/email match."""
    _require("view", Customer)
    if str(customer).strip().isdigit():
        found = Customer.objects.filter(pk=int(customer)).first()
    else:
        q = str(customer).strip()
        matches = list(Customer.objects.filter(Q(name__icontains=q) | Q(company__icontains=q) | Q(email__iexact=q))[:2])
        if len(matches) > 1:
            raise ToolError(f"More than one customer matches '{q}'. Call list_customers and pass the customer id.")
        found = matches[0] if matches else None
    if found is None:
        raise ToolError(f"No customer '{customer}'. Call list_customers first.")
    return found


@tool
def get_talking_points(customer: str) -> dict:
    """What to bring up with a customer: delays on their projects, follow-ups they never answered, unpaid invoices,
    stale deals, their mood, promises and preferences. `customer` is a customer id or name. Use before any meeting or call."""
    from crm import facts

    found = _customer_by_ref(customer)
    facts.refresh_facts(found)
    return {
        "customer": found.name,
        "points": [{"kind": f.kind, "importance": f.importance, "text": f.text} for f in facts.talking_points(found, limit=15)],
    }


@tool
def remember_customer_fact(
    customer: str,
    text: str,
    kind: Literal["promise", "preference", "risk", "opportunity", "note"] = "note",
    importance: int = 2,
) -> dict:
    """Save a point to remember about a customer for future meetings, e.g. a promise we made ("send design by
    Friday"), a preference ("prefers WhatsApp"), or a risk ("budget not approved yet"). importance: 1 low, 2 normal, 3 high."""
    from crm import facts

    _require("change", Customer)
    found = _customer_by_ref(customer)
    if not (text or "").strip():
        raise ToolError("Say what to remember.")
    fact = facts.add_fact(found, text, kind=kind, importance=importance, user=current_context().user, by_ai=True)
    return {"saved": True, "fact_id": fact.pk, "customer": found.name}


@tool
def customers_needing_attention(limit: int = 10) -> list[dict]:
    """Customers with open important talking points (silent after follow-ups, delayed projects, unpaid invoices,
    stale deals, upset mood), most urgent first. Use for daily follow-up sweeps."""
    from django.db.models import Max

    from crm.models import CustomerFact

    _require("view", Customer)
    rows = (CustomerFact.objects.filter(resolved_at__isnull=True, importance__gte=2)
            .values("customer_id", "customer__name").annotate(top=Max("importance"), latest=Max("updated_at"))
            .order_by("-top", "-latest")[:_limit(limit)])
    points = {}
    for f in CustomerFact.objects.filter(resolved_at__isnull=True, importance__gte=2,
                                         customer_id__in=[r["customer_id"] for r in rows]).order_by("-importance"):
        points.setdefault(f.customer_id, []).append(f.text)
    return [{"customer_id": r["customer_id"], "customer": r["customer__name"], "points": points.get(r["customer_id"], [])[:4]}
            for r in rows]
