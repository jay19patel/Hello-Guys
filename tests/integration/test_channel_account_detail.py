"""Integration tests for channel accounts, live verification, and Instagram Reels/Posts."""

import hashlib
import hmac
import json

import httpx
import respx


async def _bootstrap_ssr_admin(client: httpx.AsyncClient) -> dict[str, str]:
    resp = await client.post(
        "/login",
        data={
            "mode": "bootstrap",
            "username": "chanowner",
            "email": "chanowner@helloguys.local",
            "full_name": "Channel Owner",
            "password": "StrongPassword123!",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    me = await client.post(
        "/api/v1/auth/login",
        json={"username": "chanowner", "password": "StrongPassword123!"},
    )
    return {"Authorization": f"Bearer {me.json()['access_token']}"}


def _signed_meta_headers(secret: bytes, payload: dict) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": sig}


@respx.mock
async def test_channel_account_list_click_detail_verify_and_instagram_reels(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_ssr_admin(client)
    secret = b"meta_test_secret"
    await client.put(
        "/api/v1/channels/config",
        headers=headers,
        json={"app_secret": secret.decode(), "verify_token": "hg_verify_token"},
    )

    # 1. Connect Instagram account via SSR form -> redirects directly to /channels/accounts/{id}
    create_resp = await client.post(
        "/web/channels/accounts",
        data={
            "platform": "instagram",
            "name": "NJ Studio IG",
            "external_account_id": "178414001",
            "access_token": "EAAG_TEST_TOKEN_SECRET",
            "verify_token": "",
        },
        headers={"HX-Request": "true"},
    )
    assert create_resp.status_code == 200
    detail_url = create_resp.headers["hx-redirect"]
    assert detail_url.startswith("/channels/accounts/")
    ig_id = int(detail_url.rsplit("/", maxsplit=1)[-1])

    # 2. Channels Accounts list renders clickable link + quick verify action
    respx.get("https://graph.facebook.com/v21.0/debug_token").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "type": "PAGE",
                    "is_valid": True,
                    "expires_at": 0,
                    "scopes": [
                        "instagram_basic",
                        "instagram_manage_messages",
                        "instagram_manage_comments",
                        "pages_manage_metadata",
                    ],
                }
            },
        )
    )
    list_page = await client.get("/channels?tab=accounts")
    assert list_page.status_code == 200
    assert f'href="/channels/accounts/{ig_id}"' in list_page.text
    assert "NJ Studio IG" in list_page.text

    # 3. Mock Instagram Graph API profile & media (Reels + Posts) + identity verify
    respx.get("https://graph.facebook.com/v21.0/178414001").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "178414001",
                "username": "njtechstudio",
                "name": "NJ Tech Studio",
                "profile_picture_url": "https://cdn.example.com/avatar.jpg",
                "followers_count": 4820,
                "follows_count": 310,
                "media_count": 42,
                "biography": "AI Agents & Product Engineering",
            },
        )
    )
    respx.get("https://graph.facebook.com/v21.0/178414001/media").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "media_reel_1",
                        "caption": "Comment AI for the workflow link!",
                        "media_type": "VIDEO",
                        "media_product_type": "REELS",
                        "thumbnail_url": "https://cdn.example.com/reel1.jpg",
                        "permalink": "https://www.instagram.com/reel/ABC123/",
                        "timestamp": "2026-12-10T10:00:00+0000",
                        "like_count": 215,
                        "comments_count": 34,
                    },
                    {
                        "id": "media_post_2",
                        "caption": "Carousel breakdown",
                        "media_type": "CAROUSEL_ALBUM",
                        "media_url": "https://cdn.example.com/post2.jpg",
                        "permalink": "https://www.instagram.com/p/XYZ789/",
                        "timestamp": "2026-12-09T08:00:00+0000",
                        "like_count": 98,
                        "comments_count": 12,
                    },
                ],
                "paging": {
                    "cursors": {"before": "CURSOR_PREV_1", "after": "CURSOR_NEXT_1"},
                    "previous": "https://graph.facebook.com/...prev",
                    "next": "https://graph.facebook.com/...next",
                },
            },
        )
    )

    # 4. Open Instagram account detail page -> collapsible by default, renders media & cursors
    detail_page = await client.get(detail_url)
    assert detail_page.status_code == 200
    assert "@njtechstudio" in detail_page.text
    assert "4820" in detail_page.text
    assert "Comment AI for the workflow link!" in detail_page.text
    assert "Carousel breakdown" in detail_page.text
    assert "CURSOR_NEXT_1" in detail_page.text
    assert "open: false, kind: 'all'" in detail_page.text

    paged = await client.get(f"{detail_url}?after=CURSOR_NEXT_1&media_limit=6")
    assert paged.status_code == 200
    assert "open: true, kind: 'all'" in paged.text
    assert "CURSOR_PREV_1" in paged.text

    # 5. Verify Connection via SSR HTMX & REST API
    verify_ssr = await client.post(
        f"/web/channels/accounts/{ig_id}/verify",
        data={"return_to": "detail"},
        headers={"HX-Request": "true"},
    )
    assert verify_ssr.status_code == 200
    assert "Connected as @njtechstudio" in verify_ssr.text
    assert "Connection verified" in verify_ssr.text

    verify_api = await client.post(f"/api/v1/channels/accounts/{ig_id}/verify", headers=headers)
    assert verify_api.status_code == 200
    assert verify_api.json()["level"] == "ok"
    assert verify_api.json()["account"]["token_health"] == "ok"

    # 6. Save per-post Auto-DM rule on Reel with keywords & public reply, then ingest comment
    rule_resp = await client.post(
        f"/web/channels/accounts/{ig_id}/autorules",
        data={
            "media_id": "media_reel_1",
            "action": "save",
            "is_active": "on",
            "reply_text": "Sent you the AI workflow link!",
            "keywords": "ai, link",
            "public_reply": "Check your DM!",
        },
        headers={"HX-Request": "true"},
    )
    assert rule_resp.status_code == 200

    dm_route = respx.post("https://graph.facebook.com/v21.0/me/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "mid.dm.reel1"})
    )
    public_route = respx.post("https://graph.facebook.com/v21.0/comment_99/replies").mock(
        return_value=httpx.Response(200, json={"id": "reply_99"})
    )
    raw, sig_headers = _signed_meta_headers(
        secret,
        {
            "object": "instagram",
            "entry": [
                {
                    "id": "178414001",
                    "changes": [
                        {
                            "field": "comments",
                            "value": {
                                "id": "comment_99",
                                "text": "Please send AI!",
                                "from": {"id": "ig_user_7", "username": "arjun_dev"},
                                "media": {"id": "media_reel_1"},
                            },
                        }
                    ],
                }
            ],
        },
    )
    hook_resp = await client.post("/api/v1/webhooks/meta", content=raw, headers=sig_headers)
    assert hook_resp.status_code == 200
    assert dm_route.call_count == 1
    assert public_route.call_count == 1

    # 7. Reload detail page & REST stats -> reflects updated contacts, messages & activity
    stats_api = await client.get(f"/api/v1/channels/accounts/{ig_id}", headers=headers)
    assert stats_api.status_code == 200
    assert stats_api.json()["stats"]["total_contacts"] == 1
    assert stats_api.json()["stats"]["incoming_messages"] == 1
    assert stats_api.json()["stats"]["outgoing_messages"] == 1
    assert stats_api.json()["stats"]["autodm_sent"] == 1

    refreshed = await client.get(detail_url)
    assert "arjun_dev" in refreshed.text
    assert "Please send AI!" in refreshed.text

    ig_snap = await client.get(f"/api/v1/channels/accounts/{ig_id}/instagram", headers=headers)
    assert ig_snap.status_code == 200
    assert ig_snap.json()["profile"]["username"] == "njtechstudio"
    assert len(ig_snap.json()["media"]) == 2

    # 8. Remove custom Reel rule cleanly
    rem_resp = await client.post(
        f"/web/channels/accounts/{ig_id}/autorules",
        data={"media_id": "media_reel_1", "action": "remove"},
        headers={"HX-Request": "true"},
    )
    assert rem_resp.status_code == 200

    # 9. Edit credentials & AI toggles without blanking token, and deactivate with history
    edit_resp = await client.post(
        f"/web/channels/accounts/{ig_id}/edit",
        data={
            "name": "NJ Studio IG Primary",
            "external_account_id": "178414001",
            "access_token": "",
            "verify_token": "custom_vt",
            "is_active": "on",
        },
        headers={"HX-Request": "true"},
    )
    assert edit_resp.status_code == 200

    ai_resp = await client.post(
        f"/web/channels/accounts/{ig_id}/ai-settings",
        data={"ai_auto_reply": "on", "ai_require_approval": "on"},
        headers={"HX-Request": "true"},
    )
    assert ai_resp.status_code == 200

    del_resp = await client.delete(f"/api/v1/channels/accounts/{ig_id}", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["outcome"] == "deactivated"

    # SSR Delete Permanently removes the paused account even with message/contact history
    perm_del = await client.post(
        f"/web/channels/accounts/{ig_id}/delete?force=true",
        headers={"HX-Request": "true"},
    )
    assert perm_del.status_code == 200
    assert perm_del.headers["hx-redirect"] == "/channels?tab=accounts"
    after_del = await client.get(f"/api/v1/channels/accounts/{ig_id}", headers=headers)
    assert after_del.status_code == 404


@respx.mock
async def test_verify_handles_missing_scopes_error_190_and_telegram(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_ssr_admin(client)

    wa = await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "whatsapp",
            "name": "Support WA",
            "external_account_id": "wa_555",
            "access_token": "WA_SECRET_TOK",
        },
    )
    assert wa.status_code == 201
    wa_id = wa.json()["id"]

    # Missing required whatsapp_business_management scope -> warn
    respx.get("https://graph.facebook.com/v21.0/debug_token").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "type": "SYSTEM_USER",
                    "is_valid": True,
                    "expires_at": 0,
                    "scopes": ["whatsapp_business_messaging"],
                }
            },
        )
    )
    respx.get("https://graph.facebook.com/v21.0/wa_555").mock(
        return_value=httpx.Response(
            200,
            json={
                "verified_name": "Hello Guys 🚀 — Studio",
                "display_phone_number": "+91 99999 00000",
            },
        )
    )
    ssr_unicode = await client.post(
        f"/web/channels/accounts/{wa_id}/verify",
        data={"return_to": "detail"},
        headers={"HX-Request": "true"},
    )
    assert ssr_unicode.status_code == 200
    assert "Hello Guys 🚀 — Studio" in ssr_unicode.text

    warn_res = await client.post(f"/api/v1/channels/accounts/{wa_id}/verify", headers=headers)
    assert warn_res.status_code == 200
    assert warn_res.json()["level"] == "warn"
    assert "whatsapp_business_management" in warn_res.json()["message"]

    # Invalid Meta token -> error
    respx.get("https://graph.facebook.com/v21.0/debug_token").mock(
        return_value=httpx.Response(
            400,
            json={"error": {"code": 190, "message": "Invalid OAuth access token."}},
        )
    )
    bad_res = await client.post(f"/api/v1/channels/accounts/{wa_id}/verify", headers=headers)
    assert bad_res.status_code == 200
    assert bad_res.json()["level"] == "error"
    assert bad_res.json()["account"]["token_is_valid"] is False

    # Telegram verification checks getMe & getWebhookInfo without leaking token
    tg = await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "telegram",
            "name": "Support TG",
            "external_account_id": "support_bot",
            "access_token": "999:TGSECRETTOKEN",
            "webhook_secret": "tg_wh_sec",
        },
    )
    tg_id = tg.json()["id"]
    respx.post("https://api.telegram.org/bot999:TGSECRETTOKEN/getMe").mock(
        return_value=httpx.Response(
            200, json={"ok": True, "result": {"username": "hg_support_bot"}}
        )
    )
    respx.post("https://api.telegram.org/bot999:TGSECRETTOKEN/getWebhookInfo").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"url": ""}})
    )
    tg_res = await client.post(f"/api/v1/channels/accounts/{tg_id}/verify", headers=headers)
    assert tg_res.status_code == 200
    assert tg_res.json()["level"] == "warn"
    assert "@hg_support_bot" in tg_res.json()["message"]
    assert "TGSECRETTOKEN" not in tg_res.text

    # Empty Telegram account deletes cleanly
    tg_del = await client.delete(f"/api/v1/channels/accounts/{tg_id}", headers=headers)
    assert tg_del.status_code == 200
    assert tg_del.json()["outcome"] == "deleted"


async def test_meta_webhook_accepts_both_global_and_account_verify_tokens(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_ssr_admin(client)
    await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "whatsapp",
            "name": "Custom VT WA",
            "external_account_id": "wa_custom_vt",
            "verify_token": "custom-acct-verify-tok",
        },
    )
    ok_custom = await client.get(
        "/api/v1/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "custom-acct-verify-tok",
            "hub.challenge": "CHAL_1",
        },
    )
    assert ok_custom.status_code == 200
    assert ok_custom.text == "CHAL_1"

    bad = await client.get(
        "/api/v1/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "CHAL_2",
        },
    )
    assert bad.status_code == 403


@respx.mock
async def test_instagram_debug_token_error_100_falls_back_to_live_check(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_ssr_admin(client)
    ig = await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "instagram",
            "name": "IG Page Token",
            "external_account_id": "17841476911157351",
            "access_token": "IGA_PAGE_TOKEN",
        },
    )
    ig_id = ig.json()["id"]

    # Meta rejects /debug_token with code 100 for Page/IG tokens; live profile still succeeds.
    respx.get("https://graph.facebook.com/v21.0/debug_token").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "code": 100,
                    "message": (
                        "(#100) You must provide an app access token, "
                        "or a user access token that is an owner or developer of the app"
                    ),
                }
            },
        )
    )
    respx.get("https://graph.facebook.com/v21.0/17841476911157351").mock(
        return_value=httpx.Response(200, json={"username": "njtechstudio"})
    )

    res = await client.post(f"/api/v1/channels/accounts/{ig_id}/verify", headers=headers)
    assert res.status_code == 200
    assert res.json()["level"] == "ok"
    assert res.json()["account"]["token_is_valid"] is True
    assert "Connected as @njtechstudio" in res.json()["message"]


@respx.mock
async def test_inbox_alignment_and_channels_overview_awaiting_queue(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_ssr_admin(client)
    secret = b"overview_sec"
    await client.put(
        "/api/v1/channels/config",
        headers=headers,
        json={"verify_token": "ov_vt", "app_secret": secret.decode()},
    )
    wa = await client.post(
        "/api/v1/channels/accounts",
        headers=headers,
        json={
            "platform": "whatsapp",
            "name": "WA Bot",
            "external_account_id": "wa_ov_1",
            "access_token": "tok_wa",
        },
    )
    wa_id = wa.json()["id"]

    # Two customers message in: Contact 1 stays unanswered; Contact 2 receives an outgoing reply.
    for wamid, phone, name, msg in (
        ("m.a.1", "910001", "Awaiting Alice", {"type": "text", "text": {"body": "Need pricing?"}}),
        ("m.a.2", "910001", "Awaiting Alice", {"type": "sticker", "sticker": {"id": "st1"}}),
        ("m.b.1", "910002", "Replied Bob", {"type": "text", "text": {"body": "Hello team"}}),
    ):
        raw, sig = _signed_meta_headers(
            secret,
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "e_ov",
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "metadata": {"phone_number_id": "wa_ov_1"},
                                    "contacts": [{"wa_id": phone, "profile": {"name": name}}],
                                    "messages": [{"id": wamid, "from": phone, **msg}],
                                },
                            }
                        ],
                    }
                ],
            },
        )
        hook_res = await client.post("/api/v1/webhooks/meta", content=raw, headers=sig)
        assert hook_res.status_code == 200

    contacts = (await client.get("/api/v1/channels/contacts", headers=headers)).json()
    alice = next(c for c in contacts if c["external_user_id"] == "910001")
    bob = next(c for c in contacts if c["external_user_id"] == "910002")

    respx.post("https://graph.facebook.com/v21.0/wa_ov_1/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out.bob"}]})
    )
    await client.post(
        "/api/v1/channels/send",
        headers=headers,
        json={"account_id": wa_id, "contact_id": bob["id"], "text": "Sure Bob, sent!"},
    )

    # 1. Channels Overview API + SSR show Alice waiting and Bob answered, plus account chart data.
    ov_api = await client.get("/api/v1/channels/overview?days=30", headers=headers)
    assert ov_api.status_code == 200
    assert ov_api.json()["awaiting_count"] == 1
    assert ov_api.json()["awaiting_replies"][0]["contact_name"] == "Awaiting Alice"
    assert ov_api.json()["awaiting_replies"][0]["unanswered_count"] == 2
    assert ov_api.json()["by_account"][0]["name"] == "WA Bot"
    assert ov_api.json()["by_account"][0]["total"] == 4

    ov_page = await client.get("/channels?tab=overview&days=30")
    assert ov_page.status_code == 200
    assert "Messages Awaiting Reply (1)" in ov_page.text
    assert "Awaiting Alice" in ov_page.text
    assert "channelsDailyChart" in ov_page.text
    assert "channelsAccountBarChart" in ov_page.text

    # 2. Unified Inbox renders WhatsApp badge, [sticker], and right-aligned outgoing reply.
    inbox_bob = await client.get(f"/inbox?kind=contact&selected_id={bob['id']}")
    assert inbox_bob.status_code == 200
    assert "items-end" in inbox_bob.text
    assert "bubble-user" in inbox_bob.text
    assert "Sure Bob, sent!" in inbox_bob.text

    inbox_alice = await client.get(f"/inbox?kind=contact&selected_id={alice['id']}")
    assert inbox_alice.status_code == 200
    assert "[sticker]" in inbox_alice.text
    assert "whatsapp" in inbox_alice.text

    # 3. Webhook Callback URL honors X-Forwarded-Proto: https from reverse proxies (ngrok)
    proxied = await client.get(
        "/channels?tab=accounts",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "demo-tunnel.ngrok-free.dev",
        },
    )
    assert proxied.status_code == 200
    assert "https://demo-tunnel.ngrok-free.dev/api/v1/webhooks/meta" in proxied.text

    # 4. Webhook Logs tab shows sender, receiver account, summary, datetime & search
    wh_page = await client.get("/channels?tab=webhooks&page=1&page_size=10")
    assert wh_page.status_code == 200
    assert "WA Bot" in wh_page.text
    assert "Awaiting Alice (910001)" in wh_page.text
    assert "Need pricing?" in wh_page.text
    assert "UTC" in wh_page.text
    assert "Inspect payload" in wh_page.text

    wh_search = await client.get(
        "/channels?tab=webhooks&wh_provider=meta&wh_status=processed&wh_q=Alice"
    )
    assert wh_search.status_code == 200
    assert "Awaiting Alice" in wh_search.text
