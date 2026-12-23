"""Integration tests for default-off AI master switch, Hub status panel, and Manual Mode."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx
from app.modules.workspace_ops.services.audit_job_service import (
    run_sync_cms_knowledge,
)
from fastapi import FastAPI
from tests.helpers import auth_headers, web_login


async def _bootstrap_admin_session(client: httpx.AsyncClient) -> dict[str, str]:
    return await web_login(client, "hubadmin")


async def test_ai_defaults_off_and_manual_mode_hides_ui_and_blocks_ai_flows(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    headers = await _bootstrap_admin_session(client)

    # 1. Default state on fresh DB is AI OFF.
    cfg = await client.get("/api/v1/ai/console/settings", headers=headers)
    assert cfg.status_code == 200
    assert cfg.json()["ai_enabled"] is False

    status_resp = await client.get("/api/v1/ai/console/system-status?probe=false", headers=headers)
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["ai_enabled"] is False
    for comp in ("ai", "voice", "tts", "stt", "agents"):
        assert status_data["components"][comp]["status"] == "off"

    # 2. Hub shows Manual Mode status & toggle, and omits AI Orb, Voice Call, and AI nav/cards.
    hub = await client.get("/")
    assert hub.status_code == 200
    assert "AI features are off" in hub.text
    assert "Turn AI ON" in hub.text
    assert "hg-live-start" not in hub.text
    assert "live-meeting.js" not in hub.text
    assert "ai-orb" not in hub.text
    assert "AI Agents &amp; Live Monitor" not in hub.text

    # 3. Settings hides AI sections 1-4 while keeping Master Switch & Google Workspace visible.
    settings_page = await client.get("/settings/ai")
    assert settings_page.status_code == 200
    assert "Turn AI ON" in settings_page.text
    assert "Business Google Account" in (await client.get("/settings/team")).text
    assert "AI Models (LiteLLM Registry)" not in settings_page.text
    assert "Voice, Whisper STT &amp; Realtime Calling" not in settings_page.text

    # 4. AI SSR pages redirect cleanly to / when AI is OFF.
    for path in ("/ai/chat", "/ai/agents", "/ai/dash"):
        resp = await client.get(path, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"

    # 5. AI API endpoints return 503 ai.disabled.
    for method, path in (
        ("GET", "/api/v1/ai/agents"),
        ("POST", "/api/v1/ai/threads"),
        ("POST", "/api/v1/ai/meeting/ask"),
        ("POST", "/api/v1/ai/voice/speak"),
        ("GET", "/api/v1/ai/console/models"),
    ):
        resp = await client.request(method, path, headers=headers, json={})
        assert resp.status_code == 503, f"Expected 503 for {method} {path}, got {resp.status_code}"
        assert resp.json()["error"]["code"] == "ai.disabled"

    # 6. Public website widget works in manual human_queue mode without any LLM.
    pub = await client.post("/api/v1/ai/public/threads", json={"title": "Manual Visitor"})
    assert pub.status_code == 201
    pub_tid = pub.json()["id"]
    msg = await client.post(
        f"/api/v1/ai/public/threads/{pub_tid}/messages",
        json={"content": "Need pricing manually"},
    )
    assert msg.status_code == 200
    assert msg.json() == {"ok": True, "mode": "human_queue", "reply": None}

    # 7. Inbound channel webhook skips PendingAIReply creation when AI is OFF.
    await client.put(
        "/api/v1/channels/config",
        headers=headers,
        json={"verify_token": "v123", "app_secret": "sec123"},
    )
    await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "whatsapp",
            "name": "Manual WA",
            "external_account_id": "wa_manual_1",
            "access_token": "tok",
            "ai_auto_reply": True,
            "ai_require_approval": True,
        },
    )
    payload = json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "e1",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "wa_manual_1"},
                                "contacts": [{"wa_id": "91111", "profile": {"name": "Sam"}}],
                                "messages": [
                                    {"id": "w1", "from": "91111", "text": {"body": "Hello"}}
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    ).encode("utf-8")
    sig = "sha256=" + hmac.new(b"sec123", payload, hashlib.sha256).hexdigest()
    hook = await client.post(
        "/api/v1/webhooks/meta",
        content=payload,
        headers={"X-Hub-Signature-256": sig},
    )
    assert hook.status_code == 200
    assert (await client.get("/api/v1/channels/approvals", headers=headers)).json() == []

    # 8. Background AI worker tasks skip cleanly when AI is OFF.
    async with test_app.state.session_factory() as session:
        assert "Skipped" in await run_sync_cms_knowledge(session)


async def test_hub_switch_toggles_ai_on_and_off_and_enforces_admin_only(
    client: httpx.AsyncClient,
) -> None:
    admin_headers = await _bootstrap_admin_session(client)

    # Non-admin Agent cannot toggle the AI switch.
    staff_headers = await auth_headers(client, "staff1", "Agent")
    assert (
        await client.patch(
            "/api/v1/ai/console/settings", headers=staff_headers, json={"ai_enabled": True}
        )
    ).status_code == 403

    # Admin turns AI ON via the Hub toggle route.
    on_resp = await client.post(
        "/web/hub/ai-toggle",
        data={"enabled": "1", "return_to": "/"},
        follow_redirects=False,
    )
    assert on_resp.status_code == 303
    assert on_resp.headers["location"] == "/"

    hub_on = await client.get("/")
    assert hub_on.status_code == 200
    assert "AI &amp; Voice Systems Status" in hub_on.text
    assert "Turn AI OFF (Manual)" in hub_on.text
    assert "hg-live-start" in hub_on.text
    assert "live-meeting.js" in hub_on.text
    assert "ai-orb" in hub_on.text

    status_on = await client.get(
        "/api/v1/ai/console/system-status?probe=false", headers=admin_headers
    )
    assert status_on.status_code == 200
    sdata = status_on.json()
    assert sdata["ai_enabled"] is True
    assert set(sdata["components"]) == {"ai", "voice", "tts", "stt", "agents"}

    # Admin turns AI back OFF via the Hub toggle route.
    off_resp = await client.post(
        "/web/hub/ai-toggle",
        data={"enabled": "0", "return_to": "/"},
        follow_redirects=False,
    )
    assert off_resp.status_code == 303
    assert (await client.get("/api/v1/ai/agents", headers=admin_headers)).status_code == 503
