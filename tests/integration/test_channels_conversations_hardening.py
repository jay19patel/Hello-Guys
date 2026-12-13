"""Channels, webhook gateway and website chat, checked against Django meta_connector."""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from app.modules.hello_guy_ai.models.ai_models import Message, Thread
from app.modules.webhooks_gateway.exceptions import WebhookNotConfiguredError
from app.modules.webhooks_gateway.services.gateway_service import WebhookGatewayService
from fastapi import FastAPI

SECRET = b"meta_app_secret"


async def _admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    creds = {"username": "chanadmin", "password": "StrongPassword!123"}
    await client.post("/api/v1/auth/register", json=creds)
    login = await client.post("/api/v1/auth/login", json=creds)
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _post_meta(client: httpx.AsyncClient, payload: dict) -> httpx.Response:
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    return await client.post(
        "/api/v1/webhooks/meta", content=raw, headers={"X-Hub-Signature-256": sig}
    )


async def _account(client: httpx.AsyncClient, headers: dict[str, str], **body: object) -> int:
    resp = await client.post("/api/v1/channels/accounts", headers=headers, json=body)
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _wa(value: dict) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "e1", "changes": [{"field": "messages", "value": value}]}],
    }


async def test_meta_signature_failures_counted_and_bad_json_rejected(
    client: httpx.AsyncClient,
) -> None:
    headers = await _admin_headers(client)
    await client.put(
        "/api/v1/channels/config", headers=headers, json={"app_secret": SECRET.decode()}
    )
    bad = await client.post(
        "/api/v1/webhooks/meta", content=b"{}", headers={"X-Hub-Signature-256": "sha256=00"}
    )
    assert bad.status_code == 403
    cfg = await client.get("/api/v1/channels/config", headers=headers)
    assert cfg.json()["signature_failures"] == 1

    raw = b"not json"
    sig = "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
    resp = await client.post(
        "/api/v1/webhooks/meta", content=raw, headers={"X-Hub-Signature-256": sig}
    )
    assert resp.status_code == 422


async def test_unsigned_webhook_refused_when_signature_required() -> None:
    gateway = WebhookGatewayService(
        uow=MagicMock(),
        logs=MagicMock(),
        outbound=MagicMock(),
        event_bus=MagicMock(),
        cipher=MagicMock(),
        secret_lookup=AsyncMock(return_value=("", "")),
        require_signature=True,
    )
    with pytest.raises(WebhookNotConfiguredError):
        await gateway.ingest(provider="meta", account_ref="", headers={}, raw_body=b"{}")


@respx.mock
async def test_whatsapp_media_and_status_receipts(client: httpx.AsyncClient) -> None:
    headers = await _admin_headers(client)
    await client.put(
        "/api/v1/channels/config", headers=headers, json={"app_secret": SECRET.decode()}
    )
    acct = await _account(
        client,
        headers,
        platform="whatsapp",
        name="WA",
        external_account_id="ph1",
        access_token="tok",
        ai_auto_reply=True,
    )
    image = {
        "metadata": {"phone_number_id": "ph1"},
        "messages": [{"id": "wamid.img", "from": "9111", "type": "image", "image": {"id": "m1"}}],
    }
    assert (await _post_meta(client, _wa(image))).status_code == 200
    contacts = (await client.get("/api/v1/channels/contacts", headers=headers)).json()
    cid = contacts[0]["id"]
    msgs = (await client.get(f"/api/v1/channels/contacts/{cid}/messages", headers=headers)).json()
    assert msgs[0]["message_type"] == "image"
    # Media gets no AI reply draft.
    assert (await client.get("/api/v1/channels/approvals", headers=headers)).json() == []

    respx.post("https://graph.facebook.com/v21.0/ph1/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})
    )
    sent = await client.post(
        "/api/v1/channels/send",
        headers=headers,
        json={"account_id": acct, "contact_id": cid, "text": "hello"},
    )
    assert sent.status_code == 201

    def receipt(status: str) -> dict:
        return _wa(
            {
                "metadata": {"phone_number_id": "ph1"},
                "statuses": [{"id": "wamid.out", "status": status, "recipient_id": "9111"}],
            }
        )

    await _post_meta(client, receipt("read"))
    await _post_meta(client, receipt("delivered"))  # late receipt must not downgrade
    msgs = (await client.get(f"/api/v1/channels/contacts/{cid}/messages", headers=headers)).json()
    assert [m["status"] for m in msgs if m["direction"] == "outgoing"] == ["read"]

    too_long = await client.post(
        "/api/v1/channels/send",
        headers=headers,
        json={"account_id": acct, "contact_id": cid, "text": "x" * 4097},
    )
    assert too_long.status_code == 422


@respx.mock
async def test_instagram_comment_auto_dm_private_reply_once_per_user(
    client: httpx.AsyncClient,
) -> None:
    headers = await _admin_headers(client)
    await client.put(
        "/api/v1/channels/config", headers=headers, json={"app_secret": SECRET.decode()}
    )
    acct = await _account(
        client, headers, platform="instagram", name="IG", external_account_id="ig1"
    )
    for media, text in (("", "default dm"), ("post9", "post dm")):
        rule = await client.post(
            "/api/v1/channels/auto-rules",
            headers=headers,
            json={
                "account_id": acct,
                "name": media or "default",
                "media_id": media,
                "reply_text": text,
            },
        )
        assert rule.status_code == 201
    route = respx.post("https://graph.facebook.com/v21.0/me/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "mid.dm"})
    )

    def comment(cid: str, user: str) -> dict:
        val = {
            "id": cid,
            "text": "price?",
            "from": {"id": user, "username": "neha"},
            "media": {"id": "post9"},
        }
        return {
            "object": "instagram",
            "entry": [{"id": "ig1", "changes": [{"field": "comments", "value": val}]}],
        }

    await _post_meta(client, comment("c1", "u1"))
    await _post_meta(client, comment("c2", "u1"))  # same user, same post: no second DM
    await _post_meta(client, comment("c3", "ig1"))  # our own reply: ignored
    assert route.call_count == 1
    sent = json.loads(route.calls[0].request.content)
    assert sent == {"recipient": {"comment_id": "c1"}, "message": {"text": "post dm"}}


@respx.mock
async def test_telegram_requires_bot_secret_and_scopes_updates_per_bot(
    client: httpx.AsyncClient,
) -> None:
    headers = await _admin_headers(client)
    for bot in ("bot_a", "bot_b"):
        await _account(
            client,
            headers,
            platform="telegram",
            name=bot,
            external_account_id=bot,
            access_token="123:SECRETTOKEN",
            webhook_secret=f"s_{bot}",
        )
    update = {
        "update_id": 7,
        "message": {
            "message_id": 1,
            "chat": {"id": 55, "type": "private"},
            "from": {"id": 55, "first_name": "Ravi"},
            "text": "hi",
        },
    }
    no_secret = await client.post("/api/v1/webhooks/telegram/bot_a", json=update)
    assert no_secret.status_code == 403
    unscoped = await client.post(
        "/api/v1/webhooks/telegram",
        json=update,
        headers={"X-Telegram-Bot-Api-Secret-Token": "s_bot_a"},
    )
    assert unscoped.status_code == 403
    for bot in ("bot_a", "bot_b"):
        resp = await client.post(
            f"/api/v1/webhooks/telegram/{bot}",
            json=update,
            headers={"X-Telegram-Bot-Api-Secret-Token": f"s_{bot}"},
        )
        assert resp.status_code == 200 and resp.json()["created"] is True
    contacts = (await client.get("/api/v1/channels/contacts", headers=headers)).json()
    assert len(contacts) == 2  # same update_id on two bots: both kept

    respx.post(url__startswith="https://api.telegram.org/").mock(
        return_value=httpx.Response(400, json={"ok": False, "description": "chat not found"})
    )
    failed = await client.post(
        "/api/v1/channels/send",
        headers=headers,
        json={
            "account_id": contacts[0]["account_id"],
            "contact_id": contacts[0]["id"],
            "text": "hello",
        },
    )
    assert failed.status_code == 502
    assert "SECRETTOKEN" not in failed.text


async def test_public_widget_cannot_touch_staff_threads_and_hides_tool_rows(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    headers = await _admin_headers(client)
    async with test_app.state.session_factory() as session:
        staff = Thread(agent_id="sales_assistant", title="Private", source="chat", user_id=1)
        public = Thread(agent_id="website_assistant", title="Visitor", source="public_widget")
        session.add_all([staff, public])
        await session.flush()
        session.add_all(
            [
                Message(thread_id=public.id, role="user", content="hello"),
                Message(thread_id=public.id, role="tool", content="internal tool output"),
                Message(thread_id=public.id, role="assistant", content=""),
            ]
        )
        await session.commit()
        staff_id, public_id = staff.id, public.id

    base = "/api/v1/ai/public/threads"
    assert (await client.get(f"{base}/{staff_id}/messages")).status_code == 404
    assert (await client.post(f"{base}/{staff_id}/handoff")).status_code == 404
    post = await client.post(f"{base}/{staff_id}/messages", json={"content": "x"})
    assert post.status_code == 404

    transcript = (await client.get(f"{base}/{public_id}/messages")).json()
    assert [m["role"] for m in transcript] == ["user"]

    # Human queue: the visitor's message is stored exactly once.
    assert (await client.post(f"{base}/{public_id}/handoff")).status_code == 200
    queued = await client.post(f"{base}/{public_id}/messages", json={"content": "anyone?"})
    assert queued.json()["mode"] == "human_queue"
    staff_view = await client.get(f"/api/v1/website-chats/{public_id}/messages", headers=headers)
    assert [m["content"] for m in staff_view.json()] == ["hello", "anyone?"]

    inbox = (await client.get("/api/v1/inbox", headers=headers)).json()
    assert [i["id"] for i in inbox] == [public_id]  # staff's own AI chat is not in the inbox
    take = await client.post(f"/api/v1/website-chats/{staff_id}/take", headers=headers)
    assert take.status_code == 404
