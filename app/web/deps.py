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
from app.shared.schemas import PageParams

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

ACCESS_COOKIE = "hg_access_token"
REFRESH_COOKIE = "hg_refresh_token"


def _fmt_dt(value: datetime | None, fmt: str = "%d %b, %H:%M") -> str:
    if value is None:
        return "—"
    return value.strftime(fmt)


def _fmt_currency(value: Any, currency: str = "INR") -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    symbol = "₹" if currency == "INR" else f"{currency} "
    if amount.is_integer():
        return f"{symbol}{int(amount):,}"
    return f"{symbol}{amount:,.2f}"


def _initials(full_name: str, username: str) -> str:
    parts = [p for p in (full_name or username or "HG").strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2]).upper() if parts else "HG"


def get_time_greeting() -> str:
    hour = datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


templates.env.filters["dt"] = _fmt_dt
templates.env.filters["currency"] = _fmt_currency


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


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """Attach HttpOnly session cookies for browser SSR + HTMX + SSE."""
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=3600,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=14 * 86400,
    )


def clear_auth_cookies(response: Response) -> None:
    """Clear browser auth cookies cleanly on logout."""
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/")


def apply_web_cookies_if_refreshed(response: Response, session: WebSession) -> None:
    """Persist transparently rotated tokens onto the outgoing HTTP response."""
    if session.refreshed_tokens is not None:
        set_auth_cookies(response, session.refreshed_tokens[0], session.refreshed_tokens[1])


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


def redirect_see_other(url: str, *, request: Request | None = None) -> Response:
    """Return 303 redirect (or HX-Redirect for HTMX requests)."""
    if request is not None and request.headers.get("hx-request") == "true":
        return Response(status_code=status.HTTP_200_OK, headers={"HX-Redirect": url})
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)
