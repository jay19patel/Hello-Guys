"""Regression tests for the CRM / PMS / Google Workspace port audit (Django parity fixes)."""

import httpx
import respx
from app.modules.crm.services.meeting_service import TranscriptParser

PASSWORD = "StrongPassword!123"


async def _login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _admin_and_agent(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, str]]:
    await client.post("/api/v1/auth/register", json={"username": "boss", "password": PASSWORD})
    admin = await _login(client, "boss")
    created = await client.post(
        "/api/v1/auth/register",
        headers=admin,
        json={"username": "agent1", "password": PASSWORD, "role": "Agent"},
    )
    assert created.status_code == 201, created.text
    return admin, await _login(client, "agent1")


def test_transcript_parser_matches_django() -> None:
    raw = (
        "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Asha>Hello there</v>\n\n"
        "00:00:05,000 --> 00:00:07,000\nRavi: Hi Asha\n\n"
        "[00:12] Asha: Budget is 5L\nand timeline is May\n"
        "https://example.com/x\n"
    )
    segs = TranscriptParser().parse(raw)
    assert segs[0] == {"speaker": "Asha", "timestamp": "00:00:01", "text": "Hello there"}
    assert segs[1] == {"speaker": "Ravi", "timestamp": "00:00:05", "text": "Hi Asha"}
    # Untimed continuation lines (and URLs) merge into the previous speaker's segment.
    assert segs[2]["timestamp"] == "00:12"
    assert segs[2]["text"] == "Budget is 5L and timeline is May https://example.com/x"
    assert len(segs) == 3


async def test_pms_project_visibility_and_task_rules(client: httpx.AsyncClient) -> None:
    admin, agent = await _admin_and_agent(client)
    proj = await client.post("/api/v1/pms/projects", headers=admin, json={"name": "Secret"})
    pid = proj.json()["id"]
    task = await client.post(
        f"/api/v1/pms/projects/{pid}/tasks", headers=admin, json={"title": "T"}
    )
    tid = task.json()["id"]

    # Agent is neither owner nor member: every project/task route must 404 (no IDOR).
    for path in ("tasks", "board", "milestones"):
        r = await client.get(f"/api/v1/pms/projects/{pid}/{path}", headers=agent)
        assert r.status_code == 404, path
    assert (
        await client.patch(f"/api/v1/pms/tasks/{tid}", headers=agent, json={"status": "done"})
    ).status_code == 404
    log = await client.post(
        f"/api/v1/pms/tasks/{tid}/time-logs",
        headers=agent,
        json={"hours": "1", "logged_date": "2026-01-01"},
    )
    assert log.status_code == 404

    # Time logs are bounded like Django (0.05..24h).
    too_many = await client.post(
        f"/api/v1/pms/tasks/{tid}/time-logs",
        headers=admin,
        json={"hours": "25", "logged_date": "2026-01-01"},
    )
    assert too_many.status_code == 422

    # Subtask makes its parent a group; group rows stay off the Kanban board.
    sub = await client.post(
        f"/api/v1/pms/projects/{pid}/tasks", headers=admin, json={"title": "S", "parent_id": tid}
    )
    assert sub.status_code == 201
    board = (await client.get(f"/api/v1/pms/projects/{pid}/board", headers=admin)).json()
    assert [t["title"] for t in board["open"]] == ["S"]

    # completed_at is cleared when a done task is reopened.
    sid = sub.json()["id"]
    done = await client.patch(f"/api/v1/pms/tasks/{sid}", headers=admin, json={"status": "done"})
    assert done.json()["completed_at"] is not None
    reopened = await client.patch(
        f"/api/v1/pms/tasks/{sid}", headers=admin, json={"status": "open"}
    )
    assert reopened.json()["completed_at"] is None

    # Parent must exist in the same project.
    other = await client.post("/api/v1/pms/projects", headers=admin, json={"name": "Other"})
    foreign = await client.post(
        f"/api/v1/pms/projects/{other.json()['id']}/tasks", headers=admin, json={"title": "F"}
    )
    moved = await client.patch(
        f"/api/v1/pms/tasks/{sid}", headers=admin, json={"parent_id": foreign.json()["id"]}
    )
    assert moved.status_code == 404


async def test_crm_dedup_won_value_billing_and_public_lead(client: httpx.AsyncClient) -> None:
    admin, _agent = await _admin_and_agent(client)
    c1 = await client.post(
        "/api/v1/crm/customers",
        headers=admin,
        json={"name": "Asha", "email": "asha@x.in", "phone": "+91 98765 43210"},
    )
    # Same number, different email -> different person (Django match_customer rule).
    c2 = await client.post(
        "/api/v1/crm/customers",
        headers=admin,
        json={"name": "Ravi", "email": "ravi@x.in", "phone": "9876543210"},
    )
    assert c2.json()["id"] != c1.json()["id"]
    # Same number, no email -> same customer.
    c3 = await client.post(
        "/api/v1/crm/customers", headers=admin, json={"name": "A", "phone": "09876543210"}
    )
    assert c3.json()["id"] == c1.json()["id"]

    # Public lead: minimal ack, and it never backfills the existing customer.
    lead = await client.post(
        "/api/v1/crm/public/leads",
        json={"customer_name": "X", "title": "Site", "email": "ravi@x.in", "company": "Evil"},
    )
    assert lead.status_code == 201
    assert set(lead.json()) == {"status", "inquiry_id", "message"}
    ravi = await client.get(f"/api/v1/crm/customers/{c2.json()['id']}", headers=admin)
    assert ravi.json()["company"] == ""

    bad_service = await client.post(
        "/api/v1/crm/opportunities",
        headers=admin,
        json={"customer_name": "Asha", "title": "T", "service_id": 999},
    )
    assert bad_service.status_code == 422
    bad_money = await client.post(
        "/api/v1/crm/opportunities",
        headers=admin,
        json={"customer_name": "Asha", "title": "T", "estimated_value": "-5"},
    )
    assert bad_money.status_code == 422

    opp = await client.post(
        "/api/v1/crm/opportunities",
        headers=admin,
        json={"customer_name": "Asha", "email": "asha@x.in", "title": "Deal"},
    )
    oid = opp.json()["id"]
    # First proposal prices an unpriced deal; currency defaults to the deal's.
    prop = await client.post(
        "/api/v1/crm/proposals", headers=admin, json={"opportunity_id": oid, "amount": "1000.50"}
    )
    assert prop.json()["currency"] == "INR"
    won = await client.patch(
        f"/api/v1/crm/opportunities/{oid}/status", headers=admin, json={"status": "won"}
    )
    assert won.json()["won_value"] == "1000.50"

    ms = await client.post(
        "/api/v1/crm/milestones",
        headers=admin,
        json={"opportunity_id": oid, "amount": "400", "due_date": "2020-01-01"},
    )
    analytics = (await client.get("/api/v1/crm/analytics", headers=admin)).json()
    assert analytics["pipeline_by_stage"]["won"]["estimated_value"] == "1000.50"
    assert analytics["payments"] == {"collected": "0.00", "pending": "400.00", "overdue": "400.00"}
    await client.post(f"/api/v1/crm/milestones/{ms.json()['id']}/paid", headers=admin)
    analytics = (await client.get("/api/v1/crm/analytics", headers=admin)).json()
    assert analytics["payments"]["collected"] == "400.00"


@respx.mock
async def test_crm_meeting_validation_transcript_and_invites(client: httpx.AsyncClient) -> None:
    admin, _agent = await _admin_and_agent(client)
    await client.put(
        "/api/v1/google/config",
        headers=admin,
        json={"client_id": "cid-1", "client_secret": "s", "refresh_token": "r"},
    )
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
    )
    cal = respx.post("https://www.googleapis.com/calendar/v3/calendars/primary/events").mock(
        return_value=httpx.Response(200, json={"id": "e1", "hangoutLink": "https://meet/x"})
    )
    cust = await client.post("/api/v1/crm/customers", headers=admin, json={"name": "Asha"})
    other = await client.post(
        "/api/v1/crm/opportunities", headers=admin, json={"customer_name": "Ravi", "title": "R"}
    )
    base = {"title": "Kickoff", "start_at": "2026-01-01T10:00:00", "end_at": "2026-01-01T11:00:00"}

    assert (
        await client.post("/api/v1/crm/meetings", headers=admin, json={**base, "customer_id": 999})
    ).status_code == 404
    mismatch = await client.post(
        "/api/v1/crm/meetings",
        headers=admin,
        json={**base, "customer_id": cust.json()["id"], "opportunity_id": other.json()["id"]},
    )
    assert mismatch.status_code == 422
    bad_guest = await client.post(
        "/api/v1/crm/meetings", headers=admin, json={**base, "attendees": ["not-an-email"]}
    )
    assert bad_guest.status_code == 422

    ok = await client.post(
        "/api/v1/crm/meetings",
        headers=admin,
        json={**base, "customer_id": cust.json()["id"], "attendees": ["G@X.in"]},
    )
    assert ok.status_code == 201, ok.text
    # Naive times are read in the meeting timezone (Asia/Kolkata, +05:30).
    assert ok.json()["start_at"].startswith("2026-01-01T04:30:00")
    assert cal.calls.last.request.url.params["sendUpdates"] == "all"

    mid = ok.json()["id"]
    blank = await client.post(
        f"/api/v1/crm/meetings/{mid}/transcript", headers=admin, json={"raw_text": "   "}
    )
    assert blank.status_code == 422
