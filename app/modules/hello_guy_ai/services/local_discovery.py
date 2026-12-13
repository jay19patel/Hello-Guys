"""Auto-discover local Ollama / LM Studio LLMs, MLX/Whisper STT, LiveKit WebRTC, and Chatterbox."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog

from app.core.config import get_settings
from app.modules.hello_guy_ai.api.schemas import (
    LocalDiscoveredLiveKit,
    LocalDiscoveredLLM,
    LocalDiscoveredSTT,
    LocalDiscoveryRead,
)

logger = structlog.get_logger(__name__)

_EMBED_HINTS = ("embed", "nomic", "bge-", "mxbai", "minilm", "e5-")
_PROBE_TIMEOUT = httpx.Timeout(2.0, connect=1.0)


def _in_docker() -> bool:
    return Path("/.dockerenv").exists()


def _dedupe_urls(candidates: list[str | None]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in candidates:
        clean = (raw or "").strip().rstrip("/")
        if clean.startswith(("http://", "https://")) and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _sanitize_profile_name(prefix: str, model_tag: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", model_tag.lower()).strip("-")
    return f"{prefix}-{slug}"[:48].rstrip("-") or prefix


def _format_size_gb(size_bytes: Any) -> str:
    try:
        n = int(size_bytes or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 1024**3:
        return f"{n / (1024**3):.1f} GB"
    return f"{round(n / (1024**2))} MB"


def _infer_llm_kind(tag: str) -> Literal["chat", "embedding", "image"]:
    lowered = tag.lower()
    if any(hint in lowered for hint in _EMBED_HINTS):
        return "embedding"
    return "chat"


async def _probe_ollama(client: httpx.AsyncClient) -> tuple[bool, str, list[LocalDiscoveredLLM]]:
    env_base = (os.environ.get("OLLAMA_API_BASE") or "").strip()
    preferred_first = (
        ["http://host.docker.internal:11434", "http://127.0.0.1:11434"]
        if _in_docker()
        else ["http://127.0.0.1:11434", "http://host.docker.internal:11434"]
    )
    for base in _dedupe_urls([env_base, *preferred_first]):
        try:
            resp = await client.get(f"{base}/api/tags")
            if resp.status_code != 200:
                continue
            payload = resp.json()
            raw_models = payload.get("models") if isinstance(payload, dict) else []
            discovered: list[LocalDiscoveredLLM] = []
            for item in raw_models or []:
                if not isinstance(item, dict):
                    continue
                tag = str(item.get("name") or item.get("model") or "").strip()
                if not tag:
                    continue
                kind = _infer_llm_kind(tag)
                raw_details = item.get("details")
                details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
                meta_parts = [
                    p
                    for p in (
                        _format_size_gb(item.get("size")),
                        str(details.get("parameter_size") or "").strip(),
                        str(details.get("quantization_level") or "").strip(),
                    )
                    if p
                ]
                model_id = f"ollama_chat/{tag}" if kind == "chat" else f"ollama/{tag}"
                discovered.append(
                    LocalDiscoveredLLM(
                        label=f"Ollama · {tag}"
                        + (f" ({' · '.join(meta_parts)})" if meta_parts else ""),
                        profile_name=_sanitize_profile_name("ollama", tag),
                        provider="ollama",
                        kind=kind,
                        model_id=model_id,
                        api_base=base,
                        detail=" · ".join(meta_parts) if meta_parts else "Local Ollama model",
                    )
                )
            return True, base, discovered
        except Exception as exc:
            logger.debug("local_ollama_probe_miss", base=base, error=str(exc))
    return False, "", []


async def _probe_lm_studio(client: httpx.AsyncClient) -> tuple[bool, str, list[LocalDiscoveredLLM]]:
    preferred_first = (
        ["http://host.docker.internal:1234", "http://127.0.0.1:1234"]
        if _in_docker()
        else ["http://127.0.0.1:1234", "http://host.docker.internal:1234"]
    )
    for base in preferred_first:
        try:
            resp = await client.get(f"{base}/v1/models")
            if resp.status_code != 200:
                continue
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else []
            out: list[LocalDiscoveredLLM] = []
            for item in data or []:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or "").strip()
                if not mid:
                    continue
                kind = _infer_llm_kind(mid)
                out.append(
                    LocalDiscoveredLLM(
                        label=f"LM Studio · {mid}",
                        profile_name=_sanitize_profile_name("lmstudio", mid),
                        provider="custom",
                        kind=kind,
                        model_id=mid,
                        api_base=f"{base}/v1",
                        detail="Local OpenAI-compatible server",
                    )
                )
            return True, base, out
        except Exception as exc:
            logger.debug("local_lmstudio_probe_miss", base=base, error=str(exc))
    return False, "", []


async def _probe_stt(client: httpx.AsyncClient) -> list[LocalDiscoveredSTT]:
    settings = get_settings()
    env_stt = (os.environ.get("STT_BASE_URL") or settings.stt_base_url or "").strip()
    env_origin = env_stt.removesuffix("/v1").rstrip("/") if env_stt else ""
    preferred_first = (
        ["http://host.docker.internal:8090", "http://127.0.0.1:8090"]
        if _in_docker()
        else ["http://127.0.0.1:8090", "http://host.docker.internal:8090"]
    )
    found: list[LocalDiscoveredSTT] = []
    seen_bases: set[str] = set()

    for origin in _dedupe_urls([env_origin, *preferred_first]):
        # Only probe private/local origins for local auto-detection.
        if not any(h in origin for h in ("127.0.0.1", "localhost", "host.docker.internal")):
            continue
        try:
            health_resp = await client.get(f"{origin}/health")
            if health_resp.status_code != 200:
                continue
            ctype = health_resp.headers.get("content-type", "")
            info = health_resp.json() if "json" in ctype else {}
            engine = (
                str(info.get("engine") or "whisper").strip()
                if isinstance(info, dict)
                else "whisper"
            )
            model_name = "whisper-1"
            try:
                m_resp = await client.get(f"{origin}/v1/models")
                if m_resp.status_code == 200:
                    m_data = m_resp.json().get("data") or []
                    if m_data and isinstance(m_data[0], dict) and m_data[0].get("id"):
                        model_name = str(m_data[0]["id"])
            except Exception as exc:
                logger.debug("local_stt_models_probe_skip", origin=origin, error=str(exc))
            base_url = f"{origin}/v1"
            if base_url not in seen_bases:
                seen_bases.add(base_url)
                found.append(
                    LocalDiscoveredSTT(
                        label=f"MLX Whisper STT (Running · {origin})",
                        engine=engine,
                        base_url=base_url,
                        model=model_name,
                        api_key="local-mlx",
                        running=True,
                    )
                )
        except Exception as exc:
            logger.debug("local_stt_probe_miss", origin=origin, error=str(exc))

    # Provide standard local preset when MLX STT server is stopped so user can still select 1-click.
    default_origin = "http://host.docker.internal:8090" if _in_docker() else "http://127.0.0.1:8090"
    default_v1 = f"{default_origin}/v1"
    if default_v1 not in seen_bases:
        found.append(
            LocalDiscoveredSTT(
                label=f"MLX Whisper Preset ({default_v1} · Offline — run ./start_mlx_stt.sh)",
                engine="mlx-whisper",
                base_url=default_v1,
                model="whisper-1",
                api_key="local-mlx",
                running=False,
            )
        )
    return found


async def _probe_livekit(client: httpx.AsyncClient) -> list[LocalDiscoveredLiveKit]:
    in_docker = _in_docker()
    candidates = (
        [
            ("http://livekit:7880", "ws://livekit:7880", "ws://127.0.0.1:7880", "Docker LiveKit"),
            ("http://127.0.0.1:7880", "ws://127.0.0.1:7880", "ws://127.0.0.1:7880", "Host LiveKit"),
        ]
        if in_docker
        else [
            (
                "http://127.0.0.1:7880",
                "ws://127.0.0.1:7880",
                "ws://127.0.0.1:7880",
                "Local LiveKit",
            ),
            (
                "http://livekit:7880",
                "ws://livekit:7880",
                "ws://127.0.0.1:7880",
                "Docker LiveKit",
            ),
        ]
    )

    found: list[LocalDiscoveredLiveKit] = []
    seen_ws: set[str] = set()
    for http_url, worker_ws, public_ws, name in candidates:
        try:
            resp = await client.get(f"{http_url}/")
            if resp.status_code < 500:
                seen_ws.add(worker_ws)
                found.append(
                    LocalDiscoveredLiveKit(
                        label=f"{name} (Running · {worker_ws})",
                        livekit_url=worker_ws,
                        livekit_public_url=public_ws,
                        api_key="devkey",
                        api_secret="secret",  # noqa: S106
                        running=True,
                    )
                )
        except Exception as exc:
            logger.debug("local_livekit_probe_miss", url=http_url, error=str(exc))

    fallback_ws = "ws://livekit:7880" if in_docker else "ws://127.0.0.1:7880"
    if fallback_ws not in seen_ws:
        found.append(
            LocalDiscoveredLiveKit(
                label=f"Local / Docker LiveKit Preset ({fallback_ws} · Offline — start ./run.sh)",
                livekit_url=fallback_ws,
                livekit_public_url="ws://127.0.0.1:7880",
                api_key="devkey",
                api_secret="secret",  # noqa: S106
                running=False,
            )
        )
    return found


async def _probe_chatterbox(client: httpx.AsyncClient) -> tuple[bool, str]:
    settings = get_settings()
    env_cb = (
        os.environ.get("STUDIO_CHATTERBOX_URL") or settings.studio_chatterbox_url or ""
    ).strip()
    preferred = (
        ["http://host.docker.internal:8765", "http://127.0.0.1:8765"]
        if _in_docker()
        else ["http://127.0.0.1:8765", "http://host.docker.internal:8765"]
    )
    for base in _dedupe_urls([env_cb, *preferred]):
        try:
            resp = await client.get(f"{base}/health")
            if resp.status_code < 500:
                return True, base
        except Exception as exc:
            logger.debug("local_chatterbox_probe_miss", base=base, error=str(exc))
    return False, ""


async def discover_local_services(
    http_client: httpx.AsyncClient | None = None,
) -> LocalDiscoveryRead:
    """Probe local Ollama, LM Studio, MLX Whisper STT, LiveKit, and Chatterbox servers."""
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=_PROBE_TIMEOUT)
    try:
        ollama_res, lm_res, stt_res, lk_res, cb_res = await asyncio.gather(
            _probe_ollama(client),
            _probe_lm_studio(client),
            _probe_stt(client),
            _probe_livekit(client),
            _probe_chatterbox(client),
        )
    finally:
        if owns_client:
            await client.aclose()

    ollama_ok, ollama_url, ollama_models = ollama_res
    lm_ok, lm_url, lm_models = lm_res
    cb_ok, cb_url = cb_res

    return LocalDiscoveryRead(
        in_docker=_in_docker(),
        ollama_running=ollama_ok,
        ollama_url=ollama_url,
        lm_studio_running=lm_ok,
        lm_studio_url=lm_url,
        llm_models=[*ollama_models, *lm_models],
        stt_options=stt_res,
        webrtc_options=lk_res,
        chatterbox_running=cb_ok,
        chatterbox_url=cb_url,
    )
