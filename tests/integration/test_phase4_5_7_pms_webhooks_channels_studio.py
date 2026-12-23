"""Integration tests for PMS, Webhooks Gateway, Channels, & Conversations."""

import hashlib
import hmac
import json

import httpx
import respx
from tests.helpers import auth_headers


async def _admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    return await auth_headers(client, "opsadmin")


async def test_pms_tree_cycle_check_kanban_and_timelogs(client: httpx.AsyncClient) -> None:
    headers = await _admin_headers(client)

    proj = await client.post(
        "/api/v1/pms/projects",
        headers=headers,
        json={"name": "Portal Rewrite", "budget": "250000"},
    )
    assert proj.status_code == 201
    pid = proj.json()["id"]

    tree = await client.post(
        f"/api/v1/pms/projects/{pid}/tasks/tree",
        headers=headers,
        json=[
            {
                "title": "Backend Phase",
                "expected_hours": "20",
                "children": [{"title": "Build API", "expected_hours": "12"}],
            }
        ],
    )
    assert tree.status_code == 201
    assert len(tree.json()) == 2
    parent_id, child_id = tree.json()[0]["id"], tree.json()[1]["id"]

    # Cycle guard rejects assigning child as parent of parent.
    cycle = await client.patch(
        f"/api/v1/pms/tasks/{parent_id}", headers=headers, json={"parent_id": child_id}
    )
    assert cycle.status_code == 422

    # Transition child task -> working (stamps started_at) and log hours.
    working = await client.patch(
        f"/api/v1/pms/tasks/{child_id}", headers=headers, json={"status": "working"}
    )
    assert working.status_code == 200
    assert working.json()["started_at"] is not None

    log = await client.post(
        f"/api/v1/pms/tasks/{child_id}/time-logs",
        headers=headers,
        json={"hours": "3.5", "note": "Implemented router", "logged_date": "2026-12-10"},
    )
    assert log.status_code == 201

    board = await client.get(f"/api/v1/pms/projects/{pid}/board", headers=headers)
    assert board.status_code == 200
    assert len(board.json()["working"]) == 1
    assert float(board.json()["working"][0]["actual_hours"]) == 3.5


@respx.mock
async def test_webhooks_gateway_channels_approvals_and_inbox(
    client: httpx.AsyncClient,
) -> None:
    headers = await _admin_headers(client)
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})

    # 1. Configure channel global secret & WhatsApp account with AI approval queue enabled.
    await client.put(
        "/api/v1/channels/config",
        headers=headers,
        json={"verify_token": "verify_me_123", "app_secret": "meta_app_secret"},
    )
    acct = await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "whatsapp",
            "name": "Main WA",
            "external_account_id": "wa_phone_99",
            "access_token": "wa_access_token",
            "ai_auto_reply": True,
            "ai_require_approval": True,
        },
    )
    assert acct.status_code == 201

    # 2. Verify Meta GET webhook challenge.
    challenge = await client.get(
        "/api/v1/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify_me_123",
            "hub.challenge": "987654",
        },
    )
    assert challenge.status_code == 200
    assert challenge.text == "987654"

    # 3. Signed WhatsApp webhook creates Contact + Message + PendingAIReply; bad sig fails 403.
    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "entry_1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "wa_phone_99"},
                            "contacts": [{"wa_id": "919876543210", "profile": {"name": "Neha"}}],
                            "messages": [
                                {"id": "wamid.1", "from": "919876543210", "text": {"body": "Hi!"}}
                            ],
                        },
                    }
                ],
            }
        ],
    }
    raw_body = json.dumps(wa_payload).encode("utf-8")
    bad_sig_resp = await client.post(
        "/api/v1/webhooks/meta",
        content=raw_body,
        headers={"X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert bad_sig_resp.status_code == 403

    good_sig = "sha256=" + hmac.new(b"meta_app_secret", raw_body, hashlib.sha256).hexdigest()
    good_resp = await client.post(
        "/api/v1/webhooks/meta",
        content=raw_body,
        headers={"X-Hub-Signature-256": good_sig},
    )
    assert good_resp.status_code == 200
    assert good_resp.json()["created"] is True

    # 4. PendingAIReply exists -> approve & mock Graph API outbound send.
    approvals = await client.get("/api/v1/channels/approvals", headers=headers)
    assert len(approvals.json()) == 1
    pending_id = approvals.json()[0]["id"]

    respx.post("https://graph.facebook.com/v21.0/wa_phone_99/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out.1"}]})
    )
    approved = await client.post(
        f"/api/v1/channels/approvals/{pending_id}",
        headers=headers,
        json={"decision": "approve", "edited_text": "Hello Neha! How can we help?"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    # Second approval attempt must return 409 conflict (CAS guard).
    double_approve = await client.post(
        f"/api/v1/channels/approvals/{pending_id}",
        headers=headers,
        json={"decision": "approve"},
    )
    assert double_approve.status_code == 409

    # 5. Unified Inbox lists the WhatsApp conversation.
    inbox = await client.get("/api/v1/inbox", headers=headers)
    assert inbox.status_code == 200
    assert any(item["source"] == "whatsapp" for item in inbox.json())
