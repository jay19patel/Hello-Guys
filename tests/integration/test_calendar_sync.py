"""Google Calendar sync, the Meetings page, Mail/Drive pages and the single-source menu."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import respx
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.models.crm_models import Meeting
from app.modules.crm.services.calendar_sync_service import CalendarSyncService
from app.modules.google_workspace.models import GoogleCalendarEvent, GoogleUserAccount
from app.web.nav import MODULES
from sqlalchemy import select
from tests.helpers import app_of, connect_google, web_login

TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def _event(eid: str, title: str, *, hours: int = 5, guests: tuple[str, ...] = (), **extra: Any):  # type: ignore[no-untyped-def]
    start = datetime.now(UTC) + timedelta(hours=hours)
    return {
        "id": eid,
        "status": "confirmed",
        "summary": title,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
        "attendees": [{"email": g} for g in guests],
        "hangoutLink": f"https://meet.google.com/{eid}",
        **extra,
    }


def _google(*events: dict[str, Any]) -> respx.Route:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
    )
    return respx.get(EVENTS).mock(return_value=httpx.Response(200, json={"items": list(events)}))


async def _meetings(client: httpx.AsyncClient) -> list[Meeting]:
    async with app_of(client).state.session_factory() as session:
        return list((await session.execute(select(Meeting).order_by(Meeting.id))).scalars())


@respx.mock
async def test_customer_meetings_reach_crm_and_private_ones_stay_private(
    client: httpx.AsyncClient,
) -> None:
    await web_login(client, "boss")
    await connect_google(client, "boss")
    await client.post("/api/v1/crm/customers", json={"name": "Priya", "email": "Priya@Acme.in"})
    demo = _event("demo", "Acme demo", guests=("priya@acme.in", "boss@example.com"))
    _google(
        demo,
        _event("doc", "Doctor visit"),
        _event("secret", "Acme salary talk", guests=("priya@acme.in",), visibility="private"),
        _event("no", "Declined", attendees=[{"self": True, "responseStatus": "declined"}]),
    )

    # First visit syncs by itself and says when it ran and when the next run is.
    page = (await client.get("/google/meetings")).text
    assert "Acme demo" in page and "Doctor visit" in page and "Declined" not in page
    assert "Last sync:" in page and "every 10 minutes" in page and "never" not in page

    respx.get("https://gmail.googleapis.com/gmail/v1/users/me/messages").mock(
        return_value=httpx.Response(200, json={})
    )
    # Only the customer meeting became a CRM record, on the right customer.
    (m,) = await _meetings(client)
    assert (m.title, m.customer_id, m.meet_url) == ("Acme demo", 1, "https://meet.google.com/demo")
    assert "Acme demo" in (await client.get("/sales/customers/1")).text
    assert "Acme demo" in (await client.get("/sales/dash")).text

    # A teammate sees the customer meeting but none of the boss's private events.
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    for path in ("/google/meetings", "/", "/my-day/dash", "/sales/dash"):
        text = (await client.get(path)).text
        assert "Doctor visit" not in text and "salary" not in text, path
    assert "Acme demo" in (await client.get("/google/meetings")).text

    # Moved, then cancelled in Google: the CRM follows and never duplicates.
    client.cookies.clear()
    await web_login(client, "boss")
    _google({**demo, "summary": "Acme demo (moved)"})
    assert (await client.post("/web/meetings/sync")).headers["location"] == "/google/meetings"
    assert [m.title for m in await _meetings(client)] == ["Acme demo (moved)"]
    assert "Doctor visit" not in (await client.get("/google/meetings")).text
    _google({"id": "demo", "status": "cancelled"})
    await client.post("/web/meetings/sync")
    assert [m.status for m in await _meetings(client)] == ["cancelled"]
    assert "Acme demo" not in (await client.get("/google/meetings")).text


@respx.mock
async def test_sync_failure_keeps_old_data_and_other_people(client: httpx.AsyncClient) -> None:
    await web_login(client, "asha", "Agent")
    await connect_google(client, "asha")
    _google(_event("a", "Asha standup"))
    await client.get("/google/meetings")

    respx.get(EVENTS).mock(return_value=httpx.Response(403, json={}))
    await client.post("/web/meetings/sync")
    page = (await client.get("/google/meetings")).text
    assert "Sync problem" in page and "Asha standup" in page

    # Worker run: Ravi's missing permission does not stop Asha's sync.
    client.cookies.clear()
    await web_login(client, "ravi", "Agent")
    await connect_google(client, "ravi")
    state = app_of(client).state
    async with state.session_factory() as session:
        acct = await session.get(GoogleUserAccount, 2)
        acct.scopes_json = ["openid"]
        await session.commit()
    _google(_event("b", "Asha review"))
    # The worker reads the OAuth client from its own settings; give it the test pair.
    from app.core.config import get_settings

    get_settings().google_client_id = "cid"
    get_settings().google_client_secret = "secret"
    async with SQLAlchemyUnitOfWork(state.session_factory) as uow:
        result = await CalendarSyncService.sync_everyone(
            uow=uow, cipher=state.cipher, cache=state.cache, http=state.external_http
        )
    assert result == "Synced 1 calendar(s), 1 failed."
    async with state.session_factory() as session:
        rows = (await session.execute(select(GoogleCalendarEvent))).scalars().all()
    assert [(r.user_id, r.title) for r in rows] == [(1, "Asha review")]
    assert "Calendar permission is missing" in (await client.get("/google/meetings")).text


@respx.mock
async def test_schedule_uses_local_time_and_failed_push_can_be_retried(
    client: httpx.AsyncClient,
) -> None:
    await web_login(client, "boss")
    form = {"title": "Kickoff", "start_at": "2030-01-10T10:00", "minutes": "45"}
    assert (await client.post("/web/crm/meetings", data=form)).status_code == 303
    (m,) = await _meetings(client)
    # 10:00 typed in India is 04:30 UTC, and is shown as 10:00 again.
    assert m.start_at.replace(tzinfo=UTC) == datetime(2030, 1, 10, 4, 30, tzinfo=UTC)
    page = (await client.get("/google/meetings")).text
    assert "10:00\u201310:45" in page and "Not on Google Calendar" in page

    await connect_google(client, "boss")
    _google()
    push = respx.post(EVENTS).mock(return_value=httpx.Response(200, json={"id": "g1"}))
    await client.post(f"/web/crm/meetings/{m.id}/google")
    await client.post(f"/web/crm/meetings/{m.id}/google")  # a second click adds nothing
    assert push.call_count == 1
    assert json.loads(push.calls.last.request.content)["start"]["dateTime"].startswith("2030-01-10")
    assert (await _meetings(client))[0].google_event_id == "g1"
    bad = await client.post("/web/crm/meetings", data={**form, "start_at": "soon"})
    assert bad.status_code == 422


@respx.mock
async def test_mail_and_drive_pages(client: httpx.AsyncClient) -> None:
    await web_login(client, "boss")
    await connect_google(client, "boss")
    _google()
    gmail = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    respx.get(gmail).mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t"}]})
    )
    respx.get(f"{gmail}/m1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "m1",
                "threadId": "t",
                "snippet": "Here&#39;s A &amp; B\u200c\u034f  &lt;script&gt;",
                "internalDate": "1797998640000",
                "payload": {"headers": [{"name": "Date", "value": "Wed, 23 Dec 2026 04:34:00"}]},
            },
        )
    )
    mail = (await client.get("/google/mail")).text
    assert "Here&#39;s A &amp; B &lt;script&gt;" in mail  # decoded once, then escaped by Jinja

    drive = respx.get("https://www.googleapis.com/drive/v3/files").mock(
        return_value=httpx.Response(
            200,
            json={
                "files": [
                    {
                        "id": "1",
                        "name": "Leads 2026",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                        "webViewLink": "https://docs.google.com/spreadsheets/d/1",
                        "modifiedTime": "2026-12-23T10:00:00.000Z",
                    }
                ]
            },
        )
    )
    files = await client.get("/google/files", params={"q": "x' or 'a", "kind": "sheet"})
    assert "Leads 2026" in files.text and "docs.google.com/spreadsheets/d/1" in files.text
    assert "name contains 'x\\' or \\'a'" in drive.calls.last.request.url.params["q"]


async def test_every_menu_page_opens_and_highlights_itself_once(client: httpx.AsyncClient) -> None:
    keys = [i.key for m in MODULES for i in m.items]
    hrefs = [i.href for m in MODULES for i in m.items]
    assert len(set(keys)) == len(keys) and len(set(hrefs)) == len(hrefs)
    headers = await web_login(client, "boss")
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    for module in MODULES:
        for item in module.items:
            page = await client.get(item.href)
            assert page.status_code == 200, item.href
            assert f'data-module="{module.key}"' in page.text, item.href
            # Sidebar + phone tabs, both from the same list.
            assert page.text.count('aria-current="page"') >= 1, item.href
            assert f'href="{item.href.replace("&", "&amp;")}' in page.text


async def test_modules_open_on_their_dash_and_old_links_still_work(
    client: httpx.AsyncClient,
) -> None:
    slugs = [m.href.split("/")[1] for m in MODULES]
    assert slugs == ["my-day", "sales", "chats", "google", "projects", "website", "ai", "settings"]
    for module, slug in zip(MODULES, slugs, strict=True):
        assert module.href == f"/{slug}/dash" and module.items[0].label == "Dashboard"
        assert all(i.href.startswith(f"/{slug}/") for i in module.items)

    await web_login(client, "boss")
    for old, new in (
        ("/crm", "/sales/dash"),
        ("/crm?tab=payments", "/sales/payments"),
        ("/crm?tab=customers&stage=vip", "/sales/customers?stage=vip"),
        ("/crm?tab=meetings", "/google/meetings"),
        ("/crm/deals/7", "/sales/deals/7"),
        ("/pms?project_id=3&view=board", "/projects/3/board"),
        ("/projects/tasks?project_id=2", "/projects/2/tasks"),
        ("/projects/tasks", "/projects/dash"),
        ("/ops?tab=briefs", "/my-day/briefs"),
        ("/follow-ups", "/my-day/follow-ups"),
        ("/settings", "/settings/dash"),
        ("/sales", "/sales/dash"),
    ):
        assert (await client.get(old)).headers["location"] == new, old
    # System pages are for Admins only.
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    for path in ("/settings/dash", "/settings/jobs", "/settings/audit", "/settings/team"):
        assert (await client.get(path)).status_code == 403, path
    assert (await client.get("/my-day/briefs")).status_code == 200


async def test_projects_dash_shows_progress_and_late_work(client: httpx.AsyncClient) -> None:
    headers = await web_login(client, "boss")
    await client.post("/api/v1/pms/projects", headers=headers, json={"name": "Clinic app"})
    for title, due in (("Late task", "2020-01-01"), ("Later task", "2999-01-01")):
        made = await client.post(
            "/api/v1/pms/projects/1/tasks", headers=headers, json={"title": title, "due_date": due}
        )
        assert made.status_code == 201, made.text
    page = (await client.get("/projects/dash")).text
    assert "Clinic app" in page and "2 tasks left of 2" in page
    # Only what needs attention is listed, not work due in the far future.
    assert "Late task" in page and "d late" in page and "Later task" not in page
    # A new task is on the board, and its buttons move it between real columns.
    board = (await client.get("/projects/1/board")).text
    assert "Late task" in board and "status=working" in board
    move = "/web/pms/tasks/1/status?project_id=1&status="
    assert (await client.post(f"{move}working")).status_code == 303
    assert "Late task" in (await client.get("/projects/1/board")).text
    assert (await client.post(f"{move}in_progress")).status_code == 422
    # Someone who is not on the project sees none of it.
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    other = (await client.get("/projects/dash")).text
    assert "Clinic app" not in other and "Late task" not in other
