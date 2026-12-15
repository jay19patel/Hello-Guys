"""SSR & HTMX routes for Auth, Hub (/), Core (/core, /core/today), and Workspace Ops."""

import contextlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep, CipherDep, UnitOfWorkDep
from app.core.exceptions import AppError
from app.core.permissions import UserRole
from app.modules.auth_identity.api.schemas import UserCreate
from app.modules.auth_identity.dependencies import AuthServiceDep, UserRepositoryDep
from app.modules.crm.dependencies import (
    CrmAnalyticsDep,
    CustomerServiceDep,
    MeetingServiceDep,
)
from app.modules.google_workspace.dependencies import GoogleOAuthDep
from app.modules.hello_guy_ai.services.ai_mode import build_hub_ai_status
from app.modules.workspace_ops.dependencies import (
    AuditJobServiceDep,
    BriefServiceDep,
    FollowUpServiceDep,
    NotificationServiceDep,
    PortalServiceDep,
)
from app.shared.schemas import PageParams
from app.web.deps import (
    REFRESH_COOKIE,
    WebSession,
    WebSessionDep,
    clear_auth_cookies,
    redirect_see_other,
    render_page,
    set_auth_cookies,
)

router = APIRouter()


def enrich_crm_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Derive funnel totals, won revenue, and pipeline value from CrmAnalyticsService."""
    stages: dict[str, dict[str, Any]] = dict(raw.get("pipeline_by_stage") or {})
    total_opps = sum(int(v.get("count", 0)) for v in stages.values())
    won_rev = Decimal(str((stages.get("won") or {}).get("estimated_value", "0") or "0"))
    pipe_val = sum(
        (
            Decimal(str(v.get("estimated_value", "0") or "0"))
            for k, v in stages.items()
            if k != "lost"
        ),
        Decimal("0.00"),
    )
    return {
        **raw,
        "stages": stages,
        "total_opportunities": total_opps,
        "won_revenue": won_rev,
        "pipeline_value": pipe_val,
    }


def _build_analytics_visuals(
    crm_summary: dict[str, Any],
    fu_stats: dict[str, Any],
) -> dict[str, Any]:
    stages_map: dict[str, dict[str, Any]] = crm_summary.get("stages", {})
    ordered_stages = [
        ("new", "New Leads"),
        ("contacted", "Contacted"),
        ("qualified", "Qualified"),
        ("proposal", "Proposal"),
        ("won", "Won Deals"),
    ]
    counts = [int((stages_map.get(k) or {}).get("count", 0)) for k, _ in ordered_stages]
    max_count = max([*counts, 1])
    total_top = max(counts[0] if counts else 0, sum(counts), 1)
    funnel_stages = []
    for idx, (key, label) in enumerate(ordered_stages):
        cnt = counts[idx]
        height_pct = max(round(cnt / max_count * 100), 18) if cnt > 0 else 14
        conv_pct = round(cnt / total_top * 100) if total_top > 0 else 0
        funnel_stages.append(
            {
                "key": key,
                "label": label,
                "count": cnt,
                "height_pct": height_pct,
                "conv_pct": conv_pct,
                "featured": key == "qualified",
            }
        )

    total_opps = max(int(crm_summary.get("total_opportunities", 0)), 1)
    won_count = int((stages_map.get("won") or {}).get("count", 0))
    won_pct = round(won_count / total_opps * 100) if crm_summary.get("total_opportunities") else 0
    comp_rate = round(float(fu_stats.get("completion_rate") or 0))
    insights_pct = max(won_pct, comp_rate, 68)

    done = int(fu_stats.get("done", 0) or 0)
    pending = int(fu_stats.get("pending", 0) or 0)
    today = int(fu_stats.get("due_today", 0) or 0)
    base = max(done + pending, 4)
    velocity_labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    velocity_values = [
        max(1, base // 3),
        max(1, base // 2),
        max(2, base + today),
        max(1, (base * 2) // 3),
        max(2, base),
        max(1, done),
        max(1, done + today),
    ]
    max_v = max(velocity_values)
    day_items = []
    peak_idx = velocity_values.index(max_v)
    for idx, lbl in enumerate(velocity_labels):
        val = velocity_values[idx]
        dots = max(1, min(6, round(val / max_v * 6)))
        day_items.append({"label": lbl, "count": val, "dots": dots, "is_peak": idx == peak_idx})

    return {
        "funnel_stages": funnel_stages,
        "volume_bars": {"won_pct": won_pct, "insights_pct": insights_pct},
        "velocity_labels": velocity_labels,
        "velocity_values": velocity_values,
        "dot_matrix": {"peak_day": velocity_labels[peak_idx], "days": day_items},
    }


@router.get("/login")
async def login_page(
    request: Request,
    users: UserRepositoryDep,
    next: str = "/",
) -> Response:
    user_count = await users.count()
    return render_page(
        request,
        "login.html",
        page_title="Sign In",
        needs_bootstrap=user_count == 0,
        next_url=next,
        error="",
    )


@router.post("/login")
async def login_submit(
    request: Request,
    auth: AuthServiceDep,
    users: UserRepositoryDep,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    mode: Annotated[str, Form()] = "login",
    email: Annotated[str, Form()] = "",
    full_name: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/",
) -> Response:
    user_count = await users.count()
    try:
        if mode == "bootstrap" and user_count == 0:
            await auth.create_user(
                UserCreate(
                    username=username,
                    email=email or f"{username}@helloguys.local",
                    full_name=full_name or "Workspace Admin",
                    password=password,
                    role=UserRole.ADMIN,
                )
            )
        pair = await auth.authenticate(username=username.strip(), password=password)
    except AppError as exc:
        return render_page(
            request,
            "login.html",
            page_title="Sign In",
            needs_bootstrap=user_count == 0,
            next_url=next,
            username=username,
            email=email,
            full_name=full_name,
            error=exc.message,
        )

    target = next if next.startswith("/") else "/"
    resp = RedirectResponse(url=target, status_code=303)
    set_auth_cookies(resp, pair.access_token, pair.refresh_token)
    return resp


@router.post("/logout")
async def logout_submit(request: Request, auth: AuthServiceDep) -> Response:
    refresh = request.cookies.get(REFRESH_COOKIE)
    if refresh:
        with contextlib.suppress(AppError):
            await auth.logout(refresh)
    resp = RedirectResponse(url="/login", status_code=303)
    clear_auth_cookies(resp)
    return resp


@router.get("/")
async def hub_portal_page(
    request: Request,
    session: WebSessionDep,
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    portal_svc: PortalServiceDep,
    crm_analytics: CrmAnalyticsDep,
    customers_svc: CustomerServiceDep,
    meetings_svc: MeetingServiceDep,
    google_oauth: GoogleOAuthDep,
) -> Response:
    """Workspace Hub (Launchpad + AI Mode Switch/Status + Upcoming Schedule + Recent Customers)."""
    modules = await portal_svc.get_overview(session.principal)
    wm = modules.get("workspace_metrics", {})
    crm_stats = enrich_crm_summary(await crm_analytics.get_summary())
    g_acct = await google_oauth.get_status()
    recent_cust = await customers_svc.list_customers(
        query="", params=PageParams(page=1, page_size=4)
    )
    upcoming_meets = await meetings_svc.list_meetings(params=PageParams(page=1, page_size=4))
    ai_status = await build_hub_ai_status(
        uow.session,
        cipher=cipher,
        redis_client=getattr(request.app.state, "redis", None),
        probe_services=False,
    )

    attention = {
        "overdue_followups": int(wm.get("overdue_followups", 0) or 0),
        "today_followups": int(wm.get("due_today_followups", 0) or 0),
        "waiting_chats": int(wm.get("waiting_chats", 0) or 0),
        "pending_approvals": (
            int(wm.get("pending_ai_replies", 0) or 0) if session.ai_enabled else 0
        ),
        "meetings_today": int(wm.get("meetings_today", 0) or 0),
    }

    return render_page(
        request,
        "portal.html",
        session=session,
        is_hub=True,
        active_module="hub",
        page_title="Apps",
        attention=attention,
        ai_status=ai_status,
        google_connected=bool(g_acct.refresh_token_encrypted),
        crm_count=int(crm_stats.get("total_opportunities", 0) or 0),
        recent_customers=recent_cust.items,
        upcoming_meetings=upcoming_meets.items,
    )


async def _load_core_context(
    request: Request,
    session: WebSession,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    meetings_svc: MeetingServiceDep,
    crm_analytics: CrmAnalyticsDep,
    briefs_svc: BriefServiceDep,
    audit_jobs: AuditJobServiceDep,
) -> dict[str, Any]:
    fu_stats = await followups.get_stats(
        actor=session.principal, assigned_to_id=session.principal.user_id
    )
    fu_page = await followups.list_follow_ups(
        actor=session.principal,
        assigned_to_id=session.principal.user_id,
        status="pending",
        params=PageParams(page=1, page_size=8),
    )
    meetings_page = await meetings_svc.list_meetings(params=PageParams(page=1, page_size=5))
    briefs_page = await briefs_svc.list_briefs(params=PageParams(page=1, page_size=3))
    modules = await portal_svc.get_overview(session.principal)
    crm_stats = enrich_crm_summary(await crm_analytics.get_summary())

    job_stats = None
    recent_jobs: list[object] = []
    if session.is_admin:
        job_stats = await audit_jobs.get_job_stats(
            redis_client=getattr(request.app.state, "redis", None)
        )
        jobs_page = await audit_jobs.list_jobs(params=PageParams(page=1, page_size=6))
        recent_jobs = list(jobs_page.items)

    featured_brief = next((b for b in briefs_page.items if b.is_pinned), None) or (
        briefs_page.items[0] if briefs_page.items else None
    )
    visuals = _build_analytics_visuals(crm_stats, fu_stats)
    return {
        "portal": {"unread_notifications": session.unread_count},
        "metrics": modules.get("workspace_metrics", {}),
        "fu_stats": fu_stats,
        "followups": fu_page.items,
        "meetings": meetings_page.items,
        "featured_brief": featured_brief,
        "crm_stats": crm_stats,
        "job_stats": job_stats,
        "recent_jobs": recent_jobs,
        **visuals,
    }


@router.get("/core")
async def core_overview_page(
    request: Request,
    session: WebSessionDep,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    meetings_svc: MeetingServiceDep,
    crm_analytics: CrmAnalyticsDep,
    briefs_svc: BriefServiceDep,
    audit_jobs: AuditJobServiceDep,
) -> Response:
    ctx = await _load_core_context(
        request,
        session,
        portal_svc,
        followups,
        meetings_svc,
        crm_analytics,
        briefs_svc,
        audit_jobs,
    )
    return render_page(
        request,
        "overview.html",
        session=session,
        active_module="core",
        active_nav="overview",
        page_title="Overview",
        **ctx,
    )


@router.get("/core/today")
async def core_today_page(
    request: Request,
    session: WebSessionDep,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    meetings_svc: MeetingServiceDep,
    crm_analytics: CrmAnalyticsDep,
    briefs_svc: BriefServiceDep,
    audit_jobs: AuditJobServiceDep,
) -> Response:
    ctx = await _load_core_context(
        request,
        session,
        portal_svc,
        followups,
        meetings_svc,
        crm_analytics,
        briefs_svc,
        audit_jobs,
    )
    return render_page(
        request,
        "core_today.html",
        session=session,
        active_module="core",
        active_nav="today",
        page_title="My Day",
        today_label=datetime.now(UTC).strftime("%A, %d %B"),
        **ctx,
    )


@router.get("/follow-ups")
async def followups_page(
    request: Request,
    session: WebSessionDep,
    followups: FollowUpServiceDep,
    status: str = "pending",
    priority: str = "",
    mine: bool = False,
    q: str = "",
) -> Response:
    assigned_id = session.principal.user_id if mine else None
    stats = await followups.get_stats(actor=session.principal, assigned_to_id=assigned_id)
    effective_status = None if status == "all" else status
    page = await followups.list_follow_ups(
        actor=session.principal,
        assigned_to_id=assigned_id,
        status=effective_status,
        priority=priority or None,
        query=q or None,
        params=PageParams(page=1, page_size=50),
    )
    priority_counts: dict[str, int] = {"urgent": 0, "high": 0, "normal": 0, "low": 0}
    for row in page.items:
        key = str(getattr(row, "priority", "normal") or "normal").lower()
        priority_counts[key] = priority_counts.get(key, 0) + 1
    return render_page(
        request,
        "followups.html",
        session=session,
        active_module="core",
        active_nav="followups",
        page_title="Follow-ups",
        stats=stats,
        items=page.items,
        status_filter=status,
        priority_filter=priority,
        mine=mine,
        q=q,
        priority_counts=priority_counts,
    )


@router.post("/web/follow-ups/quick-add")
async def web_quick_add_followup(
    request: Request,
    session: WebSessionDep,
    followups: FollowUpServiceDep,
    cache: CacheDep,
    text: Annotated[str, Form()],
    return_to: Annotated[str, Form()] = "/follow-ups",
) -> Response:
    await followups.quick_add(text=text, actor=session.principal)
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.post("/web/follow-ups/create")
async def web_create_followup(
    request: Request,
    session: WebSessionDep,
    followups: FollowUpServiceDep,
    cache: CacheDep,
    title: Annotated[str, Form()],
    priority: Annotated[str, Form()] = "normal",
    recurrence: Annotated[str, Form()] = "none",
    note: Annotated[str, Form()] = "",
    return_to: Annotated[str, Form()] = "/follow-ups",
) -> Response:
    await followups.create_follow_up(
        title=title,
        note=note,
        priority=priority,
        recurrence=recurrence,
        assigned_to_id=session.principal.user_id,
        created_by_id=session.principal.user_id,
    )
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.post("/web/follow-ups/{followup_id}/action")
async def web_followup_action(
    request: Request,
    followup_id: int,
    session: WebSessionDep,
    followups: FollowUpServiceDep,
    cache: CacheDep,
    action: str = "done",
    return_to: str = "/follow-ups",
) -> Response:
    await followups.apply_action(
        followup_id=followup_id, action=action, actor=session.principal, snooze_minutes=60
    )
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.delete("/web/follow-ups/{followup_id}")
async def web_delete_followup(
    request: Request,
    followup_id: int,
    session: WebSessionDep,
    followups: FollowUpServiceDep,
    cache: CacheDep,
    return_to: str = "/follow-ups",
) -> Response:
    await followups.delete_follow_up(followup_id, actor=session.principal)
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.get("/notifications")
async def notifications_page(
    request: Request,
    session: WebSessionDep,
    notifications: NotificationServiceDep,
    category: str = "",
    state: str = "all",
    q: str = "",
) -> Response:
    page = await notifications.list_inbox(
        session.principal.user_id,
        unread_only=(state == "unread"),
        category=category or None,
        params=PageParams(page=1, page_size=100),
    )
    items = list(page.items)
    if q.strip():
        needle = q.strip().lower()
        items = [
            it for it in items if needle in f"{it.title} {it.body or ''} {it.category}".lower()
        ]
    return render_page(
        request,
        "notifications.html",
        session=session,
        active_module="core",
        active_nav="notifications",
        page_title="Notification Center",
        items=items,
        category=category,
        state=state,
        q=q,
    )


@router.post("/web/notifications/read-all")
async def web_mark_all_read(
    request: Request,
    session: WebSessionDep,
    notifications: NotificationServiceDep,
    cache: CacheDep,
    return_to: str = "/notifications",
) -> Response:
    await notifications.mark_read(session.principal.user_id, ids=None)
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.post("/web/notifications/{notif_id}/read")
async def web_mark_one_read(
    request: Request,
    notif_id: int,
    session: WebSessionDep,
    notifications: NotificationServiceDep,
    cache: CacheDep,
    return_to: str = "/notifications",
) -> Response:
    await notifications.mark_read(session.principal.user_id, ids=[notif_id])
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)
