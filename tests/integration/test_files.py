"""Files on projects and tasks: upload, create, link, pick, open and who may do it."""

import json
from typing import Any

import httpx
import pytest
import respx
from app.modules.workspace_ops.models.attachment import Attachment
from sqlalchemy import select
from tests.helpers import app_of, connect_google, web_login

DRIVE = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SESSION = "https://www.googleapis.com/upload/session/1"


class FakeDrive:
    """Just enough of Google Drive: files with parents, and a bin."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.trashed: set[str] = set()
        self.pending: dict[str, Any] = {}
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        )
        respx.post(DRIVE).mock(side_effect=lambda r: self._add(json.loads(r.content)))
        respx.post(UPLOAD).mock(side_effect=self._start)
        respx.put(SESSION).mock(
            side_effect=lambda r: self._add({**self.pending, "body": r.content})
        )
        self.share = respx.post(url__regex=rf"{DRIVE}/[^/]+/permissions").mock(
            return_value=httpx.Response(200, json={"id": "p"})
        )
        respx.get(url__regex=rf"{DRIVE}/f\d+$").mock(side_effect=self._get)
        respx.get(url__regex=rf"{DRIVE}/f\d+\?").mock(side_effect=self._get)

    def _add(self, data: dict[str, Any]) -> httpx.Response:
        fid = f"f{len(self.files) + 1}"
        self.files[fid] = data
        return httpx.Response(200, json={"id": fid, "webViewLink": f"https://drive.google.com/{fid}"})

    def _start(self, request: httpx.Request) -> httpx.Response:
        self.pending = json.loads(request.content)
        return httpx.Response(200, headers={"Location": SESSION})

    def _get(self, request: httpx.Request) -> httpx.Response:
        fid = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"trashed": fid in self.trashed, "name": "Real name"})


async def _attachments(client: httpx.AsyncClient) -> list[Attachment]:
    async with app_of(client).state.session_factory() as session:
        rows = await session.execute(select(Attachment).order_by(Attachment.id))
        return list(rows.scalars())


async def _task(client: httpx.AsyncClient) -> None:
    await web_login(client, "boss")
    await connect_google(client, "boss")
    await client.post("/web/pms/projects", data={"name": "Shop app"})
    await client.post("/web/pms/projects/1/tasks", data={"title": "Logo"})


@respx.mock
async def test_upload_create_and_reuse_one_folder(client: httpx.AsyncClient) -> None:
    drive = FakeDrive()
    await _task(client)
    sent = await client.post(
        "/web/files/task/1/upload",
        files=[
            ("files", ("../a logo.png", b"PNG", "image/png")),
            ("files", ("brief.pdf", b"PDF", "application/pdf")),
        ],
    )
    assert sent.headers["location"] == "/projects/tasks/1"
    made = await client.post(
        "/web/files/project/1/create", data={"name": "Budget", "file_kind": "sheet"}
    )
    assert made.headers["location"] == "/projects/1/files"

    # "Hello Guys" > "Shop app" exists once and holds everything.
    assert [f["name"] for f in drive.files.values()] == [
        "Hello Guys", "Shop app", "a logo.png", "brief.pdf", "Budget",
    ]
    assert drive.files["f2"]["parents"] == ["f1"]
    assert drive.files["f3"]["parents"] == ["f2"] and drive.files["f3"]["body"] == b"PNG"
    assert drive.files["f5"]["mimeType"].endswith("spreadsheet")
    assert [a.kind for a in await _attachments(client)] == ["image", "pdf", "sheet"]

    # The task shows its own files; the project shows those of its tasks as well.
    task_page = (await client.get("/projects/tasks/1")).text
    assert "a logo.png" in task_page and "Budget" not in task_page
    project_page = (await client.get("/projects/1/files")).text
    assert "a logo.png" in project_page and "Task: Logo" in project_page

    # A folder thrown in the bin is made again instead of hiding new files there.
    drive.trashed = {"f1", "f2"}
    await client.post("/web/files/task/1/create", data={"name": "Notes", "file_kind": "doc"})
    names = [f["name"] for f in drive.files.values()]
    assert names[5:] == ["Hello Guys", "Shop app", "Notes"]

    # Nothing is uploaded when one file of the batch is bad.
    count = len(drive.files)
    bad = [("files", ("ok.txt", b"x")), ("files", ("empty.txt", b""))]
    assert (await client.post("/web/files/task/1/upload", files=bad)).status_code == 422
    assert len(drive.files) == count


@respx.mock
async def test_colleague_gets_access_on_open_but_only_inside_the_project(
    client: httpx.AsyncClient,
) -> None:
    drive = FakeDrive()
    await _task(client)
    await client.post("/web/files/task/1/create", data={"name": "Plan", "file_kind": "doc"})
    mine = await client.get("/web/files/1/open")
    assert mine.headers["location"] == "https://drive.google.com/f3"
    assert drive.share.call_count == 0

    # Outside the project: no opening, attaching or removing.
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    await connect_google(client, "asha", email="asha@gmail.com")
    link = {"url": "https://example.com"}
    assert (await client.get("/web/files/1/open")).status_code == 404
    assert (await client.post("/web/files/1/remove")).status_code == 404
    assert (await client.post("/web/files/task/1/link", data=link)).status_code == 404
    assert drive.share.call_count == 0

    # Once on the project, the first click shares it quietly; later clicks do not repeat that.
    client.cookies.clear()
    await web_login(client, "boss")
    await client.post("/web/pms/projects/1/members", data={"user_id": "2"})
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    for _ in range(2):
        assert (await client.get("/web/files/1/open")).status_code == 303
    assert drive.share.call_count == 1
    request = drive.share.calls.last.request
    assert request.url.params["sendNotificationEmail"] == "false"
    assert json.loads(request.content)["emailAddress"] == "asha@gmail.com"

    # Viewers can open but not change.
    client.cookies.clear()
    await web_login(client, "vik", "Viewer")
    assert (await client.post("/web/files/project/1/link", data=link)).status_code == 403


@respx.mock
@pytest.mark.parametrize(
    ("url", "kind", "name"),
    [
        ("https://docs.google.com/spreadsheets/d/f1234567890/edit#gid=0", "sheet", "Real name"),
        ("https://www.figma.com/file/abc", "link", "www.figma.com/file/abc"),
    ],
)
async def test_links_on_every_record(
    client: httpx.AsyncClient, url: str, kind: str, name: str
) -> None:
    FakeDrive()
    await _task(client)
    await client.post(
        "/api/v1/crm/opportunities", json={"customer_name": "Priya", "title": "Clinic deal"}
    )
    await client.post(
        "/web/crm/meetings", data={"title": "Call", "start_at": "2030-01-10T10:00"}
    )
    pages = {
        "task/1": "/projects/tasks/1",
        "deal/1": "/sales/deals/1",
        "customer/1": "/sales/customers/1",
        "meeting/1": "/google/meetings/1",
    }
    for target, page in pages.items():
        added = await client.post(f"/web/files/{target}/link", data={"url": url})
        assert added.headers["location"] == page
        assert name in (await client.get(page)).text
    assert {(a.kind, a.name) for a in await _attachments(client)} == {(kind, name)}
    # A customer's page also lists the files of their deals.
    assert "Deal: Clinic deal" in (await client.get("/sales/customers/1")).text

    for bad in ("javascript:alert(1)", "ftp://x.in/a", "not a link", "https://"):
        resp = await client.post("/web/files/task/1/link", data={"url": bad})
        assert resp.status_code == 422, bad
    assert (await client.post("/web/files/user/1/link", data={"url": url})).status_code == 404
    await client.post("/web/files/1/remove")
    assert len(await _attachments(client)) == 3


@respx.mock
async def test_drive_picker_lists_own_files(client: httpx.AsyncClient) -> None:
    FakeDrive()
    respx.get(DRIVE).mock(
        return_value=httpx.Response(
            200,
            json={
                "files": [
                    {
                        "name": "Leads <b>",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                        "webViewLink": "https://docs.google.com/spreadsheets/d/1",
                        "modifiedTime": "2026-12-23T10:00:00Z",
                    }
                ]
            },
        )
    )
    await _task(client)
    html = (await client.get("/web/files/task/1/pick?q=lead")).text
    assert "Leads &lt;b&gt;" in html and "<html" not in html
    assert 'value="https://docs.google.com/spreadsheets/d/1"' in html
