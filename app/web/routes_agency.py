"""SSR & HTMX routes for CRM Customers, PMS Timeline/Kanban, CMS, Creative Studio, and Google."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request, Response

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep
from app.modules.cms.dependencies import CmsStudioDep
from app.modules.creative_studio.service_router import StudioDep
from app.modules.crm.dependencies import (
    CrmAnalyticsDep,
    CustomerServiceDep,
    MeetingServiceDep,
    OpportunityServiceDep,
)
from app.modules.google_workspace.dependencies import (
    GoogleCalendarDep,
    GoogleDriveDep,
    GoogleOAuthDep,
    GoogleSheetsDep,
)
from app.modules.pms.dependencies import ProjectServiceDep
from app.shared.schemas import PageParams
from app.web.deps import WebSessionDep, redirect_see_other, render_page
from app.web.routes_auth import enrich_crm_summary

router = APIRouter()


def _parse_local_dt(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.strip())
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _parse_opt_date(raw: str) -> date | None:
    clean = raw.strip()
    return date.fromisoformat(clean) if clean else None


def _build_pms_timeline(tasks: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    today = date.today()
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


@router.get("/crm")
async def crm_page(
    request: Request,
    session: WebSessionDep,
    customers: CustomerServiceDep,
    opps: OpportunityServiceDep,
    meetings: MeetingServiceDep,
    analytics: CrmAnalyticsDep,
    tab: str = "overview",
    q: str = "",
    stage: str = "",
) -> Response:
    cust_page = await customers.list_customers(query=q, params=PageParams(page=1, page_size=50))
    cust_items = [c for c in cust_page.items if not stage or c.lifecycle_stage == stage]
    opp_page = await opps.list_opportunities(params=PageParams(page=1, page_size=50))
    meet_page = await meetings.list_meetings(params=PageParams(page=1, page_size=50))
    summary = enrich_crm_summary(await analytics.get_summary())
    return render_page(
        request,
        "crm.html",
        session=session,
        active_module="crm",
        active_nav=f"crm_{tab}",
        page_title="CRM Pipeline",
        tab=tab,
        q=q,
        stage=stage,
        customers=cust_items,
        opportunities=opp_page.items,
        meetings=meet_page.items,
        analytics=summary,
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
    return redirect_see_other("/crm?tab=customers", request=request)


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
    return redirect_see_other("/crm?tab=customers", request=request)


@router.post("/web/crm/opportunities")
async def web_create_opportunity(
    request: Request,
    session: WebSessionDep,
    opps: OpportunityServiceDep,
    cache: CacheDep,
    customer_name: Annotated[str, Form()],
    title: Annotated[str, Form()],
    email: Annotated[str, Form()] = "",
    estimated_value: Annotated[str, Form()] = "0",
) -> Response:
    await opps.create_lead_and_opportunity(
        customer_name=customer_name,
        title=title,
        email=email,
        estimated_value=Decimal(estimated_value or "0"),
        assigned_to_id=session.principal.user_id,
        source="manual",
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other("/crm?tab=opportunities", request=request)


@router.post("/web/crm/opportunities/{opp_id}/status")
async def web_update_opportunity_status(
    request: Request,
    opp_id: int,
    session: WebSessionDep,
    opps: OpportunityServiceDep,
    cache: CacheDep,
    status: Annotated[str, Form()],
) -> Response:
    await opps.set_status(opp_id=opp_id, new_status=status, actor_id=session.principal.user_id)
    await safe_bump_namespace_version(cache, "crm")
    return redirect_see_other("/crm?tab=opportunities", request=request)


@router.post("/web/crm/meetings")
async def web_schedule_meeting(
    request: Request,
    session: WebSessionDep,
    meetings: MeetingServiceDep,
    cache: CacheDep,
    title: Annotated[str, Form()],
    start_at: Annotated[str, Form()],
    end_at: Annotated[str, Form()],
    attendees: Annotated[str, Form()] = "",
) -> Response:
    await meetings.schedule_meeting(
        title=title,
        start_at=_parse_local_dt(start_at),
        end_at=_parse_local_dt(end_at),
        attendees=[a.strip() for a in attendees.split(",") if a.strip()],
        organizer_id=session.principal.user_id,
        sync_to_google=True,
        with_google_meet=True,
    )
    await safe_bump_namespace_version(cache, "crm", "portal")
    return redirect_see_other("/crm?tab=meetings", request=request)


@router.get("/pms")
async def pms_page(
    request: Request,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    customers_svc: CustomerServiceDep,
    project_id: int | None = None,
    view: str = "timeline",
) -> Response:
    proj_page = await pms.list_projects(
        actor=session.principal, params=PageParams(page=1, page_size=50)
    )
    projects = list(proj_page.items)
    selected = (
        next((p for p in projects if p.id == project_id), None)
        if project_id is not None
        else (projects[0] if projects else None)
    )
    cust_page = await customers_svc.list_customers(
        query="", params=PageParams(page=1, page_size=50)
    )
    linked_customer = (
        next((c for c in cust_page.items if c.id == selected.customer_id), None)
        if selected is not None and selected.customer_id is not None
        else None
    )

    board: dict[str, list[Any]] = {col: [] for col in pms.BOARD_COLUMNS}
    milestones: list[Any] = []
    timeline_days: list[dict[str, Any]] = []
    timeline_rows: list[dict[str, Any]] = []
    if selected is not None:
        board = await pms.get_board(selected.id, session.principal)
        milestones = await pms.list_milestones(selected.id, session.principal)
        all_tasks = await pms.list_tasks(selected.id, session.principal)
        timeline_days, timeline_rows = _build_pms_timeline(all_tasks)

    return render_page(
        request,
        "pms.html",
        session=session,
        active_module="pms",
        active_nav="pms",
        page_title="Projects (PMS)",
        projects=projects,
        selected_project=selected,
        linked_customer=linked_customer,
        customers=cust_page.items,
        board=board,
        milestones=milestones,
        timeline_days=timeline_days,
        timeline_rows=timeline_rows,
        view=view,
    )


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
    start_date: Annotated[str, Form()] = "",
    due_date: Annotated[str, Form()] = "",
) -> Response:
    created = await pms.create_project(
        name=name,
        description=description,
        health=health,
        customer_id=int(customer_id) if customer_id.strip() else None,
        budget=Decimal(budget or "0"),
        start_date=_parse_opt_date(start_date),
        due_date=_parse_opt_date(due_date),
        owner_id=session.principal.user_id,
    )
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(f"/pms?project_id={created.id}", request=request)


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
    view: str = "timeline",
) -> Response:
    await pms.create_task(
        project_id=project_id,
        actor=session.principal,
        title=title,
        priority=priority,
        due_date=_parse_opt_date(due_date),
        expected_hours=Decimal(expected_hours or "4"),
    )
    return redirect_see_other(f"/pms?project_id={project_id}&view={view}", request=request)


@router.post("/web/pms/projects/{project_id}/milestones")
async def web_create_milestone(
    request: Request,
    project_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    title: Annotated[str, Form()],
    due_date: Annotated[str, Form()] = "",
) -> Response:
    await pms.add_milestone(
        project_id=project_id,
        title=title,
        due_date=_parse_opt_date(due_date),
        actor=session.principal,
    )
    return redirect_see_other(f"/pms?project_id={project_id}&view=milestones", request=request)


@router.post("/web/pms/tasks/{task_id}/status")
async def web_move_task(
    request: Request,
    task_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    status: str,
    project_id: int,
    view: str = "board",
) -> Response:
    await pms.update_task(task_id, actor=session.principal, status=status)
    return redirect_see_other(f"/pms?project_id={project_id}&view={view}", request=request)


@router.post("/web/pms/tasks/{task_id}/time-log")
async def web_log_task_time(
    request: Request,
    task_id: int,
    project_id: int,
    session: WebSessionDep,
    pms: ProjectServiceDep,
    hours: Annotated[str, Form()] = "1",
) -> Response:
    await pms.log_time(
        task_id=task_id,
        hours=Decimal(hours or "1"),
        note="Logged via web UI",
        logged_date=date.today(),
        actor=session.principal,
    )
    return redirect_see_other(f"/pms?project_id={project_id}&view=milestones", request=request)


@router.get("/cms")
async def cms_page(
    request: Request,
    session: WebSessionDep,
    studio: CmsStudioDep,
    tab: str = "solutions",
) -> Response:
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
        page_title="CMS & Knowledge",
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
    return redirect_see_other("/cms?tab=solutions", request=request)


@router.post("/web/cms/faqs")
async def web_create_faq(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
    question: Annotated[str, Form()],
    answer: Annotated[str, Form()],
) -> Response:
    await studio.create_faq(question=question, answer=answer)
    return redirect_see_other("/cms?tab=faqs", request=request)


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
    return redirect_see_other("/cms?tab=blog", request=request)


@router.post("/web/cms/settings")
async def web_save_cms_settings(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
    brand_name: Annotated[str, Form()],
    tagline: Annotated[str, Form()] = "",
) -> Response:
    await studio.update_site_settings({"brand_name": brand_name, "tagline": tagline})
    return redirect_see_other("/cms?tab=settings", request=request)


@router.post("/web/cms/sync-knowledge")
async def web_sync_cms_kb(
    request: Request,
    _session: WebSessionDep,
    studio: CmsStudioDep,
) -> Response:
    await studio.sync_knowledge_now()
    return redirect_see_other("/cms?tab=solutions", request=request)


@router.get("/studio")
async def studio_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    tab: str = "everything",
) -> Response:
    ideas = await studio.list_ideas()
    assets = await studio.list_assets()
    skills = await studio.list_skills()
    return render_page(
        request,
        "studio.html",
        session=session,
        active_module="studio",
        active_nav="studio",
        page_title="Creative Studio",
        tab=tab,
        ideas=ideas,
        assets=assets,
        skills=skills,
    )


@router.post("/web/studio/ideas")
async def web_create_idea(
    request: Request,
    _session: WebSessionDep,
    studio: StudioDep,
    title: Annotated[str, Form()],
    angle: Annotated[str, Form()] = "",
) -> Response:
    await studio.create_idea(title=title, angle=angle)
    return redirect_see_other("/studio", request=request)


@router.post("/web/studio/assets/create")
async def web_create_asset(
    request: Request,
    _session: WebSessionDep,
    studio: StudioDep,
    title: Annotated[str, Form()],
    kind: Annotated[str, Form()] = "video",
    fmt: Annotated[str, Form()] = "portrait",
    script: Annotated[str, Form()] = "",
) -> Response:
    script_payload = {"hook": script.strip() or title.strip(), "scenes": []}
    await studio.create_asset(title=title, kind=kind, fmt=fmt, script=script_payload)
    return redirect_see_other("/studio", request=request)


@router.post("/web/studio/ideas/{idea_id}/approve")
async def web_approve_idea(
    request: Request,
    idea_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
    kind: Annotated[str, Form()] = "video",
    fmt: Annotated[str, Form()] = "1080x1920",
) -> Response:
    await studio.approve_idea_to_asset(idea_id=idea_id, kind=kind, fmt=fmt)
    return redirect_see_other("/studio", request=request)


@router.post("/web/studio/assets/{asset_id}/review")
async def web_review_asset(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
    decision: str,
) -> Response:
    await studio.review_asset(asset_id=asset_id, decision=decision)
    return redirect_see_other("/studio", request=request)


@router.get("/google")
async def google_page(
    request: Request,
    session: WebSessionDep,
    oauth: GoogleOAuthDep,
    drive: GoogleDriveDep,
) -> Response:
    acct = await oauth.get_status()
    files = await drive.list_indexed_files()
    return render_page(
        request,
        "google.html",
        session=session,
        active_module="google",
        active_nav="google",
        page_title="Google Workspace",
        gstatus={
            "is_connected": bool(acct.refresh_token_encrypted),
            "email": acct.email,
            "calendar_id": acct.calendar_id,
        },
        files=files,
    )


@router.get("/google/callback")
async def google_oauth_callback(
    request: Request,
    _session: WebSessionDep,
    oauth: GoogleOAuthDep,
    code: str = "",
    state: str = "",
) -> Response:
    if code and state:
        await oauth.handle_callback(code=code, state=state)
    return redirect_see_other("/settings", request=request)


@router.post("/web/google/sheets")
async def web_create_sheet(
    request: Request,
    _session: WebSessionDep,
    sheets: GoogleSheetsDep,
    title: Annotated[str, Form()],
    headers: Annotated[str, Form()] = "",
) -> Response:
    await sheets.create_spreadsheet(
        title=title,
        sheet_names=["Sheet1"],
        headers=[h.strip() for h in headers.split(",") if h.strip()] or None,
    )
    return redirect_see_other("/google", request=request)


@router.post("/web/google/sheets/append")
async def web_append_sheet(
    request: Request,
    _session: WebSessionDep,
    sheets: GoogleSheetsDep,
    spreadsheet_id: Annotated[str, Form()],
    row_values: Annotated[str, Form()],
) -> Response:
    row = [v.strip() for v in row_values.split(",")]
    await sheets.append_rows(spreadsheet_id=spreadsheet_id, range_name="Sheet1!A1", rows=[row])
    return redirect_see_other("/google", request=request)


@router.post("/web/google/meetings")
async def web_create_google_meeting(
    request: Request,
    _session: WebSessionDep,
    calendar: GoogleCalendarDep,
    title: Annotated[str, Form()],
    start_at: Annotated[str, Form()],
    end_at: Annotated[str, Form()],
    attendees: Annotated[str, Form()] = "",
) -> Response:
    await calendar.create_meeting_event(
        title=title,
        description="",
        start_at=_parse_local_dt(start_at),
        end_at=_parse_local_dt(end_at),
        attendees=[a.strip() for a in attendees.split(",") if a.strip()],
        with_google_meet=True,
    )
    return redirect_see_other("/google", request=request)
