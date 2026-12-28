"""Integration tests for Website Chat on /chats/dash, WA/IG/Email leads, and Email/Google Chat."""

import httpx
import respx
from tests.helpers import auth_headers, web_login


def _llm_reply(message: dict[str, object], prompt: int, completion: int) -> httpx.Response:
    usage = {"prompt_tokens": prompt, "completion_tokens": completion}
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})


@respx.mock
async def test_chats_dash_shows_website_sessions_and_daily_volume_channels(
    client: httpx.AsyncClient,
) -> None:
    """/chats/dash shows Website Chat Sessions and Website, Email, and Google Chat in volume."""
    await web_login(client, "dashadmin")
    headers = await auth_headers(client, "dashadmin2")

    # Create a real public website visitor thread + message (AI off -> queued human message)
    start_resp = await client.post(
        "/api/v1/ai/public/threads",
        json={"title": "Riya Patel"},
    )
    assert start_resp.status_code == 201
    thread_id = start_resp.json()["id"]
    msg_resp = await client.post(
        f"/api/v1/ai/public/threads/{thread_id}/messages",
        json={"content": "Hi, I need a website quote"},
    )
    assert msg_resp.status_code == 200

    # Create Email & Google Chat channel accounts and ingest inbound webhooks for both
    email_acct = (
        await client.post(
            "/api/v1/channels/accounts",
            headers=headers,
            json={
                "platform": "email",
                "name": "Support Email",
                "external_account_id": "support@helloguys.test",
            },
        )
    ).json()
    chat_acct = (
        await client.post(
            "/api/v1/channels/accounts",
            headers=headers,
            json={
                "platform": "google_chat",
                "name": "Google Chat (jay@example.com)",
                "external_account_id": "jay@example.com",
                "access_token": "https://chat.googleapis.com/v1/spaces/AAAA123/messages?key=k&token=t",
            },
        )
    ).json()
    respx.post("https://chat.googleapis.com/v1/spaces/AAAA123/messages?key=k&token=t").mock(
        return_value=httpx.Response(200, json={"name": "spaces/AAAA123/messages/m_out_1"})
    )

    wh_email = await client.post(
        "/api/v1/webhooks/email",
        json={
            "from_email": "lead@example.com",
            "sender_name": "Arjun",
            "to": "support@helloguys.test",
            "subject": "Project Inquiry",
            "text": "Can we discuss pricing?",
            "message_id": "em_101",
        },
    )
    assert wh_email.status_code == 200
    assert wh_email.json()["status"] == "processed"

    wh_chat = await client.post(
        "/api/v1/webhooks/google_chat",
        json={
            "account_id": "jay@example.com",
            "space": {"name": "spaces/AAAA123", "displayName": "Meera Patel"},
            "message": {
                "name": "spaces/AAAA123/messages/m_202",
                "text": "Sharing my requirements in Google Chat",
                "sender": {"name": "users/meera", "displayName": "Meera Patel"},
            },
        },
    )
    assert wh_chat.status_code == 200
    assert wh_chat.json()["status"] == "processed"

    # Reply to Google Chat contact from unified inbox
    inbox_items = (await client.get("/api/v1/inbox", headers=headers)).json()
    gchat_item = next(it for it in inbox_items if it.get("source") == "google_chat")
    reply_resp = await client.post(
        "/web/inbox/reply",
        data={
            "kind": "contact",
            "selected_id": str(gchat_item["contact_id"]),
            "text": "Got it Meera, thanks!",
        },
    )
    assert reply_resp.status_code in (200, 303)

    # Verify /chats/dash renders Website Chat Sessions and daily volume channels
    dash = await client.get("/chats/dash?days=30")
    assert dash.status_code == 200
    html = dash.text
    assert 'id="website-chat-sessions"' in html
    assert "Website Chat Sessions (1)" in html
    assert "Riya Patel" in html
    assert "Hi, I need a website quote" in html
    assert f"/chats/inbox?kind=chat&selected_id={thread_id}" in html
    assert "Website <strong" in html
    assert "Email <strong" in html
    assert "Google Chat <strong" in html
    assert '"website":' in html
    assert '"email":' in html
    assert '"google_chat":' in html

    # Verify accounts verify endpoint works for Email and Google Chat
    v_email = await client.post(
        f"/api/v1/channels/accounts/{email_acct['id']}/verify", headers=headers
    )
    assert v_email.status_code == 200
    assert v_email.json()["level"] == "ok"

    v_chat = await client.post(
        f"/api/v1/channels/accounts/{chat_acct['id']}/verify", headers=headers
    )
    assert v_chat.status_code == 200
    assert v_chat.json()["level"] == "ok"


@respx.mock
async def test_website_ai_captures_whatsapp_instagram_and_email_on_lead(
    client: httpx.AsyncClient,
) -> None:
    """website_assistant asks for WA/IG/Email and saves them onto the CRM customer."""
    headers = await auth_headers(client, "ai_lead_admin")
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    await client.post(
        "/api/v1/ai/console/models",
        headers=headers,
        json={
            "name": "gpt-lead-test",
            "kind": "chat",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test-key",
            "is_default": True,
        },
    )

    # Confirm website_assistant blueprint mentions WhatsApp, Instagram, and Email
    from app.modules.hello_guy_ai.engine.agent_registry import DEFAULT_AGENT_BLUEPRINTS

    bp = next(b for b in DEFAULT_AGENT_BLUEPRINTS if b.agent_id == "website_assistant")
    prompt_lower = bp.system_prompt.lower()
    assert "whatsapp" in prompt_lower
    assert "instagram" in prompt_lower
    assert "email" in prompt_lower

    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            _llm_reply(
                {
                    "role": "assistant",
                    "content": "Thanks Karan! I saved your WhatsApp, Instagram, and Email.",
                },
                60,
                15,
            ),
        ]
    )

    start_resp = await client.post("/api/v1/ai/public/threads", json={"title": "Karan Shah"})
    assert start_resp.status_code == 201
    thread_id = start_resp.json()["id"]

    msg_resp = await client.post(
        f"/api/v1/ai/public/threads/{thread_id}/messages",
        json={"content": "I am Karan, WA +919876543210, IG @karanshah_studio, karan@example.com"},
    )
    assert msg_resp.status_code == 200
    assert msg_resp.json()["mode"] == "ai"

    # Check /chats/dash displays the captured WA, IG, and Email on the Website Chat Session
    custs = (await client.get("/api/v1/crm/customers", headers=headers)).json()
    msgs = (await client.get(f"/api/v1/ai/threads/{thread_id}/messages", headers=headers)).json()
    assert len(custs.get("items", [])) >= 1, f"custs={custs} msgs={msgs}"
    await web_login(client, "ai_lead_web")
    dash = await client.get("/chats/dash?days=30")
    assert dash.status_code == 200
    assert "+919876543210" in dash.text
    assert "@karanshah_studio" in dash.text
    assert "karan@example.com" in dash.text


@respx.mock
async def test_google_login_sync_creates_gmail_and_google_chat_channels(
    client: httpx.AsyncClient,
) -> None:
    """POST /web/channels/google-sync creates Gmail & Google Chat channels and syncs spaces."""
    from app.modules.google_workspace.models.google_account import GoogleAccount
    from tests.helpers import app_of

    await web_login(client, "gsync_admin")
    headers = await auth_headers(client, "gsync_admin2")
    app = app_of(client)
    cipher = app.state.cipher

    async with app.state.session_factory() as session:
        session.add(
            GoogleAccount(
                id=1,
                email="founder@helloguys.test",
                client_id="client-id",
                client_secret_encrypted=cipher.encrypt("client-secret"),
                refresh_token_encrypted=cipher.encrypt("1//test-refresh"),
                scopes_json=[
                    "https://www.googleapis.com/auth/gmail.send",
                    "https://www.googleapis.com/auth/chat.spaces.readonly",
                    "https://www.googleapis.com/auth/chat.messages.readonly",
                    "https://www.googleapis.com/auth/chat.messages.create",
                ],
            )
        )
        await session.commit()

    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "ya29.test-access", "expires_in": 3600},
        )
    )

    respx.get("https://chat.googleapis.com/v1/spaces").mock(
        return_value=httpx.Response(
            200,
            json={
                "spaces": [
                    {"name": "spaces/AAA999", "displayName": "Client Support Room"}
                ]
            },
        )
    )
    respx.get("https://chat.googleapis.com/v1/spaces/AAA999/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "messages": [
                    {
                        "name": "spaces/AAA999/messages/msg_1",
                        "text": "Hello from chat.google.com!",
                        "sender": {"name": "users/client_1"},
                    }
                ]
            },
        )
    )

    sync_resp = await client.post("/web/channels/google-sync")
    assert sync_resp.status_code in (200, 303)

    accounts = (await client.get("/api/v1/channels/accounts", headers=headers)).json()
    platforms = {(a["platform"], a["external_account_id"]) for a in accounts}
    assert ("email", "founder@helloguys.test") in platforms
    assert ("google_chat", "founder@helloguys.test") in platforms

    inbox_items = (await client.get("/api/v1/inbox", headers=headers)).json()
    assert any(
        it.get("source") == "google_chat"
        and "Hello from chat.google.com!" in it.get("last_message", "")
        for it in inbox_items
    )
