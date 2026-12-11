"""Integration tests for Phase 3 (Google Workspace) & Phase 4 (CRM only)."""

import httpx
import respx


async def _auth_headers(client: httpx.AsyncClient) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"username": "crmadmin", "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "crmadmin", "password": "StrongPassword!123"},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@respx.mock
async def test_google_sheets_calendar_meet_and_crm_integration(
    client: httpx.AsyncClient,
) -> None:
    headers = await _auth_headers(client)

    # Configure Google Workspace with pre-issued refresh token (encrypted in SQLite).
    cfg = await client.put(
        "/api/v1/google/config",
        headers=headers,
        json={
            "client_id": "test-google-client-id",
            "client_secret": "test-google-secret",
            "refresh_token": "test-refresh-token",
            "email": "founder@helloguys.ai",
        },
    )
    assert cfg.status_code == 200
    assert cfg.json()["is_connected"] is True

    # Mock Google OAuth token refresh + Sheets + Calendar APIs.
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(
            200, json={"access_token": "ya29.test-access", "expires_in": 3600}
        )
    )
    respx.post("https://sheets.googleapis.com/v4/spreadsheets").mock(
        return_value=httpx.Response(
            200,
            json={
                "spreadsheetId": "sheet_abc123",
                "spreadsheetUrl": "https://docs.google.com/spreadsheets/d/sheet_abc123",
            },
        )
    )
    respx.post(
        "https://sheets.googleapis.com/v4/spreadsheets/sheet_abc123/values/Leads!A1:append"
    ).mock(return_value=httpx.Response(200, json={"updates": {"updatedRows": 1}}))
    respx.get(
        "https://sheets.googleapis.com/v4/spreadsheets/sheet_abc123/values/Leads!A1:Z10"
    ).mock(
        return_value=httpx.Response(
            200, json={"values": [["Name", "Email"], ["Priya", "priya@acme.in"]]}
        )
    )
    respx.post("https://www.googleapis.com/calendar/v3/calendars/primary/events").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "gcal_evt_99",
                "htmlLink": "https://calendar.google.com/event?eid=99",
                "hangoutLink": "https://meet.google.com/abc-defg-hij",
            },
        )
    )

    # 1. Create CRM Customer + verify email deduplication.
    c1 = await client.post(
        "/api/v1/crm/customers",
        headers=headers,
        json={
            "name": "Priya Verma",
            "email": "priya@acme.in",
            "phone": "+91 9876543210",
            "company": "Acme Pvt Ltd",
        },
    )
    assert c1.status_code == 201
    customer_id = c1.json()["id"]

    c_dup = await client.post(
        "/api/v1/crm/customers",
        headers=headers,
        json={"name": "Priya Duplicate", "email": "PRIYA@ACME.IN"},
    )
    assert c_dup.status_code == 201
    assert c_dup.json()["id"] == customer_id

    # 2. Schedule CRM Meeting auto-creating Google Calendar + Google Meet link.
    meeting = await client.post(
        "/api/v1/crm/meetings",
        headers=headers,
        json={
            "title": "Acme AI Discovery Call",
            "customer_id": customer_id,
            "start_at": "2026-12-12T10:00:00+05:30",
            "end_at": "2026-12-12T10:30:00+05:30",
            "attendees": ["priya@acme.in"],
            "sync_to_google": True,
            "with_google_meet": True,
        },
    )
    assert meeting.status_code == 201
    assert meeting.json()["google_event_id"] == "gcal_evt_99"
    assert meeting.json()["meet_url"] == "https://meet.google.com/abc-defg-hij"

    # 3. Upload & parse VTT transcript.
    tr = await client.post(
        f"/api/v1/crm/meetings/{meeting.json()['id']}/transcript",
        headers=headers,
        json={
            "raw_text": (
                "WEBVTT\n\nPriya: Need a CRM and Google Meet agent.\nAdmin: Let's scope it."
            )
        },
    )
    assert tr.status_code == 201
    assert len(tr.json()["segments_json"]) == 2

    # 4. Create Google Sheet + append + read.
    sheet = await client.post(
        "/api/v1/google/sheets",
        headers=headers,
        json={
            "title": "CRM Leads Tracker",
            "sheet_names": ["Leads"],
            "headers": ["Name", "Email"],
            "customer_id": customer_id,
        },
    )
    assert sheet.status_code == 201
    assert sheet.json()["google_id"] == "sheet_abc123"

    vals = await client.get(
        "/api/v1/google/sheets/sheet_abc123/values",
        headers=headers,
        params={"range_name": "Leads!A1:Z10"},
    )
    assert vals.status_code == 200
    assert vals.json()["values"][1] == ["Priya", "priya@acme.in"]

    # 5. CRM Opportunity + Milestone + Analytics.
    opp = await client.post(
        "/api/v1/crm/opportunities",
        headers=headers,
        json={
            "customer_name": "Priya Verma",
            "email": "priya@acme.in",
            "title": "FastAPI AI Agent Rollout",
            "estimated_value": "150000",
        },
    )
    assert opp.status_code == 201
    assert opp.json()["customer_id"] == customer_id

    analytics = await client.get("/api/v1/crm/analytics", headers=headers)
    assert analytics.status_code == 200
    assert analytics.json()["total_customers"] == 1
    assert analytics.json()["scheduled_meetings"] == 1


@respx.mock
async def test_google_connection_test_endpoint(client: httpx.AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={"username": "gadmin", "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "gadmin", "password": "StrongPassword!123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # Before configuring credentials, /google/test returns ok=False cleanly.
    unconfigured = await client.post("/api/v1/google/test", headers=headers)
    assert unconfigured.status_code == 200
    assert unconfigured.json()["ok"] is False

    await client.put(
        "/api/v1/google/config",
        headers=headers,
        json={
            "client_id": "test-client",
            "client_secret": "test-secret",
            "refresh_token": "test-refresh",
            "calendar_id": "primary",
        },
    )
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3600})
    )
    respx.get("https://www.googleapis.com/oauth2/v2/userinfo").mock(
        return_value=httpx.Response(200, json={"email": "founder@helloguys.ai"})
    )
    respx.get("https://www.googleapis.com/calendar/v3/calendars/primary").mock(
        return_value=httpx.Response(200, json={"id": "primary", "summary": "Hello Guys Primary"})
    )

    ok_resp = await client.post("/api/v1/google/test", headers=headers)
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["ok"] is True
    assert body["email"] == "founder@helloguys.ai"
    assert body["calendar_summary"] == "Hello Guys Primary"
