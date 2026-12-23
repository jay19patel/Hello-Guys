"""SSR & HTMX routes for Auth, Hub (/), Core (/core, /core/today), and Workspace Ops."""

import contextlib
import hmac
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

import structlog
from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep, CipherDep, UnitOfWorkDep
from app.core.exceptions import AppError
from app.core.rate_limit import RateLimiter
from app.modules.auth_identity.dependencies import AuthServiceDep
from app.modules.auth_identity.services.auth_service import GoogleIdentity
from app.modules.channels.models.channel_models import ChannelAccount
from app.modules.cms.dependencies import CmsStudioDep
from app.modules.crm.dependencies import (
    BillingServiceDep,
    CalendarSyncDep,
    CrmAnalyticsDep,
    CustomerServiceDep,
)
from app.modules.crm.models.crm_models import Service
from app.modules.google_workspace.dependencies import GoogleOAuthDep
from app.modules.google_workspace.exceptions import GoogleOAuthError
from app.modules.google_workspace.services.oauth_service import GOOGLE_PERMISSIONS, Purpose
from app.modules.hello_guy_ai.services.ai_mode import build_hub_ai_status
from app.modules.workspace_ops.dependencies import (
    AuditJobServiceDep,
    BriefServiceDep,
    FollowUpServiceDep,
    NotificationServiceDep,
    PortalServiceDep,
)
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.schemas import PageParams
from app.web.deps import (
    REFRESH_COOKIE,
    WebSession,
    WebSessionDep,
    clear_auth_cookies,
    external_base_url,
    is_https,
    redirect_see_other,
    render_page,
    safe_next,
    set_auth_cookies,
)

logger = structlog.get_logger(__name__)
router = APIRouter()

OAUTH_STATE_COOKIE = "hg_oauth_state"
_web_login_limiter = RateLimiter(scope="auth_login", max_requests=20, window_seconds=60)


def enrich_crm_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Derive funnel totals, won revenue, and pipeline value from CrmAnalyticsService."""
    stages: dict[str, dict[str, Any]] = dict(raw.get("pipeline_by_stage") or {})
    total_opps = sum(int(v.get("count", 0)) for v in stages.values())
    won_rev = Decimal(str((stages.get("won") or {}).get("estimated_value", "0") or "0"))
    # Open pipeline = deals still in play; won money is shown separately as won revenue.
    open_stages = {k: v for k, v in stages.items() if k not in ("won", "lost")}
    pipe_val = sum(
        (Decimal(str(v.get("estimated_value", "0") or "0")) for v in open_stages.values()),
        Decimal("0.00"),
    )
    return {
        **raw,
        "stages": stages,
        "total_opportunities": total_opps,
        "open_opportunities": sum(int(v.get("count", 0)) for v in open_stages.values()),
        "won_revenue": won_rev,
        "pipeline_value": pipe_val,
    }


def _build_analytics_visuals(
    crm_summary: dict[str, Any],
    fu_stats: dict[str, Any],
) -> dict[str, Any]:
    stages_map: dict[str, dict[str, Any]] = crm_summary.get("stages", {})
    ordered_stages = [
        ("new", "New"),
        ("contacted", "In talks"),
        ("qualified", "Interested"),
        ("proposal", "Quote sent"),
        ("won", "Won"),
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
async def login_page(request: Request, oauth: GoogleOAuthDep, next: str = "/") -> Response:
    return await _render_login(request, oauth, next_url=next)


async def _render_login(
    request: Request, oauth: GoogleOAuthDep, *, next_url: str = "/", error: str = ""
) -> Response:
    return render_page(
        request,
        "login.html",
        page_title="Sign In",
        google_ready=await oauth.is_configured(),
        next_url=safe_next(next_url),
        error=error,
    )


async def start_google_oauth(
    request: Request,
    oauth: GoogleOAuthDep,
    *,
    purpose: Purpose = "login",
    next_url: str = "/",
    force_consent: bool = True,
) -> Response:
    """Send the browser to Google; every flow returns to the one /auth/google/callback URL."""
    url, state = await oauth.build_auth_url(
        redirect_uri=external_base_url(request) + "/auth/google/callback",
        purpose=purpose,
        next_url=safe_next(next_url),
        force_consent=force_consent,
    )
    resp = RedirectResponse(url=url, status_code=303)
    # Ties the sign-in to this browser, so nobody can finish their login in someone else's.
    resp.set_cookie(
        OAUTH_STATE_COOKIE,
        state,
        httponly=True,
        secure=is_https(request),
        samesite="lax",
        path="/auth/google",
        max_age=600,
    )
    return resp


@router.get("/auth/google/login")
async def google_login_start(
    request: Request,
    oauth: GoogleOAuthDep,
    cache: CacheDep,
    next: str = "/",
    consent: bool = False,
) -> Response:
    try:
        await _web_login_limiter.enforce(request, cache)
        return await start_google_oauth(request, oauth, next_url=next, force_consent=consent)
    except AppError as exc:
        return await _render_login(request, oauth, next_url=next, error=exc.message)


@router.get("/auth/google/callback")
async def google_login_callback(
    request: Request,
    oauth: GoogleOAuthDep,
    auth: AuthServiceDep,
    cache: CacheDep,
    code: str = "",
    state: str = "",
) -> Response:
    error = "Google sign-in was cancelled. Please try again."
    if code and state:
        try:
            await _web_login_limiter.enforce(request, cache)
            expected = request.cookies.get(OAUTH_STATE_COOKIE, "")
            if not hmac.compare_digest(expected.encode(), state.encode()):
                raise GoogleOAuthError("This sign-in link expired. Please try again.")
            if state.startswith("business."):
                # Not a login: the Admin-only route finishes it (and re-checks state and purpose).
                query = urlencode({"code": code, "state": state})
                return RedirectResponse(f"/web/settings/google/finish?{query}", status_code=303)
            login = await oauth.finish_login(code=code, state=state)
            info = login.profile
            user, first = await auth.resolve_google_user(
                GoogleIdentity(
                    sub=str(info.get("sub", "")),
                    email=str(info.get("email", "")),
                    email_verified=info.get("email_verified") is True,
                    name=str(info.get("name", "")),
                    picture=_google_photo(info.get("picture")),
                )
            )
            if not await oauth.save_user_connection(user.id, login):
                # Known Google account but no saved token here: ask on the consent screen once.
                return await start_google_oauth(request, oauth, next_url=login.next_url)
            pair = await auth.start_session(user)
            target = "/profile" if first and login.next_url == "/" else login.next_url
            resp = RedirectResponse(url=safe_next(target), status_code=303)
            set_auth_cookies(resp, pair.access_token, pair.refresh_token, secure=is_https(request))
            resp.delete_cookie(OAUTH_STATE_COOKIE, path="/auth/google")
            return resp
        except AppError as exc:
            error = exc.message
        except Exception:
            logger.exception("google_login_failed")
            error = "Could not reach Google. Please try again."
    return await _render_login(request, oauth, error=error)


def _google_photo(url: Any) -> str:
    """Only accept Google's own image host, since the URL is rendered on every page."""
    parts = urlsplit(str(url or ""))
    ok = parts.scheme == "https" and (parts.hostname or "").endswith(".googleusercontent.com")
    return str(url)[:500] if ok else ""


@router.get("/profile")
async def profile_page(
    request: Request, session: WebSessionDep, oauth: GoogleOAuthDep, saved: bool = False
) -> Response:
    acct = await oauth.get_status()
    granted = set(acct.scopes_json or []) if acct.refresh_token_encrypted else set()
    return render_page(
        request,
        "profile.html",
        session=session,
        active_module="profile",
        active_nav="profile",
        page_title="My Profile",
        saved=saved,
        google_connected=bool(acct.refresh_token_encrypted),
        permissions=[(label, icon, scope in granted) for scope, label, icon in GOOGLE_PERMISSIONS],
    )


@router.post("/web/profile")
async def web_save_profile(
    request: Request,
    session: WebSessionDep,
    auth: AuthServiceDep,
    full_name: Annotated[str, Form(min_length=1, max_length=200)],
    phone: Annotated[str, Form(max_length=32)] = "",
    job_title: Annotated[str, Form(max_length=120)] = "",
    about: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    await auth.update_profile(
        session.user.id, full_name=full_name, phone=phone, job_title=job_title, about=about
    )
    return redirect_see_other("/profile?saved=1", request=request)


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
    calendar: CalendarSyncDep,
    google_oauth: GoogleOAuthDep,
    billing: BillingServiceDep,
    studio: CmsStudioDep,
) -> Response:
    """Workspace Hub (Launchpad + AI Mode Switch/Status + Upcoming Schedule + Recent Customers)."""
    modules = await portal_svc.get_overview(session.principal)
    wm = modules.get("workspace_metrics", {})
    crm_stats = enrich_crm_summary(await crm_analytics.get_summary())
    g_acct = await google_oauth.get_status()
    recent_cust = await customers_svc.list_customers(
        query="", params=PageParams(page=1, page_size=4)
    )
    agenda = await calendar.agenda(session.user.id)
    today = datetime.now(local_tz()).date()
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
        "meetings_today": sum(m.start_at.astimezone(local_tz()).date() == today for m in agenda),
        "overdue_payments": len(
            await billing.list_payments(overdue_on=datetime.now(local_tz()).date(), limit=99)
        ),
    }

    # First-run checklist: disappears once every step is done.
    site = await studio.get_site_settings()
    service_count = (await uow.session.execute(select(func.count(Service.id)))).scalar_one()
    channel_count = (await uow.session.execute(select(func.count(ChannelAccount.id)))).scalar_one()
    setup_steps = [
        ("Set your company name", site.brand_name not in ("", "Hello-Guys"), "/website/brand"),
        ("Add the services you sell", service_count > 0, "/website/solutions"),
        (
            "Add your first customer",
            int(crm_stats.get("total_customers", 0) or 0) > 0,
            "/sales/customers",
        ),
        ("Connect WhatsApp or Instagram", channel_count > 0, "/chats/accounts"),
        ("Connect Google Calendar", bool(g_acct.refresh_token_encrypted), "/profile"),
    ]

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
        crm_count=int(crm_stats.get("open_opportunities", 0) or 0),
        recent_customers=recent_cust.items,
        upcoming_meetings=agenda[:4],
        setup_steps=setup_steps,
    )


async def _load_core_context(
    request: Request,
    session: WebSession,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    calendar: CalendarSyncDep,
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
        "meetings": await calendar.agenda(session.user.id, limit=5),
        "featured_brief": featured_brief,
        "crm_stats": crm_stats,
        "job_stats": job_stats,
        "recent_jobs": recent_jobs,
        **visuals,
    }


@router.get("/my-day/reports")
async def core_overview_page(
    request: Request,
    session: WebSessionDep,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    calendar: CalendarSyncDep,
    crm_analytics: CrmAnalyticsDep,
    briefs_svc: BriefServiceDep,
    audit_jobs: AuditJobServiceDep,
) -> Response:
    ctx = await _load_core_context(
        request,
        session,
        portal_svc,
        followups,
        calendar,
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
        page_title="Reports",
        **ctx,
    )


@router.get("/my-day/dash")
async def core_today_page(
    request: Request,
    session: WebSessionDep,
    portal_svc: PortalServiceDep,
    followups: FollowUpServiceDep,
    calendar: CalendarSyncDep,
    crm_analytics: CrmAnalyticsDep,
    briefs_svc: BriefServiceDep,
    audit_jobs: AuditJobServiceDep,
    billing: BillingServiceDep,
) -> Response:
    ctx = await _load_core_context(
        request,
        session,
        portal_svc,
        followups,
        calendar,
        crm_analytics,
        briefs_svc,
        audit_jobs,
    )
    today = datetime.now(local_tz()).date()
    ctx["overdue_payments"] = await billing.list_payments(overdue_on=today, limit=6)
    ctx["stalled_deals"] = await billing.list_stalled_deals(idle_days=7, limit=6)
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


@router.get("/my-day/follow-ups")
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
    return_to: Annotated[str, Form()] = "/my-day/follow-ups",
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
    due_at: Annotated[str, Form()] = "",
    return_to: Annotated[str, Form()] = "/my-day/follow-ups",
) -> Response:
    try:
        due = datetime.fromisoformat(due_at) if due_at else None  # naive = workspace time
    except ValueError:
        due = None
    await followups.create_follow_up(
        title=title,
        note=note,
        priority=priority,
        recurrence=recurrence,
        due_at=due,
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
    return_to: str = "/my-day/follow-ups",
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
    return_to: str = "/my-day/follow-ups",
) -> Response:
    await followups.delete_follow_up(followup_id, actor=session.principal)
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)


@router.get("/my-day/notifications")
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
    return_to: str = "/my-day/notifications",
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
    return_to: str = "/my-day/notifications",
) -> Response:
    await notifications.mark_read(session.principal.user_id, ids=[notif_id])
    await safe_bump_namespace_version(cache, "portal")
    return redirect_see_other(return_to, request=request)
