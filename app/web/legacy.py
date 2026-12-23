"""Old page addresses -> today's. Saved notifications, emails and bookmarks still use them."""

from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

router = APIRouter()

# Old path -> (query field that chose the page, its values, default page).
_PAGES: dict[str, tuple[str, dict[str, str], str]] = {
    "/crm": (
        "tab",
        {
            "customers": "/sales/customers",
            "opportunities": "/sales/deals",
            "payments": "/sales/payments",
            "meetings": "/google/meetings",
        },
        "/sales/dash",
    ),
    "/ops": (
        "tab",
        {
            "briefs": "/my-day/briefs",
            "schedulers": "/settings/schedules",
            "audits": "/settings/audit",
        },
        "/settings/jobs",
    ),
    "/channels": (
        "tab",
        {
            "accounts": "/chats/accounts",
            "approvals": "/chats/approvals",
            "webhooks": "/chats/webhooks",
        },
        "/chats/dash",
    ),
    "/cms": (
        "tab",
        {"blog": "/website/blog", "faqs": "/website/faqs", "settings": "/website/brand"},
        "/website/solutions",
    ),
    "/google": ("tab", {"mail": "/google/mail", "files": "/google/files"}, "/google/dash"),
    "/expenses": ("", {}, "/sales/expenses"),
    "/core": ("", {}, "/my-day/reports"),
    "/core/today": ("", {}, "/my-day/dash"),
    "/follow-ups": ("", {}, "/my-day/follow-ups"),
    "/notifications": ("", {}, "/my-day/notifications"),
    "/inbox": ("", {}, "/chats/inbox"),
    "/meetings": ("", {}, "/google/meetings"),
    "/ai/analytics": ("", {}, "/ai/dash"),
    "/ai/meeting": ("", {}, "/ai/chat"),
    "/agents": ("", {}, "/ai/agents"),
    # A module's bare address opens its dashboard.
    "/my-day": ("", {}, "/my-day/dash"),
    "/sales": ("", {}, "/sales/dash"),
    "/chats": ("", {}, "/chats/dash"),
    "/projects": ("", {}, "/projects/dash"),
    "/website": ("", {}, "/website/dash"),
    "/ai": ("", {}, "/ai/dash"),
    "/settings": ("", {}, "/settings/dash"),
}


async def _moved_page(request: Request) -> Response:
    field, values, default = _PAGES[request.url.path]
    query = [(k, v) for k, v in request.query_params.multi_items() if k != field]
    target = values.get(request.query_params.get(field, ""), default) if field else default
    return RedirectResponse(f"{target}?{urlencode(query)}" if query else target, status_code=307)


for _path in _PAGES:
    router.add_api_route(_path, _moved_page, methods=["GET"])


@router.get("/pms")
@router.get("/projects/tasks")
@router.get("/projects/milestones")
@router.get("/projects/board")
@router.get("/projects/timeline")
@router.get("/projects/meetings")
async def _moved_project(request: Request, project_id: str = "", view: str = "") -> Response:
    """Pages once took ?project_id=2; now the project is part of the address."""
    if not project_id.isdigit():
        return RedirectResponse("/projects/dash", status_code=307)
    page = view or request.url.path.rsplit("/", 1)[-1]
    page = page if page in ("board", "timeline", "meetings") else "tasks"
    return RedirectResponse(f"/projects/{project_id}/{page}", status_code=307)


@router.get("/crm/{kind}/{item_id:int}")
async def _moved_record(kind: str, item_id: int) -> Response:
    page = kind if kind in ("customers", "deals", "invoices") else "customers"
    return RedirectResponse(f"/sales/{page}/{item_id}", status_code=307)


@router.get("/channels/accounts/{account_id:int}")
async def _moved_account(account_id: int) -> Response:
    return RedirectResponse(f"/chats/accounts/{account_id}", status_code=307)
