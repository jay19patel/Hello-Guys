"""Central AI master switch evaluation and live Hub status snapshot."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlparse

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AppSettings, get_settings
from app.core.security import CipherService
from app.modules.channels.models.channel_models import ChannelAccount
from app.modules.cms.models.cms_models import SiteSettings
from app.modules.hello_guy_ai.exceptions import AIDisabledError
from app.modules.hello_guy_ai.models.ai_models import (
    AgentProfile,
    AIConfig,
    LLMModel,
    Run,
    Trigger,
)
from app.modules.hello_guy_ai.services.meeting_service import (
    resolve_effective_livekit,
    resolve_effective_stt,
)
from app.modules.hello_guy_ai.services.voice_service import language_voices

_PROBE_TIMEOUT = httpx.Timeout(1.5, connect=0.8)
_LOCAL_HOSTS = frozenset(
    {"", "localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal", "livekit"}  # noqa: S104
)
_log = structlog.get_logger(__name__)


def resolve_ai_enabled(cfg: AIConfig | None, settings: AppSettings | None = None) -> bool:
    """Resolve effective AI master switch from env override (`AI_MODE`) or DB singleton."""
    app_cfg = settings or get_settings()
    if app_cfg.ai_mode == "off":
        return False
    if app_cfg.ai_mode == "on":
        return True
    if cfg is None:
        return False
    return bool(cfg.ai_enabled)


async def is_ai_enabled(session: AsyncSession, settings: AppSettings | None = None) -> bool:
    """Return True only when AI mode is active (defaults to False on fresh DB)."""
    app_cfg = settings or get_settings()
    if app_cfg.ai_mode == "off":
        return False
    if app_cfg.ai_mode == "on":
        return True
    val = (
        await session.execute(select(AIConfig.ai_enabled).where(AIConfig.id == 1))
    ).scalar_one_or_none()
    return bool(val) if val is not None else False


async def ensure_ai_enabled(session: AsyncSession, settings: AppSettings | None = None) -> None:
    """Raise AIDisabledError (HTTP 503) when AI mode is switched off."""
    if not await is_ai_enabled(session, settings=settings):
        raise AIDisabledError(
            "AI mode is turned off (Manual Mode). Enable AI from the Hub or Settings."
        )


def _is_local_url(raw_url: str) -> bool:
    if not raw_url:
        return True
    host = (urlparse(raw_url).hostname or "").lower()
    return host in _LOCAL_HOSTS


def _ws_to_http(ws_url: str) -> str:
    clean = ws_url.strip().rstrip("/")
    if clean.startswith("wss://"):
        return "https://" + clean.removeprefix("wss://")
    if clean.startswith("ws://"):
        return "http://" + clean.removeprefix("ws://")
    return clean


async def _probe_http_reachable(client: httpx.AsyncClient, url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    try:
        resp = await client.get(url)
        return resp.status_code < 500
    except Exception:
        return False


async def _probe_openai_endpoint(
    client: httpx.AsyncClient, base_url: str, api_key: str = ""
) -> bool:
    clean = base_url.strip().rstrip("/")
    if not clean.startswith(("http://", "https://")):
        return False
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    for target in (f"{clean}/health", f"{clean}/models"):
        try:
            resp = await client.get(target, headers=headers)
            if resp.status_code < 500:
                return True
        except Exception as exc:
            _log.debug("hub_probe_endpoint_miss", target=target, error=str(exc))
    return False


async def build_hub_ai_status(
    session: AsyncSession,
    *,
    cipher: CipherService,
    redis_client: Any = None,
    settings: AppSettings | None = None,
    probe_services: bool = False,
) -> dict[str, Any]:
    """Build Hub summary & per-component health snapshot for AI, Voice, TTS/STT, and Agents."""
    app_cfg = settings or get_settings()
    cfg = await session.get(AIConfig, 1)
    enabled = resolve_ai_enabled(cfg, app_cfg)
    mode_locked = "" if app_cfg.ai_mode == "auto" else app_cfg.ai_mode

    if not enabled:
        return {
            "ai_enabled": False,
            "mode_locked": mode_locked,
            "mode_label": "Manual Mode · AI Off",
            "summary": (
                "AI, Agents, LiveKit Voice, Speech & automated AI flows are OFF. "
                "CRM, Projects, CMS, Inbox, Channels & Google Workspace run in manual mode."
            ),
            "components": {
                "ai": {
                    "label": "AI & LLM Models",
                    "status": "off",
                    "detail": "Off · No API keys or local models required",
                },
                "voice": {
                    "label": "Voice & LiveKit",
                    "status": "off",
                    "detail": "Off · LiveKit calls disabled",
                },
                "tts": {
                    "label": "Text-to-Speech (TTS)",
                    "status": "off",
                    "detail": "Off · Speech synthesis disabled",
                },
                "stt": {
                    "label": "Speech-to-Text (STT)",
                    "status": "off",
                    "detail": "Off · Whisper transcription disabled",
                },
                "agents": {
                    "label": "AI Agents & Flows",
                    "status": "off",
                    "detail": "Off · All agents, auto-replies & AI cron flows stopped",
                },
            },
        }

    default_chat = (
        await session.execute(
            select(LLMModel)
            .where(LLMModel.kind == "chat", LLMModel.is_active.is_(True))
            .order_by(LLMModel.is_default.desc(), LLMModel.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    active_model_count = int(
        (
            await session.execute(
                select(func.count(LLMModel.id)).where(LLMModel.is_active.is_(True))
            )
        ).scalar_one()
    )
    active_agents = int(
        (
            await session.execute(
                select(func.count(AgentProfile.id)).where(AgentProfile.is_active.is_(True))
            )
        ).scalar_one()
    )
    live_runs = int(
        (
            await session.execute(
                select(func.count(Run.id)).where(Run.status.in_(("queued", "running", "paused")))
            )
        ).scalar_one()
    )
    enabled_triggers = int(
        (
            await session.execute(
                select(func.count(Trigger.id)).where(Trigger.enabled.is_(True))
            )
        ).scalar_one()
    )
    auto_reply_channels = int(
        (
            await session.execute(
                select(func.count(ChannelAccount.id)).where(
                    ChannelAccount.is_active.is_(True),
                    ChannelAccount.ai_auto_reply.is_(True),
                )
            )
        ).scalar_one()
    )
    site_chat_ai = bool(
        (
            await session.execute(select(SiteSettings.chat_ai_replies).where(SiteSettings.id == 1))
        ).scalar_one_or_none()
    )

    lk = resolve_effective_livekit(cfg, cipher, app_cfg)
    stt = resolve_effective_stt(cfg, cipher, app_cfg)
    voices = language_voices(cfg, app_cfg)

    workers_online = 0
    if redis_client is not None:
        try:
            if hasattr(redis_client, "scan_iter"):
                async for _ in redis_client.scan_iter(match=b"*:health-check", count=100):
                    workers_online += 1
            else:
                workers_online = len(await redis_client.keys(b"*:health-check"))
        except Exception:
            workers_online = 0

    local_info: Any = None
    lk_reachable: bool | None = None
    stt_reachable: bool | None = None
    if probe_services:
        from app.modules.hello_guy_ai.services.local_discovery import discover_local_services

        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT) as client:
            lk_http = _ws_to_http(lk["url"])
            lk_pub_http = _ws_to_http(lk["public_url"])
            lk_pub_probe = (
                _probe_http_reachable(client, lk_pub_http)
                if lk_pub_http != lk_http
                else asyncio.sleep(0, result=False)
            )
            local_res, lk_main_ok, lk_pub_ok, stt_ok = await asyncio.gather(
                discover_local_services(http_client=client),
                _probe_http_reachable(client, lk_http),
                lk_pub_probe,
                _probe_openai_endpoint(client, stt["base_url"], stt["api_key"]),
            )
            local_info = local_res
            lk_reachable = bool(
                lk_main_ok or lk_pub_ok or any(w.running for w in local_res.webrtc_options)
            )
            stt_reachable = bool(stt_ok or any(s.running for s in local_res.stt_options))

    # 1. AI / LLM component
    if default_chat is not None:
        is_local_llm = _is_local_url(default_chat.api_base) or default_chat.model_id.startswith(
            "ollama"
        )
        if is_local_llm and local_info is not None:
            local_up = bool(local_info.ollama_running or local_info.lm_studio_running)
            ai_status = "online" if local_up else "offline"
            ai_detail = (
                f"{default_chat.model_id} · Local {'running' if local_up else 'offline'}"
            )
        else:
            has_key = bool(default_chat.api_key_encrypted)
            ai_status = "online" if (has_key or not is_local_llm) else "needs_config"
            scope_lbl = "Local" if is_local_llm else "Online/Cloud"
            ai_detail = f"{default_chat.name} ({default_chat.model_id}) · {scope_lbl}"
    elif local_info is not None and (local_info.ollama_running or local_info.lm_studio_running):
        ai_status = "needs_config"
        n_models = len(local_info.llm_models)
        ai_detail = f"Local runtime detected ({n_models} model) — save in Settings"
    else:
        ai_status = "needs_config"
        ai_detail = f"No chat model saved ({active_model_count} total) — configure in Settings"

    # 2. Voice / LiveKit component
    lk_is_local = _is_local_url(lk["url"]) and _is_local_url(lk["public_url"])
    lk_scope = "Local" if lk_is_local else "Cloud/Remote"
    if not lk["url"] and not lk["public_url"]:
        voice_status = "needs_config"
        voice_detail = "No LiveKit URL configured"
    elif lk_reachable is True:
        voice_status = "online"
        voice_detail = f"{lk_scope} LiveKit reachable ({lk['public_url'] or lk['url']})"
    elif lk_reachable is False:
        voice_status = "offline" if lk_is_local else "configured"
        voice_detail = (
            f"Local LiveKit offline (start ./run-ai.sh) · {lk['public_url'] or lk['url']}"
            if lk_is_local
            else f"Cloud URL configured ({lk['public_url'] or lk['url']})"
        )
    else:
        voice_status = "configured"
        voice_detail = f"{lk_scope} · {lk['public_url'] or lk['url']}"

    # 3. TTS component
    chatterbox_up = bool(local_info and local_info.chatterbox_running)
    tts_status = "online"
    tts_detail = (
        f"Chatterbox Running + Edge TTS ({voices['en']})"
        if chatterbox_up
        else f"Edge TTS Ready (EN: {voices['en']}, HI: {voices['hi']})"
    )

    # 4. STT component
    stt_is_local = _is_local_url(stt["base_url"])
    stt_scope = "Local" if stt_is_local else "Cloud/Remote"
    if not stt["base_url"]:
        stt_status = "needs_config"
        stt_detail = "No STT endpoint configured"
    elif stt_reachable is True:
        stt_status = "online"
        stt_detail = f"{stt_scope} STT reachable ({stt['model']})"
    elif stt_reachable is False:
        stt_status = "offline" if stt_is_local else "configured"
        stt_detail = (
            f"Local STT offline (start ./run-ai.sh) · {stt['base_url']}"
            if stt_is_local
            else f"Remote STT configured ({stt['base_url']})"
        )
    else:
        stt_status = "configured"
        stt_detail = f"{stt_scope} · {stt['base_url']}"

    # 5. Agents & Flows component
    agents_status = "online" if active_agents > 0 else "needs_config"
    flow_parts = [f"{active_agents} active agent(s)"]
    if live_runs:
        flow_parts.append(f"{live_runs} live run(s)")
    if enabled_triggers:
        flow_parts.append(f"{enabled_triggers} trigger(s)")
    if site_chat_ai:
        flow_parts.append("web chat AI on")
    if auto_reply_channels:
        flow_parts.append(f"{auto_reply_channels} channel auto-reply")
    if workers_online:
        flow_parts.append(f"{workers_online} worker online")
    agents_detail = " · ".join(flow_parts)

    return {
        "ai_enabled": True,
        "mode_locked": mode_locked,
        "mode_label": "AI Enabled",
        "summary": "AI, Specialist Agents, Voice/LiveKit & automated AI flows are active.",
        "components": {
            "ai": {"label": "AI & LLM Models", "status": ai_status, "detail": ai_detail},
            "voice": {"label": "Voice & LiveKit", "status": voice_status, "detail": voice_detail},
            "tts": {"label": "Text-to-Speech (TTS)", "status": tts_status, "detail": tts_detail},
            "stt": {"label": "Speech-to-Text (STT)", "status": stt_status, "detail": stt_detail},
            "agents": {
                "label": "AI Agents & Flows",
                "status": agents_status,
                "detail": agents_detail,
            },
        },
    }
