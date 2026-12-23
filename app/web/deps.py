"""Shared dependencies, Jinja2 templates, cookie session management, and HTMX helpers."""

import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.core.dependencies import CacheDep, JwtProviderDep, UnitOfWorkDep
from app.core.exceptions import AppError, UnauthorizedError
from app.core.permissions import AuthenticatedPrincipal
from app.modules.auth_identity.dependencies import (
    AuthServiceDep,
    UserRepositoryDep,
    get_current_principal,
)
from app.modules.auth_identity.models.user import User
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.modules.workspace_ops.dependencies import FollowUpServiceDep, NotificationServiceDep
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.schemas import PageParams
from app.web.nav import nav_modules

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

ACCESS_COOKIE = "hg_access_token"
REFRESH_COOKIE = "hg_refresh_token"
# Viewers are read-only except for their own session, reminders, notifications and AI chats.
VIEWER_WRITE_PREFIXES = (
    "/logout",
    "/web/profile",
    "/web/meetings/sync",
    "/web/follow-ups",
    "/web/notifications",
    "/web/agents/threads",
)


def _fmt_dt(value: datetime | None, fmt: str = "%d %b, %H:%M", empty: str = "—") -> str:
    """Format in the workspace timezone; the DB hands back UTC-aware datetimes."""
    if value is None:
        return empty
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(local_tz())
    return value.strftime(fmt)


def _fmt_currency(value: Any, currency: str = "INR") -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    symbol = "₹" if currency == "INR" else f"{currency} "
    sign, amount = ("-" if amount < 0 else ""), abs(amount)  # "-₹500", not "₹-500"
    if amount.is_integer():
        return f"{sign}{symbol}{int(amount):,}"
    return f"{sign}{symbol}{amount:,.2f}"


def _initials(full_name: str, username: str) -> str:
    parts = [p for p in (full_name or username or "HG").strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2]).upper() if parts else "HG"


def get_time_greeting() -> str:
    hour = datetime.now(local_tz()).hour
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


templates.env.filters["dt"] = _fmt_dt
templates.env.globals["nav_modules"] = nav_modules
templates.env.filters["currency"] = _fmt_currency
# Plain-language names for deal stages; stored values stay new/contacted/qualified/...
DEAL_STAGE_LABELS = {
    "new": "New",
    "contacted": "In talks",
    "qualified": "Interested",
    "proposal": "Quote sent",
    "won": "Won",
    "lost": "Lost",
}
templates.env.filters["deal_stage"] = lambda s: DEAL_STAGE_LABELS.get(str(s or ""), str(s or ""))


class WebLoginRequiredError(Exception):
    """Raised on SSR HTML requests lacking valid session cookies."""

    def __init__(self, next_url: str = "/") -> None:
        self.next_url = next_url
        super().__init__("Authentication required")


@dataclass(slots=True)
class WebSession:
    """SSR user & layout shell badge counters loaded once per request."""

    principal: AuthenticatedPrincipal
    user: User
    unread_count: int
    pending_followups: int
    is_admin: bool
    is_staff: bool
    initials: str
    ai_enabled: bool = False
    refreshed_tokens: tuple[str, str] | None = None


def set_auth_cookies(
    response: Response, access_token: str, refresh_token: str, *, secure: bool = False
) -> None:
    """Attach HttpOnly session cookies for browser SSR + HTMX + SSE."""
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
        max_age=3600,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
        max_age=14 * 86400,
    )


def is_https(request: Request) -> bool:
    """True behind TLS (uvicorn --proxy-headers maps X-Forwarded-Proto onto the scheme)."""
    return request.url.scheme == "https"


def safe_next(url: str | None, default: str = "/") -> str:
    """Allow only same-site relative paths; blocks //host, /\\host and scheme URLs."""
    if not url or not url.startswith("/") or url.startswith(("//", "/\\")):
        return default
    return url


class PersistRotatedCookiesMiddleware:
    """ASGI middleware: write tokens rotated during auth onto every response, redirects included."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_cookies(message: Any) -> None:
            tokens = scope.get("state", {}).get("web_refreshed_tokens")
            if message["type"] == "http.response.start" and tokens is not None:
                headers = list(message.get("headers", []))
                already = any(
                    k.lower() == b"set-cookie" and v.startswith(ACCESS_COOKIE.encode())
                    for k, v in headers
                )
                if not already:
                    tmp = Response()
                    secure = scope.get("scheme") == "https"
                    set_auth_cookies(tmp, tokens[0], tokens[1], secure=secure)
                    headers += [(k, v) for k, v in tmp.raw_headers if k == b"set-cookie"]
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_cookies)


def clear_auth_cookies(response: Response) -> None:
    """Clear browser auth cookies cleanly on logout."""
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/")


def apply_web_cookies_if_refreshed(response: Response, session: WebSession) -> None:
    """Persist transparently rotated tokens onto the outgoing HTTP response."""
    # Kept for direct callers; the persist_rotated_cookies middleware covers every other response.
    if session.refreshed_tokens is not None:
        set_auth_cookies(response, *session.refreshed_tokens)


async def get_web_session(
    request: Request,
    auth: AuthServiceDep,
    users: UserRepositoryDep,
    uow: UnitOfWorkDep,
    jwt_provider: JwtProviderDep,
    cache: CacheDep,
    notifications: NotificationServiceDep,
    followups: FollowUpServiceDep,
) -> WebSession:
    """Authenticate SSR route from HttpOnly cookie (auto-refreshing if needed)."""
    access = request.cookies.get(ACCESS_COOKIE)
    refresh = request.cookies.get(REFRESH_COOKIE)
    refreshed_tokens: tuple[str, str] | None = None

    principal: AuthenticatedPrincipal | None = None
    if access:
        try:
            principal = await get_current_principal(
                request=request,
                token=access,
                jwt_provider=jwt_provider,
                uow=uow,
                cache=cache,
            )
        except (UnauthorizedError, AppError):
            principal = None

    if principal is None and refresh:
        try:
            pair = await auth.refresh(refresh)
            refreshed_tokens = (pair.access_token, pair.refresh_token)
            request.state.web_refreshed_tokens = refreshed_tokens
            principal = await get_current_principal(
                request=request,
                token=pair.access_token,
                jwt_provider=jwt_provider,
                uow=uow,
                cache=cache,
            )
        except AppError:
            principal = None

    if principal is None:
        next_url = str(request.url.path)
        if request.url.query:
            next_url = f"{next_url}?{request.url.query}"
        raise WebLoginRequiredError(next_url=next_url)

    user = await users.get_by_id(principal.user_id)
    if user is None or not user.is_active:
        raise WebLoginRequiredError()

    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and principal.role.value not in ("Admin", "Agent")
        and not request.url.path.startswith(VIEWER_WRITE_PREFIXES)
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Read-only account.")

    unread = await notifications.unread_count(principal.user_id)
    pending = await followups.list_follow_ups(
        actor=principal,
        assigned_to_id=principal.user_id,
        status="pending",
        params=PageParams(page=1, page_size=1),
    )

    ai_enabled = await is_ai_enabled(uow.session)

    return WebSession(
        principal=principal,
        user=user,
        unread_count=unread,
        pending_followups=pending.total,
        is_admin=principal.role.value == "Admin",
        is_staff=principal.role.value in ("Admin", "Agent"),
        initials=_initials(user.full_name, user.username),
        ai_enabled=ai_enabled,
        refreshed_tokens=refreshed_tokens,
    )


WebSessionDep = Annotated[WebSession, Depends(get_web_session)]


def require_web_admin(session: WebSessionDep) -> WebSession:
    """Restrict SSR route to Admin role."""
    if not session.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return session


WebAdminDep = Annotated[WebSession, Depends(require_web_admin)]


def require_web_staff(session: WebSessionDep) -> WebSession:
    """Restrict SSR route to Admin or Agent role."""
    if not session.is_staff:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Staff access required.")
    return session


WebStaffDep = Annotated[WebSession, Depends(require_web_staff)]


def _safe_header_value(raw: str) -> str:
    """Normalize HTTP header values to single-line latin-1 text to avoid Starlette 500s."""
    cleaned = " ".join(unicodedata.normalize("NFKC", str(raw)).splitlines())
    latin = cleaned.encode("latin-1", errors="ignore").decode("latin-1").strip()
    return " ".join(latin.split())


def render_page(
    request: Request,
    template_name: str,
    *,
    session: WebSession | None = None,
    active_nav: str = "",
    active_module: str = "",
    page_title: str = "Hello Guys",
    toast: str = "",
    **context: Any,
) -> Response:
    """Render Jinja2 template cleanly with shared navigation state & rotated cookies."""
    ctx: dict[str, Any] = {
        "request": request,
        "session": session,
        "active_nav": active_nav,
        "active_module": active_module,
        "page_title": page_title,
        "greeting": get_time_greeting(),
        "ai_enabled": session.ai_enabled if session is not None else False,
        **context,
    }
    response = templates.TemplateResponse(request, template_name, ctx)
    if session is not None:
        apply_web_cookies_if_refreshed(response, session)
    if toast:
        safe_toast = _safe_header_value(toast)
        if safe_toast:
            response.headers["HX-Toast"] = safe_toast
    return response


def external_base_url(request: Request) -> str:
    """Resolve public base URL honoring reverse-proxy X-Forwarded-Proto/Host headers."""
    proto = (
        (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
        .split(",")[0]
        .strip()
    )
    host = (
        (
            request.headers.get("x-forwarded-host")
            or request.headers.get("host")
            or request.url.netloc
        )
        .split(",")[0]
        .strip()
    )
    return f"{proto}://{host}".rstrip("/")


def page_slug(request: Request) -> str:
    """Last part of the URL: which page of a module is open ("/sales/deals" -> "deals")."""
    return request.url.path.rstrip("/").rsplit("/", 1)[-1]


def redirect_see_other(url: str, *, request: Request | None = None) -> Response:
    """Return 303 redirect (or HX-Redirect for HTMX requests) to a same-site path only."""
    url = safe_next(url)
    if request is not None and request.headers.get("hx-request") == "true":
        return Response(status_code=status.HTTP_200_OK, headers={"HX-Redirect": url})
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)
