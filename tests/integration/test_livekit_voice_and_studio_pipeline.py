"""Integration tests for Realtime Voice Call WebSocket, STT/TTS, Settings, & Studio Pipeline."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from collections.abc import MutableMapping
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import httpx
import respx
from app.core.security import CipherService
from app.modules.creative_studio.media import image_slots
from app.modules.creative_studio.models.studio_models import CreativeAsset
from app.modules.creative_studio.pipeline import run_research_pipeline, run_script_pipeline
from app.modules.creative_studio.script import clean_script
from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway
from app.modules.hello_guy_ai.repositories.ai_repository import AIConfigRepository
from app.modules.workspace_ops.models.notification import GlobalNotification
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

PW = "StrongPassword!123"


async def _bootstrap_admin(client: httpx.AsyncClient) -> dict[str, str]:
    await client.post("/api/v1/auth/register", json={"username": "studioadmin", "password": PW})
    login = await client.post(
        "/api/v1/auth/login", json={"username": "studioadmin", "password": PW}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    return headers


def _tiny_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(32, 96, 200)).save(buf, format="PNG")
    return buf.getvalue()


@respx.mock
async def test_realtime_call_router_and_voice_endpoints(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    admin = await _bootstrap_admin(client)

    # Register a Viewer to verify voice & call endpoints are staff-restricted.
    reg_v = await client.post(
        "/api/v1/auth/register",
        headers=admin,
        json={"username": "viewer1", "password": PW, "role": "Viewer"},
    )
    assert reg_v.status_code == 201
    v_login = await client.post("/api/v1/auth/login", json={"username": "viewer1", "password": PW})
    viewer_tok = v_login.json()["access_token"]
    viewer = {"Authorization": f"Bearer {viewer_tok}"}
    ask_v = await client.post("/api/v1/ai/meeting/ask", headers=viewer, json={"message": "hi"})
    assert ask_v.status_code == 403

    # Configure STT + Voices via Console Settings API.
    cfg_patch = await client.patch(
        "/api/v1/ai/console/settings",
        headers=admin,
        json={
            "tts_voice_en": "en-IN-NeerjaNeural",
            "stt_base_url": "http://localhost:8090/v1",
            "stt_model": "whisper-1",
            "research_topics": "AI CRM automation\nWhatsApp bots",
        },
    )
    assert cfg_patch.status_code == 200
    assert cfg_patch.json()["tts_voice_en"] == "en-IN-NeerjaNeural"
    assert cfg_patch.json()["stt_base_url"] == "http://localhost:8090/v1"

    # Non-staff user is rejected on the realtime call WebSocket (code 4403).
    viewer_closed: list[int] = []
    in_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    await in_q.put({"type": "websocket.connect"})

    async def _v_send(msg: MutableMapping[str, Any]) -> None:
        if msg.get("type") == "websocket.close":
            viewer_closed.append(int(msg.get("code", 1000)))

    await test_app(
        {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "path": "/api/v1/ai/meeting/call",
            "raw_path": b"/api/v1/ai/meeting/call",
            "query_string": f"token={viewer_tok}".encode(),
            "headers": [],
            "scheme": "ws",
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        },
        in_q.get,
        _v_send,
    )
    assert viewer_closed == [4403]

    # Meeting agents exclude website_assistant and include specialist metadata.
    agents_resp = await client.get("/api/v1/ai/meeting/agents", headers=admin)
    assert agents_resp.status_code == 200
    agent_ids = {a["id"] for a in agents_resp.json()}
    assert "general_assistant" in agent_ids
    assert "sales_assistant" in agent_ids
    assert "studio_producer" in agent_ids
    assert "website_assistant" not in agent_ids
    assert "crm_assistant" not in agent_ids
    assert "pm_assistant" not in agent_ids
    assert "content_writer" not in agent_ids

    # Register chat LLM and test smart meeting router dispatch.
    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "gpt-4o-mini",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-meeting-test",
            "is_default": True,
        },
    )
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "Hello! Ready to help."}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            },
        )
    )
    ask_resp = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={"message": "Hello, how are you?", "mode": "auto"},
    )
    assert ask_resp.status_code == 200
    assert ask_resp.json()["dispatches"][0]["agent_id"] == "general_assistant"
    assert "Ready to help" in ask_resp.json()["dispatches"][0]["reply"]

    # Voice TTS & STT endpoints.
    with patch(
        "app.modules.hello_guy_ai.services.voice_service.synthesize_edge_tts",
        new=AsyncMock(return_value=b"ID3-fake-mp3"),
    ):
        tts_resp = await client.post(
            "/api/v1/ai/voice/speak",
            headers=admin,
            json={"text": "Namaste! Welcome to Hello Guys.", "voice": ""},
        )
        assert tts_resp.status_code == 200
        assert tts_resp.headers["content-type"] == "audio/mpeg"
        assert tts_resp.content == b"ID3-fake-mp3"

    with patch(
        "app.modules.hello_guy_ai.services.voice_service.EdgeWhisperSpeechAdapter.transcribe_with_language",
        new=AsyncMock(return_value={"text": "Show open leads", "language": "en"}),
    ):
        stt_resp = await client.post(
            "/api/v1/ai/voice/transcribe",
            headers=admin,
            files={"file": ("clip.webm", b"fake-audio-bytes", "audio/webm")},
            data={"language": "en"},
        )
        assert stt_resp.status_code == 200
        assert stt_resp.json() == {"text": "Show open leads", "language": "en"}

    # Realtime WebSocket Call turn: WAV -> STT -> Agent -> Chunked Edge TTS + Barge-in.
    admin_tok = admin["Authorization"].removeprefix("Bearer ")
    ws_in: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()
    ws_out: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()

    async def _run_ws() -> None:
        await test_app(
            {
                "type": "websocket",
                "asgi": {"version": "3.0"},
                "path": "/api/v1/ai/meeting/call",
                "raw_path": b"/api/v1/ai/meeting/call",
                "query_string": f"token={admin_tok}&greet=0".encode(),
                "headers": [],
                "scheme": "ws",
                "client": ("127.0.0.1", 12346),
                "server": ("testserver", 80),
            },
            ws_in.get,
            ws_out.put,
        )

    async def _next_event() -> dict[str, Any]:
        while True:
            ev = await asyncio.wait_for(ws_out.get(), timeout=5.0)
            if ev["type"] == "websocket.send" and ev.get("text"):
                return cast(dict[str, Any], json.loads(str(ev["text"])))

    with (
        patch(
            "app.modules.hello_guy_ai.services.voice_service.EdgeWhisperSpeechAdapter.transcribe_with_language",
            new=AsyncMock(return_value={"text": "Hello team, brief status?", "language": "en"}),
        ),
        patch(
            "app.modules.hello_guy_ai.services.voice_service.synthesize_edge_tts",
            new=AsyncMock(return_value=b"ID3-ws-chunk"),
        ),
    ):
        ws_task = asyncio.create_task(_run_ws())
        await ws_in.put({"type": "websocket.connect"})
        accept_ev = await asyncio.wait_for(ws_out.get(), timeout=5.0)
        assert accept_ev["type"] == "websocket.accept"
        ready_msg = await _next_event()
        assert ready_msg["type"] == "ready"

        # Send a simulated 16kHz WAV audio turn over binary WebSocket frame.
        await ws_in.put({"type": "websocket.receive", "bytes": b"RIFF" + b"\x00" * 300})
        seen_types: list[str] = []
        audio_payloads: list[dict[str, Any]] = []
        while True:
            msg = await _next_event()
            seen_types.append(msg["type"])
            if msg["type"] == "audio":
                audio_payloads.append(msg)
            if msg["type"] == "audio_end":
                break
        assert "transcript" in seen_types
        assert "route_info" in seen_types
        assert len(audio_payloads) >= 1
        assert base64.b64decode(audio_payloads[0]["b64"]) == b"ID3-ws-chunk"

        # Test ping/pong & barge-in interrupt cancellation mid-synthesis.
        await ws_in.put({"type": "websocket.receive", "text": json.dumps({"type": "ping"})})
        assert (await _next_event())["type"] == "pong"

        async def _slow_tts(_text: str, *, voice: str = "") -> bytes:
            await asyncio.sleep(2.0)
            return b"ID3-late"

        with patch(
            "app.modules.hello_guy_ai.services.voice_service.synthesize_edge_tts",
            new=_slow_tts,
        ):
            await ws_in.put(
                {
                    "type": "websocket.receive",
                    "text": json.dumps({"type": "text", "message": "Give update"}),
                }
            )
            while (await _next_event()).get("status") != "speaking":
                pass
            await ws_in.put(
                {"type": "websocket.receive", "text": json.dumps({"type": "interrupt"})}
            )
            interrupted_msg = await _next_event()
            assert interrupted_msg["type"] == "interrupted"

        await ws_in.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(ws_task, timeout=5.0)


def test_clean_script_pack_product_video_image_and_slots() -> None:
    pack = clean_script(
        "pack",
        {
            "topic": "AI CRM",
            "beats": [
                {
                    "say": "Leads go cold in ten minutes.",
                    "title": "Leads go *cold*",
                    "visual": {"type": "device", "lines": ["Inbox", "Live WhatsApp"]},
                    "short": True,
                    "mood": "dark",
                }
            ],
            "hashtags": ["#ai", "#crm"],
        },
    )
    assert pack["topic"] == "AI CRM"
    assert pack["beats"][0]["short"] is True
    assert pack["beats"][0]["mood"] == "dark"

    asset = CreativeAsset(
        id=99, title="Demo Pack", kind="pack", format="landscape", script_json=pack
    )
    slots = image_slots(asset)
    slot_names = [s["slot"] for s in slots]
    assert "beat-0" in slot_names and "logo" in slot_names

    poster = clean_script(
        "image",
        {
            "slides": [
                {"type": "point", "title": "Cover *hook*", "body": "Swipe right"},
                {"type": "stat", "title": "Faster", "body": "Response time", "value": "3x"},
            ],
            "cta": "Book demo",
        },
    )
    assert poster["slides"][0]["type"] == "cover"
    assert poster["slides"][1]["value"] == "3x"


@respx.mock
async def test_creative_studio_pipeline_research_script_slots_and_web_pages(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    admin = await _bootstrap_admin(client)

    # 1. Register LLM model for Studio script & research pipelines.
    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "gpt-4o-mini",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-studio-test",
            "is_default": True,
        },
    )

    # 2. Mock Google News RSS + LLM response for trend research.
    rss_xml = (
        b'<?xml version="1.0"?><rss><channel>'
        b"<item><title>AI Chatbots Transform SMB Sales</title>"
        b"<link>https://news.example.com/1</link>"
        b"<source>TechDaily</source><pubDate>Mon, 01 Dec 2026</pubDate></item>"
        b"</channel></rss>"
    )
    respx.get(url__startswith="https://news.google.com/rss/search").mock(
        return_value=httpx.Response(200, content=rss_xml)
    )
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {
                                        "ideas": [
                                            {
                                                "title": "Why AI Chatbots Win SMB Deals",
                                                "angle": (
                                                    "Hook with missed WhatsApp leads, "
                                                    "show 24x7 reply."
                                                ),
                                                "why": "SMB automation demand surged this week.",
                                                "kind": "pack",
                                                "format": "landscape",
                                                "sources": [0],
                                            }
                                        ]
                                    }
                                ),
                            }
                        }
                    ]
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {
                                        "product": "Hello-Guys CRM",
                                        "scenes": [
                                            {
                                                "type": "hook",
                                                "voiceover": (
                                                    "Manual lead tracking loses half your "
                                                    "pipeline every single week."
                                                ),
                                            },
                                            {
                                                "type": "feature",
                                                "voiceover": (
                                                    "Our unified inbox captures WhatsApp and "
                                                    "Instagram chats automatically."
                                                ),
                                                "screen": "Unified Inbox with live WhatsApp chat",
                                            },
                                        ],
                                        "caption": "Automate your pipeline",
                                        "hashtags": ["#crm", "#ai"],
                                    }
                                ),
                            }
                        }
                    ]
                },
            ),
        ]
    )

    from app.core.http_client import ExternalHttpClient

    async with httpx.AsyncClient() as raw_http:
        llm = LiteLLMGateway(ExternalHttpClient(raw_http))
        cipher = CipherService(test_app.state.settings.field_encryption_key)
        async with test_app.state.session_factory() as session:
            summary = await run_research_pipeline(session, cipher=cipher, llm=llm, origin="manual")
            assert "1 idea(s)" in summary
            notifs = (await session.execute(select(GlobalNotification))).scalars().all()
            assert any("new content idea" in n.title for n in notifs)

        # Approve idea into a product asset and run script pipeline (pauses for screenshot).
        ideas_resp = await client.get("/api/v1/studio/ideas", headers=admin)
        assert len(ideas_resp.json()) == 1
        idea_id = ideas_resp.json()[0]["id"]

        approved = await client.post(
            f"/api/v1/studio/ideas/{idea_id}/approve?kind=product&fmt=story",
            headers=admin,
        )
        assert approved.status_code == 200
        asset_id = approved.json()["id"]

        async with test_app.state.session_factory() as session:
            row = await session.get(CreativeAsset, asset_id)
            assert row is not None
            row.autopilot = True
            await session.commit()
            scripted = await run_script_pipeline(session, asset_id=asset_id, cipher=cipher, llm=llm)
            assert scripted is not None
            assert scripted.status == "draft"
            assert len(scripted.script_json["scenes"]) == 2

    # 3. Upload a PNG screenshot into slot 'scene-1' and verify validation rejects invalid bytes.
    bad_up = await client.post(
        f"/api/v1/studio/assets/{asset_id}/images/scene-1",
        headers=admin,
        files={"file": ("bad.png", b"not-a-png", "image/png")},
    )
    assert bad_up.status_code == 422

    good_up = await client.post(
        f"/api/v1/studio/assets/{asset_id}/images/scene-1",
        headers=admin,
        files={"file": ("shot.png", _tiny_png_bytes(), "image/png")},
    )
    assert good_up.status_code == 200
    assert good_up.json()["slot"] == "scene-1"

    # 4. Skills catalog + custom save + reset.
    await client.put(
        "/api/v1/studio/skills",
        headers=admin,
        json={"name": "product", "kind": "product", "markdown_body": "# Custom Product Skill"},
    )
    del_sk = await client.delete("/api/v1/studio/skills/product", headers=admin)
    assert del_sk.status_code == 204

    # 5. SSR Web UI routes for Studio sub-pages, Realtime Voice JS, and Settings forms.
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    for path, snippet in (
        ("/static/live-meeting.js", "HGLiveMeeting"),
        ("/studio", "Studio Brief &amp; Producer"),
        (f"/studio/{asset_id}", "Editable Script &amp; Render Settings"),
        ("/studio/ideas", "Find Ideas Now"),
        ("/studio/voices", "Chatterbox Voice Cloning"),
        ("/studio/music", "Background Music"),
        ("/studio/skills", "Studio Skills"),
        ("/ai/meeting", "Start Live Call"),
        ("/settings", "Realtime Voice Call"),
    ):
        r = await client.get(path)
        assert r.status_code == 200, f"{path} failed: {r.status_code}"
        assert snippet in r.text, f"Missing {snippet!r} on {path}"

    # Verify Settings form posts for Voices, STT, Research, and Agent Profile.
    for url, form_data in (
        ("/web/settings/voices", {"tts_voice_en": "en-GB-SoniaNeural"}),
        (
            "/web/settings/stt",
            {"stt_base_url": "http://127.0.0.1:8090/v1", "stt_model": "whisper-1"},
        ),
        ("/web/settings/research", {"research_topics": "FastAPI AI SaaS"}),
        (
            "/web/settings/agents/general_assistant/profile",
            {
                "role": "Host",
                "voice": "en-GB-SoniaNeural",
                "accent": "#6366f1",
                "in_meeting": "1",
            },
        ),
    ):
        resp = await client.post(url, data=form_data, headers={"HX-Request": "true"})
        assert resp.status_code == 200
        assert resp.headers.get("hx-redirect") == "/settings"

    async with test_app.state.session_factory() as session:
        cfg = await AIConfigRepository(session).get_singleton()
        assert cfg.tts_voice_en == "en-GB-SoniaNeural"
        assert cfg.research_topics == "FastAPI AI SaaS"


@respx.mock
async def test_settings_registered_models_edit_and_test(client: httpx.AsyncClient) -> None:
    admin = await _bootstrap_admin(client)
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    reg_m = await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "editable-custom",
            "model_id": "openai/gpt-4o-mini",
            "api_base": "https://custom.llm.test/v1",
            "api_key": "sk-secret-value",
            "is_default": True,
            "params": {"provider": "custom"},
        },
    )
    assert reg_m.status_code == 201
    mid = reg_m.json()["id"]

    edit_resp = await client.post(
        f"/web/settings/models/{mid}/edit",
        data={
            "name": "editable-custom-v2",
            "provider": "custom",
            "kind": "chat",
            "llm_model_id": "openai/gpt-4o",
            "api_base": "https://custom.llm.test/v1",
            "api_key": "",
            "is_default": "1",
            "is_active": "1",
        },
        headers={"HX-Request": "true"},
    )
    assert edit_resp.status_code == 200
    assert edit_resp.headers.get("hx-redirect") == "/settings"

    settings_page = await client.get("/settings")
    assert settings_page.status_code == 200
    assert "editable-custom-v2" in settings_page.text
    assert f"testSavedModel({mid})" in settings_page.text
    assert f"toggleModelEdit({mid})" in settings_page.text

    test_mock = respx.post("https://custom.llm.test/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "OK"}}]},
        )
    )
    test_saved = await client.post(f"/api/v1/ai/console/models/{mid}/test", headers=admin)
    assert test_saved.status_code == 200
    assert test_saved.json()["ok"] is True
    assert test_saved.json()["model_id"] == "openai/gpt-4o"

    test_edited = await client.post(
        "/api/v1/ai/console/models/test",
        headers=admin,
        json={
            "saved_model_id": mid,
            "model_id": "openai/gpt-4o",
            "api_base": "https://custom.llm.test/v1",
            "params": {"provider": "custom", "_base_edited": True},
        },
    )
    assert test_edited.status_code == 200
    assert test_edited.json()["ok"] is True
    assert test_mock.called


@respx.mock
async def test_local_service_auto_detection_and_ollama_prefix(
    client: httpx.AsyncClient,
) -> None:
    from app.modules.hello_guy_ai.engine.llm_gateway import LLMModelConfig

    resolved = LiteLLMGateway.resolve_model_string(
        LLMModelConfig(
            model_id="ollama_chat/llama3.2:latest",
            api_base="http://127.0.0.1:11434",
            api_key="",
            params={"provider": "ollama"},
        )
    )
    assert resolved == "ollama_chat/llama3.2:latest"

    admin = await _bootstrap_admin(client)
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    respx.get("http://127.0.0.1:11434/api/tags").mock(
        return_value=httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "llama3.2:latest",
                        "size": 2_147_483_648,
                        "details": {"parameter_size": "3B", "quantization_level": "Q4_K_M"},
                    },
                    {"name": "nomic-embed-text:latest", "size": 300_000_000},
                ]
            },
        )
    )
    respx.get("http://127.0.0.1:1234/v1/models").mock(
        return_value=httpx.Response(404)
    )
    respx.get("http://host.docker.internal:1234/v1/models").mock(
        return_value=httpx.Response(404)
    )
    respx.get("http://127.0.0.1:8090/health").mock(
        return_value=httpx.Response(200, json={"status": "ok", "engine": "mlx-whisper"})
    )
    respx.get("http://127.0.0.1:8090/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "whisper-1"}]})
    )
    respx.get("http://host.docker.internal:8090/health").mock(return_value=httpx.Response(404))
    respx.get("http://127.0.0.1:8765/health").mock(return_value=httpx.Response(404))
    respx.get("http://host.docker.internal:8765/health").mock(return_value=httpx.Response(404))

    resp = await client.get("/api/v1/ai/console/local-detect", headers=admin)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ollama_running"] is True
    assert body["ollama_url"] == "http://127.0.0.1:11434"
    llm_ids = {m["model_id"]: m for m in body["llm_models"]}
    assert "ollama_chat/llama3.2:latest" in llm_ids
    assert llm_ids["ollama_chat/llama3.2:latest"]["kind"] == "chat"
    assert "ollama/nomic-embed-text:latest" in llm_ids
    assert llm_ids["ollama/nomic-embed-text:latest"]["kind"] == "embedding"

    assert any(
        s["running"] and s["base_url"] == "http://127.0.0.1:8090/v1" for s in body["stt_options"]
    )
    assert "webrtc_options" not in body

    settings_resp = await client.get("/settings")
    assert settings_resp.status_code == 200
    for marker in (
        "detectLocalServices('llm')",
        "detectLocalServices('stt')",
        "detectLocalServices('all')",
    ):
        assert marker in settings_resp.text


@respx.mock
async def test_sales_assistant_creates_customer_lead_and_followup_meeting(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    from app.modules.crm.models.crm_models import Customer, Opportunity
    from app.modules.hello_guy_ai.models.ai_models import AgentProfile
    from app.modules.workspace_ops.models.followup import FollowUp

    admin = await _bootstrap_admin(client)
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    # Simulate an older pre-existing DB row lacking create_customer / create_opportunity.
    async with test_app.state.session_factory() as session:
        session.add(
            AgentProfile(
                agent_id="sales_assistant",
                name="Sales Assistant",
                role="Sales & CRM Lead",
                description="CRM lead",
                system_prompt="Old prompt",
                allowed_tools_json=["list_customers", "create_followup"],
                is_active=True,
            )
        )
        await session.commit()

    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "gpt-4o-mini",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "is_default": True,
        },
    )

    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_cust",
                                        "type": "function",
                                        "function": {
                                            "name": "create_customer",
                                            "arguments": json.dumps(
                                                {"name": "Jay Patel", "email": "Jay@gmail.com"}
                                            ),
                                        },
                                    },
                                    {
                                        "id": "call_opp",
                                        "type": "function",
                                        "function": {
                                            "name": "create_opportunity",
                                            "arguments": json.dumps(
                                                {
                                                    "customer_name": "Jay Patel",
                                                    "email": "Jay@gmail.com",
                                                    "title": "Retail CRM Demo",
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "call_fu",
                                        "type": "function",
                                        "function": {
                                            "name": "create_followup",
                                            "arguments": json.dumps(
                                                {
                                                    "title": "Meeting with Jay Patel",
                                                    "kind": "meeting",
                                                    "priority": "high",
                                                    "due_at_iso": "2026-12-14T11:00:00",
                                                }
                                            ),
                                        },
                                    },
                                ],
                            }
                        }
                    ]
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "Done! I created Jay Patel, opened a Retail CRM Demo lead, "
                                    "and scheduled your follow-up meeting."
                                ),
                            }
                        }
                    ]
                },
            ),
        ]
    )

    ask = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={
            "message": (
                "Schedule 1 meeting. Customer Retail name is Jay Patel "
                "and email id is Jay@gmail.com."
            ),
            "mode": "auto",
        },
    )
    assert ask.status_code == 200
    dispatches = ask.json()["dispatches"]
    assert len(dispatches) == 1
    assert dispatches[0]["agent_id"] == "sales_assistant"
    assert "Jay Patel" in dispatches[0]["reply"]

    async with test_app.state.session_factory() as session:
        cust = (
            await session.execute(select(Customer).where(Customer.name == "Jay Patel"))
        ).scalar_one()
        assert cust.email == "jay@gmail.com"
        opp = (
            await session.execute(
                select(Opportunity).where(Opportunity.title == "Retail CRM Demo")
            )
        ).scalar_one()
        assert opp.customer_id == cust.id
        fu = (
            await session.execute(
                select(FollowUp).where(FollowUp.title == "Meeting with Jay Patel")
            )
        ).scalar_one()
        assert fu.kind == "meeting"
        assert fu.priority == "high"

    fu_page = await client.get("/follow-ups")
    assert fu_page.status_code == 200
    assert "Meeting with Jay Patel" in fu_page.text


@respx.mock
async def test_studio_producer_reports_queued_and_failed_studio_status(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    admin = await _bootstrap_admin(client)
    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "studio-test-llm",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-studio-status-test",
            "is_default": True,
        },
    )

    from app.modules.creative_studio.models.studio_models import ContentIdea

    async with test_app.state.session_factory() as session:
        session.add_all(
            [
                CreativeAsset(
                    title="AI WhatsApp Receptionist Pack",
                    brief="WhatsApp lead automation pack",
                    kind="pack",
                    format="story",
                    status="queued",
                    queued_for="render",
                ),
                CreativeAsset(
                    title="Old Broken Render",
                    brief="Earlier test render",
                    kind="video",
                    format="reel",
                    status="failed",
                    error="ERR_INVALID_PACKAGE_CONFIG",
                ),
                ContentIdea(
                    title="Voice Bot Case Study",
                    angle="Hindi + English live demo",
                    kind="video",
                    format="reel",
                    origin="youtube",
                    status="pending",
                ),
            ]
        )
        await session.commit()

    captured_tool_results: list[str] = []

    def _studio_llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        msgs = body.get("messages", [])
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        if not tool_msgs:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_studio_1",
                                        "type": "function",
                                        "function": {
                                            "name": "studio_pipeline_status",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        captured_tool_results.append(str(tool_msgs[-1].get("content") or ""))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": (
                                "Creative Studio में AI WhatsApp Receptionist Pack अभी render "
                                "queue में है, और Old Broken Render पहले fail हुआ था।"
                            ),
                        }
                    }
                ]
            },
        )

    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=_studio_llm_handler)

    ask = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={
            "message": (
                "जो भी हमने creative studio में एक क्यू करके content creation "
                "के लिए रखा है उसका क्या status है?"
            ),
            "mode": "auto",
        },
    )
    assert ask.status_code == 200
    dispatches = ask.json()["dispatches"]
    assert len(dispatches) == 1
    assert dispatches[0]["agent_id"] == "studio_producer"
    assert "Creative Studio में" in dispatches[0]["reply"]
    assert captured_tool_results
    parsed = json.loads(captured_tool_results[0])
    assert parsed["ok"] is True
    assert parsed["data"]["counts_by_status"]["queued"] == 1
    assert parsed["data"]["counts_by_status"]["failed"] == 1
    assert parsed["data"]["idea_counts"]["pending"] == 1


def test_detect_voice_switches_for_hindi_hinglish_and_gujarati() -> None:
    from app.modules.hello_guy_ai.services.voice_service import detect_voice

    assert (
        detect_voice(
            "Creative Studio में आपका Content Pack अभी render हो रहा है।",
            requested_voice="en-GB-SoniaNeural",
        )
        == "hi-IN-SwaraNeural"
    )
    assert (
        detect_voice(
            "आपका कंटेंट अभी क्यू में है और तैयार हो रहा है।",
            requested_voice="en-GB-RyanNeural",
        )
        == "hi-IN-MadhurNeural"
    )
    assert (
        detect_voice(
            "Haan, Creative Studio mein aapka content abhi render ho raha hai.",
            requested_voice="en-IN-NeerjaNeural",
        )
        == "hi-IN-SwaraNeural"
    )
    assert (
        detect_voice(
            "તમારું કન્ટેન્ટ પેક હાલ રેન્ડર થઈ રહ્યું છે.",
            requested_voice="en-GB-SoniaNeural",
        )
        == "gu-IN-DhwaniNeural"
    )
    assert (
        detect_voice(
            "Your Content Pack is currently queued for rendering.",
            requested_voice="en-GB-SoniaNeural",
        )
        == "en-GB-SoniaNeural"
    )


async def test_ai_meeting_page_enriches_conversations_and_hides_tool_rows(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    from app.modules.hello_guy_ai.models.ai_models import Message, Thread

    await _bootstrap_admin(client)
    login = await client.post(
        "/api/v1/auth/login", json={"username": "studioadmin", "password": PW}
    )
    assert login.status_code == 200
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    async with test_app.state.session_factory() as session:
        visible = Thread(
            agent_id="studio_producer",
            user_id=1,
            title="Meeting · Creative Studio Producer",
            source="chat",
        )
        delegation = Thread(
            agent_id="sales_assistant",
            user_id=1,
            title="Delegated from general_assistant",
            source="delegation",
        )
        session.add_all([visible, delegation])
        await session.flush()
        session.add_all(
            [
                Message(thread_id=visible.id, role="user", content="Studio pack status batao"),
                Message(thread_id=visible.id, role="assistant", content=""),
                Message(thread_id=visible.id, role="tool", content='{"secret_raw_tool": true}'),
                Message(
                    thread_id=visible.id,
                    role="assistant",
                    content="Aapka Creative Studio Pack ready hai.",
                ),
            ]
        )
        await session.commit()
        visible_id = visible.id

    page = await client.get(f"/ai/meeting?thread_id={visible_id}")
    assert page.status_code == 200
    html = page.text
    assert "Meeting Participants (8)" in html
    assert "Conversations (1)" in html
    assert "Studio pack status batao" in html
    assert "Aapka Creative Studio Pack ready hai." in html
    assert "Delegated from general_assistant" not in html
    assert "secret_raw_tool" not in html
    assert ">thinking<" in html
    assert ">writing<" in html
    assert ">speaking<" in html

    del_resp = await client.post(f"/web/agents/threads/{visible_id}/delete")
    assert del_resp.status_code in (200, 302, 303)
    after = await client.get("/ai/meeting")
    assert after.status_code == 200
    assert "Conversations (0)" in after.text


async def test_ai_analytics_filters_and_pagination(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    from app.modules.hello_guy_ai.models.ai_models import Message, Run, Thread

    await _bootstrap_admin(client)
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    async with test_app.state.session_factory() as session:
        t1 = Thread(agent_id="sales_assistant", user_id=1, title="Meeting · Sales Assistant")
        t2 = Thread(agent_id="studio_producer", user_id=1, title="Studio Render Issue")
        session.add_all([t1, t2])
        await session.flush()
        session.add(Message(thread_id=t1.id, role="user", content="Schedule Retail demo"))
        for i in range(6):
            session.add(
                Run(
                    thread_id=t1.id,
                    agent_id="sales_assistant",
                    status="succeeded",
                    prompt_tokens=100 + i,
                    completion_tokens=20,
                )
            )
        session.add(
            Run(
                thread_id=t2.id,
                agent_id="studio_producer",
                status="failed",
                prompt_tokens=50,
                completion_tokens=0,
                error_message="Timeout connecting to render worker",
            )
        )
        await session.commit()

    page1 = await client.get("/ai/analytics?page_size=5&page=1")
    assert page1.status_code == 200
    assert "Showing 1-5 of 7 matching runs" in page1.text
    assert "Next →" in page1.text

    page2 = await client.get("/ai/analytics?page_size=5&page=2")
    assert page2.status_code == 200
    assert "Showing 6-7 of 7 matching runs" in page2.text
    assert "Schedule Retail demo" in page2.text

    filtered = await client.get("/ai/analytics?agent_id=studio_producer&status=failed&q=Timeout")
    assert filtered.status_code == 200
    assert "Showing 1-1 of 1 matching runs" in filtered.text
    assert "Timeout connecting to render worker" in filtered.text
    assert ">failed<" in filtered.text


@respx.mock
async def test_meeting_ask_keeps_single_session_thread_across_specialists(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    from app.modules.hello_guy_ai.models.ai_models import Message, Run, Thread

    admin = await _bootstrap_admin(client)
    login_web = await client.post(
        "/login",
        data={"mode": "login", "username": "studioadmin", "password": PW},
        follow_redirects=False,
    )
    assert login_web.status_code == 303

    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "gpt-4o-mini",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "is_default": True,
        },
    )

    def _reply_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sys_msg = (body.get("messages") or [{}])[0].get("content", "")
        tag = "sales_assistant" if "sales" in sys_msg.lower() else "general_assistant"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": f"Reply from {tag}"}}
                ]
            },
        )

    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=_reply_handler)

    turn1 = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={"message": "Hello team", "mode": "general_assistant"},
    )
    assert turn1.status_code == 200
    data1 = turn1.json()
    session_tid = data1["session_thread_id"]
    assert session_tid
    assert data1["dispatches"][0]["thread_id"] == session_tid

    turn2 = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={
            "message": "Check leads",
            "mode": "sales_assistant",
            "session_thread_id": session_tid,
        },
    )
    assert turn2.status_code == 200
    data2 = turn2.json()
    assert data2["session_thread_id"] == session_tid
    assert data2["dispatches"][0]["thread_id"] == session_tid
    assert data2["dispatches"][0]["agent_id"] == "sales_assistant"
    assert "sales_assistant" in data2["dispatches"][0]["reply"]

    turn3 = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={
            "message": "Team standup",
            "mode": "all",
            "agent_ids": ["general_assistant", "sales_assistant"],
            "session_thread_id": session_tid,
        },
    )
    assert turn3.status_code == 200
    data3 = turn3.json()
    assert len(data3["dispatches"]) == 2
    assert all(d["thread_id"] == session_tid for d in data3["dispatches"])

    async with test_app.state.session_factory() as session:
        threads = (await session.execute(select(Thread))).scalars().all()
        assert len(threads) == 1
        runs = (await session.execute(select(Run))).scalars().all()
        assert {r.agent_id for r in runs} == {"general_assistant", "sales_assistant"}
        msgs = (
            await session.execute(
                select(Message).where(Message.thread_id == session_tid).order_by(Message.id.asc())
            )
        ).scalars().all()
        user_msgs = [m for m in msgs if m.role == "user"]
        assistant_msgs = [m for m in msgs if m.role == "assistant"]
        assert len(user_msgs) == 3
        assert len(assistant_msgs) == 4
        assert assistant_msgs[1].name == "sales_assistant"

    page = await client.get(f"/ai/meeting?thread_id={session_tid}")
    assert page.status_code == 200
    assert "Conversations (1)" in page.text
    assert "Sales Assistant" in page.text
    assert "General Assistant" in page.text


@respx.mock
async def test_decoupled_tts_and_stt_settings_switching(
    client: httpx.AsyncClient,
    test_app: FastAPI,
) -> None:
    from app.modules.creative_studio.narrator import chatterbox_url
    from app.modules.hello_guy_ai.models.ai_models import AIConfig
    from app.modules.hello_guy_ai.services.meeting_service import (
        resolve_effective_stt,
        resolve_effective_tts,
    )
    from app.modules.hello_guy_ai.services.voice_service import EdgeWhisperSpeechAdapter

    admin = await _bootstrap_admin(client)

    patch_resp = await client.patch(
        "/api/v1/ai/console/settings",
        headers=admin,
        json={
            "tts_provider": "openai",
            "tts_base_url": "https://tts.example.com/v1",
            "tts_model": "gpt-4o-mini-tts",
            "tts_api_key": "sk-tts-secret",
            "stt_base_url": "https://stt.example.com/v1",
            "stt_model": "whisper-large-v3-turbo",
            "stt_api_key": "sk-stt-secret",
        },
    )
    assert patch_resp.status_code == 200
    body = patch_resp.json()
    assert body["tts_provider"] == "openai"
    assert body["tts_base_url"] == "https://tts.example.com/v1"
    assert body["tts_model"] == "gpt-4o-mini-tts"
    assert body["stt_base_url"] == "https://stt.example.com/v1"

    openai_tts_mock = respx.post("https://tts.example.com/v1/audio/speech").mock(
        return_value=httpx.Response(200, content=b"ID3fake-mp3-bytes")
    )
    remote_stt_mock = respx.post("https://stt.example.com/v1/audio/transcriptions").mock(
        return_value=httpx.Response(200, json={"text": "Hello from remote STT", "language": "en"})
    )

    async with test_app.state.session_factory() as session:
        cfg = (await session.execute(select(AIConfig))).scalar_one()
        eff_tts = resolve_effective_tts(cfg, test_app.state.cipher)
        eff_stt = resolve_effective_stt(cfg, test_app.state.cipher)
        assert eff_tts["api_key"] == "sk-tts-secret"
        assert eff_stt["api_key"] == "sk-stt-secret"

    adapter = EdgeWhisperSpeechAdapter(
        stt_base_url=eff_stt["base_url"],
        stt_api_key=eff_stt["api_key"],
        stt_model=eff_stt["model"],
        tts_provider=eff_tts["provider"],
        tts_base_url=eff_tts["base_url"],
        tts_model=eff_tts["model"],
        tts_api_key=eff_tts["api_key"],
    )
    mp3 = await adapter.synthesize("Hello from Settings", voice="alloy")
    assert mp3 == b"ID3fake-mp3-bytes"
    assert openai_tts_mock.called

    transcript = await adapter.transcribe_with_language(b"RIFF0000WAVE", filename="test.wav")
    assert transcript["text"] == "Hello from remote STT"
    assert remote_stt_mock.called

    # Switch TTS to Chatterbox bridge URL and verify Studio narrator resolves it from DB
    switch_resp = await client.patch(
        "/api/v1/ai/console/settings",
        headers=admin,
        json={"tts_provider": "chatterbox", "tts_base_url": "http://127.0.0.1:8765"},
    )
    assert switch_resp.status_code == 200
    async with test_app.state.session_factory() as session:
        cfg2 = (await session.execute(select(AIConfig))).scalar_one()
        assert chatterbox_url(cfg2) == "http://127.0.0.1:8765"
