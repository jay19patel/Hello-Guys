"""SSR & HTMX routes for CRM Customers, PMS Timeline/Kanban, CMS, and Google."""

from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse

from app.core.cache import safe_bump_namespace_version
from app.core.config import get_settings
from app.core.dependencies import CacheDep, UnitOfWorkDep
from app.core.email import EmailAttachment, OutgoingEmail
from app.core.exceptions import AppError, ForbiddenError, ValidationError
from app.modules.cms.dependencies import CmsStudioDep
from app.modules.crm.dependencies import (
    BillingServiceDep,
    CalendarSyncDep,
    CrmAnalyticsDep,
    CustomerProfileDep,
    CustomerServiceDep,
    ExpenseServiceDep,
    MeetingServiceDep,
    OpportunityServiceDep,
    RecordingServiceDep,
)
from app.modules.crm.models.crm_models import Customer, Opportunity
from app.modules.google_workspace.dependencies import (
    BusinessGoogleOAuthDep,
    EmailSenderDep,
    GmailDep,
    GoogleDriveDep,
    GoogleOAuthDep,
    GoogleSheetsDep,
)
from app.modules.google_workspace.services.gmail_service import GMAIL_READ_SCOPE
from app.modules.google_workspace.services.oauth_service import DRIVE_LIST_SCOPE
from app.modules.pms.dependencies import ProjectServiceDep
from app.modules.pms.services.pms_service import (
    ProjectService,
    Tracking,
    build_task_tree,
    time_used_pct,
    track,
)
from app.modules.workspace_ops.dependencies import AttachmentServiceDep, FollowUpServiceDep
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.constants import CALENDAR_SYNC_MINUTES
from app.shared.schemas import PageParams
from app.web.deps import (
    WebAdminDep,
    WebSession,
    WebSessionDep,
    WebStaffDep,
    _fmt_currency,
    page_slug,
    redirect_see_other,
    render_page,
    templates,
)
from app.web.routes_auth import enrich_crm_summary

router = APIRouter()

PROJECT_VIEW = Literal["overview", "tasks", "board", "timeline", "meetings"]
TASK_STATUS = Literal["open", "working", "review", "done", "cancelled"]


def _form_number(raw: str, default: str, label: str) -> Decimal:
    """Parse a form amount ("1,20,000" ok); bad or negative input is a 400, not a 500."""
    try:
        value = Decimal((raw or "").replace(",", "").strip() or default)
    except InvalidOperation:
        value = Decimal("-1")
    if not value.is_finite() or value < 0 or value >= Decimal("1e10"):
        raise ValidationError(f"{label} must be a positive number.", code="web.invalid_number")
    return value.quantize(Decimal("0.01"))


def _parse_local_dt(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.strip())
    # A datetime-local field carries no offset: it is the wall clock of the workspace.
    return (dt.replace(tzinfo=local_tz()) if dt.tzinfo is None else dt).astimezone(UTC)


def _parse_opt_date(raw: str) -> date | None:
    clean = raw.strip()
    return date.fromisoformat(clean) if clean else None


def _build_pms_timeline(tasks: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    today = datetime.now(local_tz()).date()
    win_start = today - timedelta(days=4)
    days = []
    for offset in range(14):
        d = win_start + timedelta(days=offset)
        days.append(
            {
                "dow": d.strftime("%a"),
                "num": d.day,
                "is_today": d == today,
                "is_weekend": d.weekday() >= 5,
            }
        )

    rows = []
    for t in tasks:
        t_start = (
            t.started_at.date()
            if t.started_at
            else (t.created_at.date() if t.created_at else today)
        )
        t_end = t.due_date or (t_start + timedelta(days=2))
        start_idx = max(0.0, min(12.5, float((t_start - win_start).days)))
        span = max(1.5, min(14.0 - start_idx, float((t_end - t_start).days + 1)))
        rows.append(
            {
                "task": t,
                "left_pct": round(start_idx / 14.0 * 100.0, 2),
                "width_pct": round(max(span / 14.0 * 100.0, 14.0), 2),
            }
        )
    return days, rows


@router.get("/sales/dash")
@router.get("/sales/customers")
@router.get("/sales/deals")
@router.get("/sales/payments")
async def crm_page(
    request: Request,
    session: WebSessionDep,
    customers: CustomerServiceDep,
    opps: OpportunityServiceDep,
    calendar: CalendarSyncDep,
    analytics: CrmAnalyticsDep,
    billing: BillingServiceDep,
    profiles: CustomerProfileDep,
    q: str = "",
    stage: str = "",
) -> Response:
    tab = {"dash": "overview", "deals": "opportunities"}.get(page := page_slug(request), page)
    cust_page = await customers.list_customers(query=q, params=PageParams(page=1, page_size=50))
    cust_items = [c for c in cust_page.items if not stage or c.lifecycle_stage == stage]
    opp_page = await opps.list_opportunities(params=PageParams(page=1, page_size=50))
    summary = enrich_crm_summary(await analytics.get_summary())
    return render_page(
        request,
        "crm.html",
        session=session,
        active_module="crm",
        active_nav=f"crm_{tab}",
        page_title="Sales",
        tab=tab,
        q=q,
        stage=stage,
        customers=cust_items,
        opportunities=opp_page.items,
        customer_names=await profiles.names_for({o.customer_id for o in opp_page.items}),
        meetings=await calendar.agenda(session.user.id, private=False) if tab == "overview" else [],
        analytics=summary,
        payments=await billing.list_payments(limit=100) if tab == "payments" else [],
        today=datetime.now(local_tz()).date(),
        now_utc=datetime.now(UTC),
    )


@router.post("/web/crm/payments")
async def web_create_payment(
    request: Request,
    _session: WebStaffDep,
    billing: BillingServiceDep,
    cache: CacheDep,
    opportunity_id: Annotated[int, Form()],
    amount: Annotated[str, Form()],
    due_date: Annotated[str, Form()] = "",
    invoice_number: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    try:
        due = date.fromisoformat(due_date) if due_date else None
    except ValueError:
        due = None
    await billing.create_milestone(
        opp_id=opportunity_id,
        amount=_form_number(amount, "0", "Amount"),
        due_date=due,
        invoice_number=invoice_number.strip()[:80],
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(next or "/sales/payments", request=request)


@router.post("/web/crm/payments/{milestone_id}/paid")
async def web_mark_payment_paid(
    request: Request,
    milestone_id: int,
    _session: WebStaffDep,
    billing: BillingServiceDep,
    cache: CacheDep,
    next: str = "",
) -> Response:
    await billing.mark_milestone_paid(milestone_id)
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(next or "/sales/payments", request=request)


@router.post("/web/crm/payments/{milestone_id}/remind")
async def web_payment_followup(
    request: Request,
    milestone_id: int,
    session: WebSessionDep,
    billing: BillingServiceDep,
    followups: FollowUpServiceDep,
    next: str = "",
) -> Response:
    """Put "collect this payment" on the founder's follow-up list for tomorrow 10:00."""
    ms, opp, cust = await billing.get_payment(milestone_id)
    tomorrow = datetime.now(local_tz()).date() + timedelta(days=1)
    await followups.create_follow_up(
        title=f"Collect {_fmt_currency(ms.amount, ms.currency)} from {cust.name} ({opp.title})",
        kind="payment",
        priority="high",
        due_at=datetime.combine(tomorrow, time(10, 0)),
        assigned_to_id=session.principal.user_id,
        created_by_id=session.principal.user_id,
        related_label=ms.invoice_number or opp.reference,
        related_url=f"/sales/invoices/{ms.id}",
    )
    return redirect_see_other(next or "/sales/payments", request=request)


@router.get("/sales/invoices/{milestone_id}")
async def invoice_page(
    request: Request,
    milestone_id: int,
    session: WebSessionDep,
    billing: BillingServiceDep,
    studio: CmsStudioDep,
) -> Response:
    """Printable invoice (browser Print -> Save as PDF)."""
    ms, opp, cust = await billing.get_payment(milestone_id)
    site = await studio.get_site_settings()
    return render_page(
        request,
        "invoice.html",
        session=session,
        page_title=f"Invoice {ms.invoice_number or ms.id}",
        ms=ms,
        opp=opp,
        cust=cust,
        site=site,
        issued=datetime.now(local_tz()).date(),
    )


@router.post("/web/crm/customers")
async def web_create_customer(
    request: Request,
    session: WebSessionDep,
    customers: CustomerServiceDep,
    cache: CacheDep,
    name: Annotated[str, Form()],
    job_title: Annotated[str, Form()] = "",
    company: Annotated[str, Form()] = "",
    industry: Annotated[str, Form()] = "",
    country: Annotated[str, Form()] = "",
    lifecycle_stage: Annotated[str, Form()] = "lead",
    tags: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    instagram_username: Annotated[str, Form()] = "",
    website: Annotated[str, Form()] = "",
) -> Response:
    await customers.get_or_create_customer(
        name=name,
        job_title=job_title,
        company=company,
        industry=industry,
        country=country,
        lifecycle_stage=lifecycle_stage,
        tags=tags,
        email=email,
        phone=phone,
        instagram_username=instagram_username,
        website=website,
        source="manual",
        owner_id=session.principal.user_id,
    )
    await safe_bump_namespace_version(cache, "crm")
    return redirect_see_other("/sales/customers", request=request)


@router.post("/web/crm/customers/{customer_id}/update")
async def web_update_customer(
    request: Request,
    customer_id: int,
    _session: WebSessionDep,
    customers: CustomerServiceDep,
    cache: CacheDep,
    lifecycle_stage: Annotated[str, Form()] = "lead",
    job_title: Annotated[str, Form()] = "",
    tags: Annotated[str, Form()] = "",
) -> Response:
    await customers.update_customer(
        customer_id,
        changes={
            "lifecycle_stage": lifecycle_stage,
            "job_title": job_title,
            "tags": tags,
        },
    )
    await safe_bump_namespace_version(cache, "crm")
    return redirect_see_other("/sales/customers", request=request)


async def _customer_emails(
    session: Any, oauth: Any, gmail: Any, address: str
) -> tuple[list[Any], str]:
    """Messages to/from one address in the signed-in person's own Gmail."""
    if not (session.is_staff and address):
        return [], "off"
    acct = await oauth.get_status()
    if not acct.refresh_token_encrypted:
        return [], "off"
    if not await gmail.has_scope(GMAIL_READ_SCOPE):
        return [], "reconnect"
    try:
        return await gmail.list_recent(query=f"from:{address} OR to:{address}", limit=8), "ok"
    except AppError as exc:
        return [], f"error: {exc.message}"


@router.get("/sales/customers/{customer_id}")
async def customer_detail_page(
    request: Request,
    customer_id: int,
    session: WebSessionDep,
    attachments: AttachmentServiceDep,
    calendar: CalendarSyncDep,
    profiles: CustomerProfileDep,
    oauth: GoogleOAuthDep,
    gmail: GmailDep,
    expenses: ExpenseServiceDep,
) -> Response:
    profile = await profiles.customer_profile(customer_id)
    emails, gmail_state = await _customer_emails(session, oauth, gmail, profile.customer.email)
    return render_page(
        request,
        "customer_detail.html",
        session=session,
        active_module="crm",
        active_nav="crm_customers",
        page_title=profile.customer.name,
        p=profile,
        c=profile.customer,
        services=await profiles.list_services(),
        emails=emails,
        gmail_state=gmail_state,
        expense_categories=await expenses.categories(),
        today=datetime.now(local_tz()).date(),
        now_utc=datetime.now(UTC),
        files=await attachments.list_for(
            [("customer", customer_id), *(("deal", d.id) for d in profile.deals)]
        ),
        meetings=await calendar.linked(session.user.id, customer_id=customer_id),
    )


@router.get("/sales/deals/{opp_id}")
async def deal_detail_page(
    request: Request,
    opp_id: int,
    session: WebSessionDep,
    attachments: AttachmentServiceDep,
    calendar: CalendarSyncDep,
    profiles: CustomerProfileDep,
) -> Response:
    opp, profile = await profiles.deal_profile(opp_id)
    return render_page(
        request,
        "deal_detail.html",
        session=session,
        active_module="crm",
        active_nav="crm_opportunities",
        page_title=opp.title,
        opp=opp,
        p=profile,
        files=await attachments.list_for([("deal", opp_id)]),
        meetings=await calendar.linked(session.user.id, deal_id=opp_id),
        c=profile.customer,
        services=await profiles.list_services(),
        today=datetime.now(local_tz()).date(),
    )


@router.post("/web/crm/customers/{customer_id}/edit")
async def web_edit_customer(
    request: Request,
    customer_id: int,
    _session: WebStaffDep,
    customers: CustomerServiceDep,
    cache: CacheDep,
    name: Annotated[str, Form()],
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    instagram_username: Annotated[str, Form()] = "",
    company: Annotated[str, Form()] = "",
    job_title: Annotated[str, Form()] = "",
    website: Annotated[str, Form()] = "",
    industry: Annotated[str, Form()] = "",
    country: Annotated[str, Form()] = "",
    lifecycle_stage: Annotated[str, Form()] = "lead",
    tags: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
) -> Response:
    if not name.strip():
        raise ValidationError("Name cannot be empty.", code="crm.blank_name")
    if lifecycle_stage not in ("lead", "prospect", "customer", "vip", "churned"):
        lifecycle_stage = "lead"
    await customers.update_customer(
        customer_id,
        changes={
            "name": name[:160],
            "phone": phone[:40],
            "email": email[:254],
            "instagram_username": instagram_username.strip().lstrip("@")[:80],
            "company": company[:160],
            "job_title": job_title[:120],
            "website": website[:300],
            "industry": industry[:100],
            "country": country[:80],
            "lifecycle_stage": lifecycle_stage,
            "tags": tags[:255],
            "notes": notes[:10000],
        },
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(f"/sales/customers/{customer_id}", request=request)


@router.post("/web/crm/customers/{customer_id}/note")
async def web_customer_note(
    request: Request,
    customer_id: int,
    session: WebStaffDep,
    profiles: CustomerProfileDep,
    body: Annotated[str, Form()],
    opportunity_id: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    await profiles.customer_profile(customer_id)  # 404 for an unknown customer
    await profiles.add_note(
        customer_id=customer_id,
        body=body,
        opportunity_id=int(opportunity_id) if opportunity_id.isdigit() else None,
        actor_id=session.principal.user_id,
    )
    return redirect_see_other(next or f"/sales/customers/{customer_id}", request=request)


@router.post("/web/crm/customers/{customer_id}/followup")
async def web_customer_followup(
    request: Request,
    customer_id: int,
    session: WebSessionDep,
    profiles: CustomerProfileDep,
    followups: FollowUpServiceDep,
    title: Annotated[str, Form()],
    due_at: Annotated[str, Form()] = "",
    opportunity_id: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    profile = await profiles.customer_profile(customer_id)
    try:
        due = datetime.fromisoformat(due_at).replace(tzinfo=local_tz()) if due_at else None
    except ValueError:
        due = None
    deal = int(opportunity_id) if opportunity_id.isdigit() else None
    await followups.create_follow_up(
        title=title,
        priority="normal",
        due_at=due
        or datetime.combine(datetime.now(local_tz()).date() + timedelta(days=1), time(10, 0)),
        assigned_to_id=session.principal.user_id,
        created_by_id=session.principal.user_id,
        related_label=profile.customer.name,
        related_url=f"/sales/deals/{deal}" if deal else f"/sales/customers/{customer_id}",
        entity_type="opportunity" if deal else "customer",
        entity_id=str(deal or customer_id),
    )
    return redirect_see_other(next or f"/sales/customers/{customer_id}", request=request)


@router.post("/web/crm/opportunities")
async def web_create_opportunity(
    request: Request,
    session: WebSessionDep,
    opps: OpportunityServiceDep,
    customers: CustomerServiceDep,
    cache: CacheDep,
    customer_name: Annotated[str, Form()],
    title: Annotated[str, Form()],
    email: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    estimated_value: Annotated[str, Form()] = "0",
    service_id: Annotated[str, Form()] = "",
    customer_id: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    picked = int(customer_id) if customer_id.isdigit() else None
    if picked is None and not (email.strip() or phone.strip()):
        # Name only: reuse the customer with exactly this name instead of creating a twin.
        found = await customers.list_customers(
            query=customer_name.strip(), params=PageParams(page=1, page_size=20)
        )
        for c in found.items:
            if c.name.strip().lower() == customer_name.strip().lower():
                picked = c.id
                break
    await opps.create_lead_and_opportunity(
        customer_id=picked,
        customer_name=customer_name,
        title=title,
        email=email,
        phone=phone.strip()[:40],
        service_id=int(service_id) if service_id.isdigit() else None,
        estimated_value=_form_number(estimated_value, "0", "Deal value"),
        assigned_to_id=session.principal.user_id,
        source="manual",
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(next or "/sales/deals", request=request)


@router.post("/web/crm/opportunities/{opp_id}/status")
async def web_update_opportunity_status(
    request: Request,
    opp_id: int,
    session: WebSessionDep,
    opps: OpportunityServiceDep,
    cache: CacheDep,
    status: Annotated[str, Form()],
    next: str = "",
) -> Response:
    await opps.set_status(opp_id=opp_id, new_status=status, actor_id=session.principal.user_id)
    await safe_bump_namespace_version(cache, "crm")
    return redirect_see_other(next or "/sales/deals", request=request)


@router.post("/web/crm/meetings")
async def web_schedule_meeting(
    request: Request,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    meetings: MeetingServiceDep,
    cache: CacheDep,
    title: Annotated[str, Form()],
    start_at: Annotated[str, Form()],
    minutes: Annotated[int, Form(ge=5, le=1440)] = 30,
    attendees: Annotated[str, Form()] = "",
    customer_id: Annotated[str, Form()] = "",
    opportunity_id: Annotated[str, Form()] = "",
    project_id: Annotated[str, Form()] = "",
    task_id: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    link = await _meeting_link(pms, session, project_id=project_id, task_id=task_id)
    try:
        starts = _parse_local_dt(start_at)
    except ValueError as exc:
        raise ValidationError("Choose a start date and time.", code="crm.bad_start") from exc
    await meetings.schedule_meeting(
        title=title,
        start_at=starts,
        end_at=starts + timedelta(minutes=minutes),
        attendees=[a.strip() for a in attendees.split(",") if a.strip()],
        organizer_id=session.principal.user_id,
        sync_to_google=True,
        with_google_meet=True,
        customer_id=link.get("customer_id", int(customer_id) if customer_id.isdigit() else None),
        opportunity_id=link.get(
            "opportunity_id", int(opportunity_id) if opportunity_id.isdigit() else None
        ),
        project_id=link.get("project_id"),
        task_id=link.get("task_id"),
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(next or "/google/meetings", request=request)


@router.post("/web/crm/meetings/now")
async def web_meeting_now(
    request: Request,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    meetings: MeetingServiceDep,
    cache: CacheDep,
    project_id: str = "",
    task_id: str = "",
) -> Response:
    """One click: a 30-minute meeting starting now, about this task or project."""
    link = await _meeting_link(pms, session, project_id=project_id, task_id=task_id)
    if not link:
        raise ValidationError("Choose a task or project.", code="crm.meeting_subject")
    if link["task_id"] is not None:
        title = (await pms.get_task(link["task_id"], session.principal))[0].title
    else:
        title = (await pms.get_project(int(project_id), session.principal)).name
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    meeting = await meetings.schedule_meeting(
        title=title[:200],
        start_at=now,
        end_at=now + timedelta(minutes=30),
        organizer_id=session.user.id,
        customer_id=link.get("customer_id"),
        opportunity_id=link.get("opportunity_id"),
        project_id=link["project_id"],
        task_id=link["task_id"],
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other(f"/google/meetings/{meeting.id}", request=request)


async def _meeting_link(
    pms: ProjectService, session: WebSession, *, project_id: str, task_id: str
) -> dict[str, int | None]:
    """Meeting fields for a chosen task or project, checked against what the person may see."""
    if task_id.isdigit():
        task, project = await pms.get_task(int(task_id), session.principal)
        found: int | None = task.id
    elif project_id.isdigit():
        project, found = await pms.get_project(int(project_id), session.principal), None
    else:
        return {}
    link: dict[str, int | None] = {"project_id": project.id, "task_id": found}
    # The client work's deal and customer come along, so Sales shows the meeting too.
    if project.opportunity_id is not None:
        link |= {"opportunity_id": project.opportunity_id, "customer_id": None}
    elif project.customer_id is not None:
        link |= {"customer_id": project.customer_id, "opportunity_id": None}
    return link


@router.post("/web/crm/meetings/{meeting_id}/google")
async def web_retry_meeting_google(
    request: Request,
    meeting_id: int,
    session: WebStaffDep,
    meetings: MeetingServiceDep,
) -> Response:
    await meetings.retry_google(meeting_id, actor_id=session.user.id)
    return redirect_see_other("/google/meetings", request=request)


@router.get("/google/meetings")
async def meetings_page(
    request: Request,
    session: WebSessionDep,
    calendar: CalendarSyncDep,
    customers: CustomerServiceDep,
    oauth: GoogleOAuthDep,
    view: Literal["upcoming", "past"] = "upcoming",
) -> Response:
    uid = session.user.id
    connected = bool((await oauth.get_status()).refresh_token_encrypted)
    sync = await calendar.status(uid, sync_if_new=connected)
    days: dict[str, list[Any]] = {}
    today = datetime.now(local_tz()).date()
    names = {today: "Today", today + timedelta(days=1): "Tomorrow"}
    for item in await calendar.agenda(uid, past=view == "past"):
        # Something already running (or an all-day event) belongs under today, not its start day.
        day = item.start_at.astimezone(local_tz()).date()
        day = day if view == "past" else max(day, today)
        days.setdefault(names.get(day) or day.strftime("%A, %d %B"), []).append(item)
    cust_page = await customers.list_customers(query="", params=PageParams(page=1, page_size=100))
    return render_page(
        request,
        "meetings.html",
        session=session,
        active_module="google",
        active_nav="meetings",
        page_title="Meetings",
        view=view,
        connected=connected,
        sync=sync,
        sync_minutes=CALENDAR_SYNC_MINUTES,
        days=list(days.items()),
        customers=cust_page.items,
    )


@router.get("/google/meetings/{meeting_id}")
async def meeting_page(
    request: Request,
    meeting_id: int,
    session: WebSessionDep,
    attachments: AttachmentServiceDep,
    calendar: CalendarSyncDep,
    recordings: RecordingServiceDep,
    pms: ProjectServiceDep,
) -> Response:
    meeting, item = await calendar.get_visible(meeting_id, session.user.id)
    projects = (
        await pms.list_projects(
            actor=session.principal, params=PageParams(page=1, page_size=100)
        )
    ).items
    choices = [(p, await pms.list_tasks(p.id, session.principal)) for p in projects]
    return render_page(
        request,
        "meeting.html",
        session=session,
        active_module="google",
        active_nav="meetings",
        page_title=meeting.title,
        meeting=meeting,
        m=item,
        recordings=await recordings.list_for(meeting_id),
        transcripts=await calendar.transcripts(meeting_id),
        files=await attachments.list_for([("meeting", meeting_id)]),
        choices=choices,
    )


@router.post("/web/crm/meetings/{meeting_id}/details")
async def web_save_meeting_details(
    request: Request,
    meeting_id: int,
    session: WebStaffDep,
    calendar: CalendarSyncDep,
    pms: ProjectServiceDep,
    uow: UnitOfWorkDep,
    notes: Annotated[str, Form(max_length=20000)] = "",
    about: Annotated[str, Form()] = "",
) -> Response:
    """Save notes and what the meeting was about ("task:5", "project:2" or empty)."""
    meeting, _ = await calendar.get_visible(meeting_id, session.user.id)
    kind, _, ref = about.partition(":")
    link = await _meeting_link(
        pms,
        session,
        project_id=ref if kind == "project" else "",
        task_id=ref if kind == "task" else "",
    )
    meeting.outcome = notes.strip()
    meeting.project_id = link.get("project_id")
    meeting.task_id = link.get("task_id")
    # Keep a customer that Google sync or a person already set; only fill what is missing.
    if meeting.opportunity_id is None and link.get("opportunity_id"):
        opp = await uow.session.get(Opportunity, link["opportunity_id"])
        if opp is not None and meeting.customer_id in (None, opp.customer_id):
            meeting.opportunity_id, meeting.customer_id = opp.id, opp.customer_id
    meeting.customer_id = meeting.customer_id or link.get("customer_id")
    await uow.commit()
    return redirect_see_other(f"/google/meetings/{meeting_id}", request=request)


@router.post("/web/crm/meetings/{meeting_id}/transcript")
async def web_add_transcript(
    request: Request,
    meeting_id: int,
    session: WebStaffDep,
    calendar: CalendarSyncDep,
    meetings: MeetingServiceDep,
    text: Annotated[str, Form(max_length=500_000)],
) -> Response:
    await calendar.get_visible(meeting_id, session.user.id)
    await meetings.add_transcript(meeting_id=meeting_id, raw_text=text)
    return redirect_see_other(f"/google/meetings/{meeting_id}", request=request)


@router.post("/web/crm/meetings/{meeting_id}/recordings")
async def web_add_recording(
    request: Request,
    meeting_id: int,
    session: WebStaffDep,
    calendar: CalendarSyncDep,
    recordings: RecordingServiceDep,
    file: Annotated[UploadFile, File()],
) -> Response:
    await calendar.get_visible(meeting_id, session.user.id)
    limit = get_settings().max_upload_bytes
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise ValidationError(
            f"The recording is larger than {limit // 1024 // 1024} MB.", code="crm.audio_too_large"
        )
    await recordings.add(
        meeting_id=meeting_id,
        filename=file.filename or "",
        content=content,
        user_id=session.user.id,
        to_text=session.ai_enabled,
    )
    return redirect_see_other(f"/google/meetings/{meeting_id}", request=request)


@router.get("/web/recordings/{recording_id}")
async def recording_audio(
    recording_id: int,
    session: WebSessionDep,
    calendar: CalendarSyncDep,
    recordings: RecordingServiceDep,
) -> Response:
    rec = await recordings.get(recording_id)
    await calendar.get_visible(rec.meeting_id, session.user.id)
    path, media_type = recordings.file(rec)
    return FileResponse(
        path,
        media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/web/recordings/{recording_id}/{action}")
async def web_recording_action(
    request: Request,
    recording_id: int,
    action: Literal["text", "delete"],
    session: WebStaffDep,
    calendar: CalendarSyncDep,
    recordings: RecordingServiceDep,
) -> Response:
    rec = await recordings.get(recording_id)
    await calendar.get_visible(rec.meeting_id, session.user.id)
    if action == "text":
        if not session.ai_enabled:
            raise ValidationError(
                "Turn AI on in Settings to convert speech to text.", code="ai.disabled"
            )
        await recordings.queue_text(rec)
    elif session.is_admin or rec.uploaded_by_id == session.user.id:
        await recordings.delete(rec)
    else:
        raise ForbiddenError("Only an Admin or the person who added it can delete a recording.")
    return redirect_see_other(f"/google/meetings/{rec.meeting_id}", request=request)


@router.post("/web/meetings/sync")
async def web_sync_meetings(
    request: Request, session: WebSessionDep, calendar: CalendarSyncDep, view: str = "upcoming"
) -> Response:
    await calendar.sync_user(session.user.id)
    return redirect_see_other(
        "/google/meetings?view=past" if view == "past" else "/google/meetings", request=request
    )


async def _my_projects(pms: ProjectService, session: WebSession) -> list[Any]:
    """Every project this person may open; the sidebar lists the ones still running."""
    page = await pms.list_projects(
        actor=session.principal, params=PageParams(page=1, page_size=100)
    )
    return list(page.items)


def _milestone_tracking(
    tasks: list[Any], milestones: list[Any], today: date
) -> dict[int, Tracking]:
    return {m.id: track([t for t in tasks if t.milestone_id == m.id], today) for m in milestones}


@router.get("/projects/dash")
async def projects_dash(
    request: Request, session: WebSessionDep, pms: ProjectServiceDep
) -> Response:
    projects = await _my_projects(pms, session)
    running = [p for p in projects if p.status != "archived"]
    tasks, milestones = await pms.all_work([p.id for p in running])
    today = datetime.now(local_tz()).date()
    return render_page(
        request,
        "projects_dash.html",
        session=session,
        active_module="pms",
        active_nav="pms_dash",
        page_title="Projects",
        projects=projects,
        running=running,
        overall=track(tasks, today),
        tracking={p.id: track([t for t in tasks if t.project_id == p.id], today) for p in running},
        time_used={p.id: time_used_pct(p, today) for p in running},
        milestones=milestones,
        ms_tracking=_milestone_tracking(tasks, milestones, today),
        names={p.id: p.name for p in projects},
        people=await pms.people(),
        today=today,
    )


@router.get("/projects/new")
async def new_project_page(
    request: Request,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    customers: CustomerServiceDep,
) -> Response:
    page = await customers.list_customers(query="", params=PageParams(page=1, page_size=100))
    return render_page(
        request,
        "project_new.html",
        session=session,
        active_module="pms",
        active_nav="pms_new",
        page_title="New project",
        projects=await _my_projects(pms, session),
        customers=page.items,
    )


@router.get("/projects/{project_id:int}")
async def project_home(project_id: int) -> Response:
    return redirect_see_other(f"/projects/{project_id}/overview")


@router.get("/projects/{project_id:int}/overview")
@router.get("/projects/{project_id:int}/tasks")
@router.get("/projects/{project_id:int}/board")
@router.get("/projects/{project_id:int}/timeline")
@router.get("/projects/{project_id:int}/meetings")
@router.get("/projects/{project_id:int}/files")
async def project_page(
    request: Request,
    project_id: int,
    session: WebSessionDep,
    attachments: AttachmentServiceDep,
    uow: UnitOfWorkDep,
    pms: ProjectServiceDep,
    customers_svc: CustomerServiceDep,
    calendar: CalendarSyncDep,
) -> Response:
    view = page_slug(request)
    selected = await pms.get_project(project_id, session.principal)
    milestones = await pms.list_milestones(project_id, session.principal)
    tasks = await pms.list_tasks(project_id, session.principal)
    timeline_days, timeline_rows = _build_pms_timeline(tasks)
    meetings = await calendar.linked(session.user.id, project_id=project_id)
    today = datetime.now(local_tz()).date()
    customers = (
        (
            await customers_svc.list_customers(query="", params=PageParams(page=1, page_size=100))
        ).items
        if view == "overview"
        else []
    )
    return render_page(
        request,
        "pms.html",
        session=session,
        active_module="pms",
        active_nav="pms_project",
        page_title=selected.name,
        projects=await _my_projects(pms, session),
        selected_project=selected,
        linked_customer=await uow.session.get(Customer, selected.customer_id)
        if selected.customer_id
        else None,
        customers=customers,
        member_ids=await pms.member_ids(project_id),
        tr=track(tasks, today),
        time_used=time_used_pct(selected, today),
        ms_tracking=_milestone_tracking(tasks, milestones, today),
        board=await pms.get_board(project_id, session.principal),
        milestones=milestones,
        timeline_days=timeline_days,
        timeline_rows=timeline_rows,
        tree=build_task_tree(tasks, milestones),
        tasks={t.id: t for t in tasks},
        milestone_names={m.id: m.title for m in milestones},
        files=await attachments.list_for(
            [("project", project_id), *(("task", t.id) for t in tasks)]
        ),
        meetings=meetings,
        meeting_counts=Counter(m.task_id for m in meetings),
        people=await pms.people(),
        today=today,
        view=view,
    )


@router.post("/web/pms/projects/{project_id}/edit")
async def web_edit_project(
    request: Request,
    project_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    cache: CacheDep,
    name: Annotated[str, Form(min_length=1, max_length=200)],
    description: Annotated[str, Form(max_length=5000)] = "",
    status: Annotated[Literal["active", "on_hold", "completed", "archived"], Form()] = "active",
    budget: Annotated[str, Form()] = "0",
    customer_id: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form()] = "",
    due_date: Annotated[str, Form()] = "",
) -> Response:
    await pms.edit_project(
        project_id,
        actor=session.principal,
        name=name,
        description=description,
        status=status,
        budget=_form_number(budget, "0", "Budget"),
        customer_id=int(customer_id) if customer_id.isdigit() else None,
        start_date=_parse_opt_date(start_date),
        due_date=_parse_opt_date(due_date),
    )
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(f"/projects/{project_id}/overview", request=request)


@router.post("/web/pms/projects/{project_id}/members")
async def web_project_member(
    request: Request,
    project_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    user_id: Annotated[int, Form()],
    member: Annotated[bool, Form()] = True,
) -> Response:
    await pms.set_member(project_id, user_id, member=member, actor=session.principal)
    # Someone who leaves a project cannot open it any more.
    left = not member and user_id == session.user.id and not session.is_admin
    return redirect_see_other(
        "/projects/dash" if left else f"/projects/{project_id}/overview", request=request
    )


@router.post("/web/pms/milestones/{milestone_id}/edit")
async def web_edit_milestone(
    request: Request,
    milestone_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form(min_length=1, max_length=200)],
    due_date: Annotated[str, Form()] = "",
) -> Response:
    ms = await pms.edit_milestone(
        milestone_id, title=title, due_date=_parse_opt_date(due_date), actor=session.principal
    )
    return redirect_see_other(f"/projects/{ms.project_id}/overview", request=request)


@router.post("/web/pms/milestones/{milestone_id}/delete")
async def web_delete_milestone(
    request: Request, milestone_id: int, session: WebStaffDep, pms: ProjectServiceDep
) -> Response:
    project_id = await pms.delete_milestone(milestone_id, actor=session.principal)
    return redirect_see_other(f"/projects/{project_id}/overview", request=request)


@router.post("/web/pms/projects")
async def web_create_project(
    request: Request,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    cache: CacheDep,
    name: Annotated[str, Form()],
    budget: Annotated[str, Form()] = "0",
    health: Annotated[str, Form()] = "on_track",
    description: Annotated[str, Form()] = "",
    customer_id: Annotated[str, Form()] = "",
    opportunity_id: Annotated[str, Form()] = "",
    start_date: Annotated[str, Form()] = "",
    due_date: Annotated[str, Form()] = "",
    milestones: Annotated[str, Form(max_length=4000)] = "",
) -> Response:
    created = await pms.create_project(
        name=name,
        description=description,
        health=health,
        customer_id=int(customer_id) if customer_id.strip() else None,
        opportunity_id=int(opportunity_id) if opportunity_id.isdigit() else None,
        budget=_form_number(budget, "0", "Budget"),
        start_date=_parse_opt_date(start_date),
        due_date=_parse_opt_date(due_date),
        owner_id=session.principal.user_id,
    )
    for line in [m.strip() for m in milestones.splitlines() if m.strip()][:30]:
        await pms.add_milestone(project_id=created.id, title=line[:200], actor=session.principal)
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(f"/projects/{created.id}/tasks", request=request)


@router.post("/web/pms/projects/{project_id}/tasks")
async def web_create_task(
    request: Request,
    project_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form()],
    priority: Annotated[str, Form()] = "medium",
    due_date: Annotated[str, Form()] = "",
    expected_hours: Annotated[str, Form()] = "4",
    milestone_id: Annotated[str, Form()] = "",
    view: PROJECT_VIEW = "tasks",
) -> Response:
    await pms.create_task(
        project_id=project_id,
        actor=session.principal,
        title=title,
        priority=priority,
        due_date=_parse_opt_date(due_date),
        expected_hours=_form_number(expected_hours, "4", "Expected hours"),
        milestone_id=int(milestone_id) if milestone_id.isdigit() else None,
    )
    return redirect_see_other(f"/projects/{project_id}/{view}", request=request)


@router.post("/web/pms/projects/{project_id}/milestones")
async def web_create_milestone(
    request: Request,
    project_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form(min_length=1, max_length=200)],
    due_date: Annotated[str, Form()] = "",
    view: PROJECT_VIEW = "tasks",
) -> Response:
    await pms.add_milestone(
        project_id=project_id,
        title=title,
        due_date=_parse_opt_date(due_date),
        actor=session.principal,
    )
    return redirect_see_other(f"/projects/{project_id}/{view}", request=request)


@router.post("/web/pms/tasks/{task_id}/status")
async def web_move_task(
    request: Request,
    task_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    status: TASK_STATUS,
    project_id: int,
    view: Literal[PROJECT_VIEW, "task"] = "board",
) -> Response:
    await pms.update_task(task_id, actor=session.principal, status=status)
    if view == "task":
        return redirect_see_other(f"/projects/tasks/{task_id}", request=request)
    return redirect_see_other(f"/projects/{project_id}/{view}", request=request)


@router.post("/web/pms/tasks/{task_id}/time-log")
async def web_log_task_time(
    request: Request,
    task_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    hours: Annotated[str, Form()] = "1",
    note: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    await pms.log_time(
        task_id=task_id,
        hours=_form_number(hours, "1", "Hours"),
        note=note.strip(),
        logged_date=datetime.now(local_tz()).date(),
        actor=session.principal,
    )
    return redirect_see_other(f"/projects/tasks/{task_id}", request=request)


@router.get("/projects/tasks/{task_id}")
async def task_page(
    request: Request,
    task_id: int,
    session: WebSessionDep,
    attachments: AttachmentServiceDep,
    pms: ProjectServiceDep,
    calendar: CalendarSyncDep,
) -> Response:
    task, project = await pms.get_task(task_id, session.principal)
    tasks = await pms.list_tasks(project.id, session.principal)
    by_id = {t.id: t for t in tasks}
    milestones = await pms.list_milestones(project.id, session.principal)
    trail: list[Any] = []
    parent = by_id.get(task.parent_id) if task.parent_id else None
    while parent is not None:
        trail.insert(0, parent)
        parent = by_id.get(parent.parent_id) if parent.parent_id else None
    stack = [n for b in build_task_tree(tasks, milestones) for n in b.nodes]
    node = next(n for n in _walk_nodes(stack) if n.task.id == task.id)
    meetings = await calendar.linked(session.user.id, project_id=project.id)
    return render_page(
        request,
        "task.html",
        session=session,
        active_module="pms",
        active_nav="pms_project",
        projects=await _my_projects(pms, session),
        page_title=task.title,
        task=task,
        node=node,
        trail=trail,
        selected_project=project,
        milestones=milestones,
        milestone=next((m for m in milestones if m.id == task.milestone_id), None),
        people=await pms.people(),
        meetings=[m for m in meetings if m.task_id == task.id],
        meeting_counts=Counter(m.task_id for m in meetings),
        files=await attachments.list_for([("task", task.id)]),
        time_logs=await pms.time_logs(task.id),
        today=datetime.now(local_tz()).date(),
    )


def _walk_nodes(nodes: list[Any]) -> Iterator[Any]:
    for node in nodes:
        yield node
        yield from _walk_nodes(node.children)


@router.post("/web/pms/tasks/{task_id}")
async def web_edit_task(
    request: Request,
    task_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form(min_length=1, max_length=240)],
    description: Annotated[str, Form(max_length=5000)] = "",
    priority: Annotated[Literal["low", "medium", "high", "urgent"], Form()] = "medium",
    due_date: Annotated[str, Form()] = "",
    expected_hours: Annotated[str, Form()] = "0",
    milestone_id: Annotated[str, Form()] = "",
    assignee_id: Annotated[str, Form()] = "",
    status: Annotated[TASK_STATUS | None, Form()] = None,
) -> Response:
    await pms.edit_task(
        task_id,
        actor=session.principal,
        title=title,
        description=description,
        priority=priority,
        due_date=_parse_opt_date(due_date),
        expected_hours=_form_number(expected_hours, "0", "Expected hours"),
        milestone_id=int(milestone_id) if milestone_id.isdigit() else None,
        assignee_id=int(assignee_id) if assignee_id.isdigit() else None,
    )
    if status is not None:
        await pms.update_task(task_id, actor=session.principal, status=status)
    return redirect_see_other(f"/projects/tasks/{task_id}", request=request)


@router.post("/web/pms/tasks/{task_id}/subtasks")
async def web_add_subtask(
    request: Request,
    task_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form(min_length=1, max_length=240)],
    due_date: Annotated[str, Form()] = "",
) -> Response:
    await pms.add_subtask(
        task_id, actor=session.principal, title=title, due_date=_parse_opt_date(due_date)
    )
    return redirect_see_other(f"/projects/tasks/{task_id}", request=request)


@router.post("/web/pms/milestones/{milestone_id}/done")
async def web_milestone_done(
    request: Request,
    milestone_id: int,
    session: WebStaffDep,
    pms: ProjectServiceDep,
    done: bool,
    view: PROJECT_VIEW = "tasks",
) -> Response:
    ms = await pms.set_milestone_done(milestone_id, done=done, actor=session.principal)
    return redirect_see_other(f"/projects/{ms.project_id}/{view}", request=request)


@router.get("/website/dash")
@router.get("/website/solutions")
@router.get("/website/blog")
@router.get("/website/faqs")
@router.get("/website/brand")
async def cms_page(
    request: Request,
    session: WebSessionDep,
    studio: CmsStudioDep,
) -> Response:
    tab = page_slug(request)
    solutions = await studio.list_solutions()
    faqs = await studio.list_faqs()
    blogs = await studio.list_blog_posts()
    site = await studio.get_site_settings()
    return render_page(
        request,
        "cms.html",
        session=session,
        active_module="cms",
        active_nav=f"cms_{tab}",
        page_title="Website",
        tab=tab,
        solutions=solutions,
        faqs=faqs,
        blogs=blogs,
        site=site,
    )


@router.post("/web/cms/solutions")
async def web_create_solution(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
    title: Annotated[str, Form()],
    summary: Annotated[str, Form()],
    tech_stack: Annotated[str, Form()] = "",
) -> Response:
    await studio.create_solution(
        title=title,
        slug="",
        summary=summary,
        description="",
        tech_stack=[t.strip() for t in tech_stack.split(",") if t.strip()],
    )
    return redirect_see_other("/website/solutions", request=request)


@router.post("/web/cms/faqs")
async def web_create_faq(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
    question: Annotated[str, Form()],
    answer: Annotated[str, Form()],
) -> Response:
    await studio.create_faq(question=question, answer=answer)
    return redirect_see_other("/website/faqs", request=request)


@router.post("/web/cms/blog")
async def web_create_blog(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
    title: Annotated[str, Form()],
    content: Annotated[str, Form()],
) -> Response:
    await studio.create_blog_post(
        title=title, slug="", excerpt="", content=content, tags=[], is_published=True
    )
    return redirect_see_other("/website/blog", request=request)


@router.post("/web/cms/settings")
async def web_save_cms_settings(
    request: Request,
    _session: WebAdminDep,
    studio: CmsStudioDep,
    brand_name: Annotated[str, Form()],
    tagline: Annotated[str, Form()] = "",
) -> Response:
    await studio.update_site_settings({"brand_name": brand_name, "tagline": tagline})
    return redirect_see_other("/website/brand", request=request)


@router.post("/web/cms/sync-knowledge")
async def web_sync_cms_kb(
    request: Request,
    session: WebSessionDep,
    studio: CmsStudioDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/website/solutions", request=request)
    await studio.sync_knowledge_now()
    return redirect_see_other("/website/solutions", request=request)


@router.get("/google/dash")
async def google_dash(
    request: Request,
    session: WebSessionDep,
    calendar: CalendarSyncDep,
    oauth: GoogleOAuthDep,
    drive: GoogleDriveDep,
    gmail: GmailDep,
) -> Response:
    uid = session.user.id
    connected = bool((await oauth.get_status()).refresh_token_encrypted)
    sync = await calendar.status(uid, sync_if_new=connected)
    emails: list[Any] = []
    files: list[Any] = []
    mail_error = files_error = ""
    if connected:
        # One after the other: both use this request's single database session.
        try:
            emails = await gmail.list_recent(limit=5)
        except AppError as exc:
            mail_error = exc.message
        try:
            files = await drive.list_recent(limit=5)
        except AppError as exc:
            files_error = exc.message
    return render_page(
        request,
        "google_dash.html",
        session=session,
        active_module="google",
        active_nav="google_dash",
        page_title="Google",
        connected=connected,
        sync=sync,
        sync_minutes=CALENDAR_SYNC_MINUTES,
        meetings=await calendar.agenda(uid, limit=5),
        emails=emails,
        files=files,
        mail_error=mail_error,
        files_error=files_error,
    )


@router.get("/google/mail")
@router.get("/google/files")
async def google_page(
    request: Request,
    session: WebSessionDep,
    oauth: GoogleOAuthDep,
    drive: GoogleDriveDep,
    gmail: GmailDep,
    q: str = "",
    kind: str = "",
) -> Response:
    """The signed-in person's own Gmail and Drive, read live from Google."""
    tab = page_slug(request)
    acct = await oauth.get_status()
    connected = bool(acct.refresh_token_encrypted)
    emails: list[Any] = []
    files: list[Any] = []
    state, message = "ok", ""
    if not connected:
        state, message = "off", "Google is not connected."
    elif tab == "mail" and not await gmail.has_scope(GMAIL_READ_SCOPE):
        state, message = "off", "Gmail permission is missing."
    else:
        try:
            if tab == "mail":
                emails = await gmail.list_recent(query=q, limit=25)
            else:
                files = await drive.list_recent(query=q, kind=kind)
        except AppError as exc:
            state, message = "off", exc.message
    return render_page(
        request,
        "google.html",
        session=session,
        active_module="google",
        active_nav=f"google_{tab}",
        page_title="Mail" if tab == "mail" else "Drive & Sheets",
        tab=tab,
        connected=connected,
        email=acct.email,
        can_list=await gmail.has_scope(DRIVE_LIST_SCOPE),
        state=state,
        message=message,
        emails=emails,
        files=files,
        q=q,
        kind=kind,
    )


@router.post("/web/google/email")
async def web_send_email(
    request: Request,
    _session: WebStaffDep,
    mailer: EmailSenderDep,
    to: Annotated[str, Form()],
    subject: Annotated[str, Form()],
    body: Annotated[str, Form()],
) -> Response:
    await mailer.send_email(
        OutgoingEmail(
            to=[a for a in to.replace(";", ",").split(",") if a.strip()], subject=subject, text=body
        )
    )
    return redirect_see_other("/google/mail", request=request)


@router.post("/web/crm/payments/{milestone_id}/email")
async def web_email_invoice(
    request: Request,
    milestone_id: int,
    session: WebStaffDep,
    billing: BillingServiceDep,
    studio: CmsStudioDep,
    mailer: EmailSenderDep,
    next: str = "",
) -> Response:
    """Email the invoice (HTML body + .html attachment) to the customer via the app mail port."""
    ms, opp, cust = await billing.get_payment(milestone_id)
    if not cust.email:
        raise ValidationError(f"{cust.name} has no email address.", code="crm.no_email")
    site = await studio.get_site_settings()
    html = templates.get_template("invoice.html").render(
        request=request,
        session=session,
        page_title=f"Invoice {ms.invoice_number or ms.id}",
        ms=ms,
        opp=opp,
        cust=cust,
        site=site,
        issued=datetime.now(local_tz()).date(),
        for_email=True,
    )
    number = ms.invoice_number or f"INV-{ms.id}"
    await mailer.send_email(
        OutgoingEmail(
            to=[cust.email],
            subject=f"Invoice {number} from {site.brand_name}",
            text=(
                f"Hi {cust.name},\n\nPlease find invoice {number} for {opp.title}: "
                f"{_fmt_currency(ms.amount, ms.currency)}.\n\nThank you!"
            ),
            html=html,
            attachments=[EmailAttachment(f"{number}.html", html.encode(), "text/html")],
        )
    )
    if ms.status == "pending":
        await billing.mark_invoiced(ms.id)
    return redirect_see_other(next or "/sales/payments", request=request)


@router.get("/web/settings/google/finish")
async def google_oauth_callback(
    request: Request,
    _session: WebAdminDep,
    oauth: BusinessGoogleOAuthDep,
    code: str = "",
    state: str = "",
) -> Response:
    if code and state:
        await oauth.handle_callback(code=code, state=state)
    return redirect_see_other("/settings/team", request=request)


@router.post("/web/google/sheets")
async def web_create_sheet(
    request: Request,
    _session: WebStaffDep,
    sheets: GoogleSheetsDep,
    title: Annotated[str, Form()],
    headers: Annotated[str, Form()] = "",
) -> Response:
    await sheets.create_spreadsheet(
        title=title,
        sheet_names=["Sheet1"],
        headers=[h.strip() for h in headers.split(",") if h.strip()] or None,
    )
    return redirect_see_other("/google/files", request=request)


@router.post("/web/google/sheets/append")
async def web_append_sheet(
    request: Request,
    _session: WebStaffDep,
    sheets: GoogleSheetsDep,
    spreadsheet_id: Annotated[str, Form()],
    row_values: Annotated[str, Form()],
) -> Response:
    row = [v.strip() for v in row_values.split(",")]
    await sheets.append_rows(spreadsheet_id=spreadsheet_id, range_name="Sheet1!A1", rows=[row])
    return redirect_see_other("/google/files", request=request)
