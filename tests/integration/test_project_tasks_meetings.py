"""Task tree and task page, meetings about a task, recordings and transcripts."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from app.core.exceptions import NotFoundError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.models.crm_models import Meeting, MeetingRecording, MeetingTranscript
from app.modules.crm.services.recording_service import RecordingService
from app.modules.pms.models.pms_models import Project, Task
from app.modules.pms.services.pms_service import time_used_pct, track
from sqlalchemy import select
from tests.helpers import app_of, auth_headers, web_login


async def _rows(client: httpx.AsyncClient, model: Any) -> list[Any]:
    async with app_of(client).state.session_factory() as session:
        return list((await session.execute(select(model).order_by(model.id))).scalars())


async def _project(client: httpx.AsyncClient) -> None:
    """Customer 1 > deal 1 > project 1 > milestone 1 > task 1."""
    await client.post(
        "/api/v1/crm/opportunities",
        json={"customer_name": "Priya", "title": "Clinic deal", "email": "priya@acme.in"},
    )
    await client.post(
        "/web/pms/projects", data={"name": "Clinic app", "customer_id": "1", "opportunity_id": "1"}
    )
    await client.post("/web/pms/projects/1/milestones", data={"title": "Go live"})
    made = await client.post(
        "/web/pms/projects/1/tasks", data={"title": "Booking form", "milestone_id": "1"}
    )
    assert made.headers["location"] == "/projects/1/tasks"


async def test_task_tree_opens_edits_and_counts_subtasks(client: httpx.AsyncClient) -> None:
    await web_login(client, "boss")
    await _project(client)
    for title in ("Pick a date", "Send confirmation"):
        await client.post("/web/pms/tasks/1/subtasks", data={"title": title})
    await client.post("/web/pms/tasks/2/status?status=done&project_id=1&view=task")

    tree = (await client.get("/projects/1/tasks")).text
    assert tree.index("Go live") < tree.index("Booking form") < tree.index("Pick a date")
    assert "1 of 2 done" in tree and "1/2" in tree
    for view in ("tasks", "board", "timeline"):
        assert 'href="/projects/tasks/2"' in (await client.get(f"/projects/1/{view}")).text, view

    # Moving the parent to another milestone takes its subtasks along; unknown ones are refused.
    await client.post("/web/pms/projects/1/milestones", data={"title": "Later"})
    form = {"title": "Booking flow", "milestone_id": "2", "priority": "high"}
    assert (await client.post("/web/pms/tasks/1", data=form)).headers["location"].endswith("/1")
    assert {t.milestone_id for t in await _rows(client, Task)} == {2}
    bad = await client.post("/web/pms/tasks/1", data={**form, "milestone_id": "99"})
    assert bad.status_code == 422
    page = (await client.get("/projects/tasks/2")).text
    assert "Booking flow" in page and "Later" in page

    # Giving someone a task lets them into the project; until then it does not exist for them.
    asha = await auth_headers(client, "asha", "Agent")
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    assert (await client.get("/projects/tasks/2")).status_code == 404
    asha_id = (await client.get("/api/v1/auth/me", headers=asha)).json()["id"]
    client.cookies.clear()
    await web_login(client, "boss")
    await client.post("/web/pms/tasks/2", data={"title": "Pick", "assignee_id": str(asha_id)})
    client.cookies.clear()
    await web_login(client, "asha", "Agent")
    assert (await client.get("/projects/tasks/2")).status_code == 200


async def test_task_meeting_shows_everywhere_and_stays_in_the_project(
    client: httpx.AsyncClient,
) -> None:
    await web_login(client, "boss")
    await _project(client)
    made = await client.post(
        "/web/crm/meetings?next=/projects/tasks/1",
        data={"title": "Form review", "start_at": "2030-01-10T10:00", "task_id": "1"},
    )
    assert made.headers["location"] == "/projects/tasks/1"
    (m,) = await _rows(client, Meeting)
    assert (m.project_id, m.task_id, m.opportunity_id, m.customer_id) == (1, 1, 1, 1)
    for path in (
        "/projects/tasks/1",
        "/projects/1/meetings",
        "/sales/deals/1",
        "/sales/customers/1",
        "/google/meetings",
    ):
        assert "Form review" in (await client.get(path)).text, path
    assert "Deal: Clinic deal" in (await client.get("/sales/customers/1")).text

    up = await client.post(
        "/web/crm/meetings/1/recordings", files={"file": ("a.webm", b"audio-bytes", "text/html")}
    )
    assert up.headers["location"] == "/google/meetings/1"
    await client.post(
        "/web/crm/meetings/1/transcript", data={"text": "Priya: Use blue\nBoss: <b>ok</b>"}
    )
    saved = await client.post(
        "/web/crm/meetings/1/details", data={"notes": "Blue buttons", "about": "task:1"}
    )
    assert saved.status_code == 303
    page = (await client.get("/google/meetings/1")).text
    assert "Blue buttons" in page and "Use blue" in page and "<b>ok</b>" not in page
    audio = await client.get("/web/recordings/1")
    assert audio.content == b"audio-bytes" and audio.headers["content-type"] == "audio/webm"
    part = await client.get("/web/recordings/1", headers={"Range": "bytes=0-4"})
    assert part.status_code == 206 and part.content == b"audio"

    # A colleague outside the project cannot see, hear, change or link to any of it.
    client.cookies.clear()
    await web_login(client, "ravi", "Agent")
    assert "Form review" not in (await client.get("/google/meetings")).text
    assert "Form review" not in (await client.get("/sales/customers/1")).text
    for path in ("/google/meetings/1", "/web/recordings/1"):
        assert (await client.get(path)).status_code == 404, path
    assert (await client.post("/web/recordings/1/delete")).status_code == 404
    assert (
        await client.post("/web/crm/meetings/1/transcript", data={"text": "x"})
    ).status_code == 404
    sneaky = {"title": "x", "start_at": "2030-01-10T10:00", "task_id": "1"}
    assert (await client.post("/web/crm/meetings", data=sneaky)).status_code == 404


async def test_recording_checks_delete_and_speech_to_text(client: httpx.AsyncClient) -> None:
    headers = await web_login(client, "boss")
    await client.post(
        "/web/crm/meetings", data={"title": "Call", "start_at": "2030-01-10T10:00"}
    )
    url = "/web/crm/meetings/1/recordings"
    assert (await client.post(url, files={"file": ("x.html", b"<script>")})).status_code == 422
    assert (await client.post(url, files={"file": ("x.mp3", b"")})).status_code == 422

    # AI off: kept as audio only. AI on: queued for the worker.
    await client.post(url, files={"file": ("off.mp3", b"one")})
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    await client.post(url, files={"file": ("on.mp3", b"two")})
    await client.post(url, files={"file": ("silent.mp3", b"three")})
    recs = await _rows(client, MeetingRecording)
    assert [r.status for r in recs] == ["stored", "queued", "queued"]

    class Speech:
        async def transcribe_with_language(
            self, audio_bytes: bytes, *, filename: str = "", language: str = ""
        ) -> dict[str, str]:
            return {"text": "Hello team" if audio_bytes == b"two" else "", "language": "en"}

    state = app_of(client).state
    async with SQLAlchemyUnitOfWork(state.session_factory) as uow:
        service = RecordingService(uow=uow, storage=state.storage)
        assert await service.has_waiting()
        result = await service.transcribe_waiting(Speech())
        assert result == "Transcribed 1 recording(s), 1 failed."
        assert not await service.has_waiting()
    recs = await _rows(client, MeetingRecording)
    assert [r.status for r in recs] == ["stored", "done", "failed"]
    (transcript,) = await _rows(client, MeetingTranscript)
    assert (transcript.raw_text, transcript.source) == ("Hello team", "recording")
    page = (await client.get("/google/meetings/1")).text
    assert "Hello team" in page and "No speech was heard" in page

    audio = recs[0]
    assert service.file(audio)[1] == "audio/mpeg"
    await client.post("/web/recordings/1/delete")
    with pytest.raises(NotFoundError):  # the file itself is gone, not only the row
        service.file(audio)
    assert len(await _rows(client, MeetingRecording)) == 2


async def test_project_workspace_sidebar_milestones_people_and_archive(
    client: httpx.AsyncClient,
) -> None:
    await web_login(client, "asha", "Agent")
    client.cookies.clear()
    await web_login(client, "boss")
    made = await client.post(
        "/web/pms/projects", data={"name": "Shop app", "milestones": "Design\n\n  Go live \n"}
    )
    assert made.headers["location"] == "/projects/1/tasks"
    tasks = (await client.get("/projects/1/tasks")).text
    assert tasks.index("Add milestone") < tasks.index("Design") < tasks.index("Go live")
    # The sidebar lists the project on every Projects page.
    for path in ("/projects/dash", "/projects/new", "/projects/1/board"):
        assert 'data-sb-tip="Shop app"' in (await client.get(path)).text, path

    # Edit and delete milestones; a deleted one leaves its tasks behind.
    await client.post("/web/pms/projects/1/tasks", data={"title": "Logo", "milestone_id": "1"})
    await client.post("/web/pms/milestones/1/edit", data={"title": "Design ok"})
    assert "Design ok" in (await client.get("/projects/1/overview")).text
    await client.post("/web/pms/milestones/1/delete")
    page = (await client.get("/projects/1/tasks")).text
    assert "Design ok" not in page and "Logo" in page

    # People: Asha gets in, then loses access; the owner cannot be removed.
    async def asha_sees() -> int:
        client.cookies.clear()
        await web_login(client, "asha", "Agent")
        code = (await client.get("/projects/1/overview")).status_code
        client.cookies.clear()
        await web_login(client, "boss")
        return code

    members = "/web/pms/projects/1/members"
    assert await asha_sees() == 404
    await client.post(members, data={"user_id": "1"})
    assert await asha_sees() == 200
    await client.post(members, data={"user_id": "1", "member": "false"})
    assert await asha_sees() == 404
    owner = await client.post(members, data={"user_id": "2", "member": "false"})
    assert owner.status_code == 422

    # Details are saved; an archived project leaves the sidebar but can be found again.
    form = {"name": "Shop app 2", "budget": "5,000", "status": "archived"}
    late = {**form, "start_date": "2030-02-01", "due_date": "2030-01-01"}
    assert (await client.post("/web/pms/projects/1/edit", data=late)).status_code == 422
    await client.post("/web/pms/projects/1/edit", data=form)
    dash = (await client.get("/projects/dash")).text
    assert 'data-sb-tip="Shop app 2"' not in dash and "Archived (1)" in dash
    assert 'value="5000.00"' in (await client.get("/projects/1/overview")).text


def test_tracking_counts_only_real_open_work() -> None:
    today = date(2026, 12, 23)

    def task(status: str, due: int | None = None, **extra: Any) -> Task:
        base: dict[str, Any] = {"id": 1, "is_group": False}
        base |= {"expected_hours": Decimal(2), "actual_hours": Decimal(1)}
        due_date = today + timedelta(days=due) if due is not None else None
        return Task(title="t", status=status, due_date=due_date, **{**base, **extra})

    tr = track(
        [
            task("done", -5, completed_at=datetime.now(UTC)),
            task("done", -40, completed_at=datetime.now(UTC) - timedelta(days=30)),
            task("open", -1, assignee_id=7),
            task("working", 0, assignee_id=7),
            task("review", 7),
            task("open", 8),
            task("cancelled", -9),
            task("open", -9, is_group=True),
        ],
        today,
    )
    assert (tr.total, tr.done, tr.left, tr.pct) == (6, 2, 4, 33)
    assert (len(tr.late), len(tr.due_soon), tr.done_this_week) == (1, 2, 1)
    assert tr.people == [(7, 2, 1), (None, 2, 0)]
    assert tr.hours_expected == 12
    assert track([], today).pct == 0

    plan = Project(start_date=today - timedelta(days=5), due_date=today + timedelta(days=5))
    assert time_used_pct(plan, today) == 50
    assert time_used_pct(Project(), today) is None


async def test_dashboards_and_one_click_meeting(client: httpx.AsyncClient) -> None:
    await web_login(client, "boss")
    await _project(client)
    await client.post("/web/pms/tasks/1", data={"title": "Booking form", "due_date": "2020-01-01"})
    for path in ("/projects/dash", "/projects/1/overview"):
        page = (await client.get(path)).text
        assert "1 task left of 1" in page and "d late" in page and "Who Has What" in page, path

    # One click makes a meeting for the task and opens it; the form is not shown up front.
    task_page = (await client.get("/projects/tasks/1")).text
    assert "Meet now" in task_page and 'x-show="open" x-cloak hx-post="/web/crm' in task_page
    now = await client.post("/web/crm/meetings/now?task_id=1")
    assert now.headers["location"] == "/google/meetings/1"
    await client.post("/web/crm/meetings/now?project_id=1")
    first, second = await _rows(client, Meeting)
    assert (first.title, first.task_id, first.opportunity_id) == ("Booking form", 1, 1)
    assert (second.title, second.task_id, second.project_id) == ("Clinic app", None, 1)
    assert (await client.post("/web/crm/meetings/now")).status_code == 422
    client.cookies.clear()
    await web_login(client, "ravi", "Agent")
    assert (await client.post("/web/crm/meetings/now?task_id=1")).status_code == 404
