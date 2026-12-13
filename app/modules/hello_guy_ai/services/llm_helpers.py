"""Shared async & sync LLM JSON/image helpers for AI Meeting Router & Creative Studio."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from typing import Any

import httpx
import litellm
import structlog

from app.core.security import CipherService
from app.modules.hello_guy_ai.engine.llm_gateway import LLMGateway, LLMModelConfig
from app.modules.hello_guy_ai.exceptions import LLMConfigurationError
from app.modules.hello_guy_ai.models.ai_models import LLMModel
from app.modules.hello_guy_ai.repositories.ai_repository import LLMModelRepository

logger = structlog.get_logger(__name__)


async def resolve_model_config(
    models: LLMModelRepository,
    cipher: CipherService,
    *,
    kind: str = "chat",
    model_id_override: int | None = None,
) -> LLMModelConfig:
    """Resolve active LLMModelConfig (decrypted key) for the given kind."""
    model: LLMModel | None = None
    if model_id_override is not None:
        model = await models.get_by_id(model_id_override)
    if model is None and kind == "chat":
        model = await models.get_default_chat_model()
    if model is None:
        candidates = await models.list(limit=50)
        for item in candidates:
            if item.kind == kind and item.is_active and item.is_default:
                model = item
                break
        if model is None:
            for item in candidates:
                if item.kind == kind and item.is_active:
                    model = item
                    break

    if model is not None:
        api_key = cipher.decrypt(model.api_key_encrypted) if model.api_key_encrypted else ""
        return LLMModelConfig(
            model_id=model.model_id,
            api_base=model.api_base,
            api_key=api_key,
            params=dict(model.params_json),
        )

    env_model = (os.environ.get("DEFAULT_MODEL") or "").strip()
    if not env_model:
        raise LLMConfigurationError(f"No active {kind} LLM model is configured in Settings.")
    return LLMModelConfig(
        model_id=env_model,
        api_base=(os.environ.get("LLM_API_BASE") or "").strip(),
        api_key=(os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY") or "").strip(),
        params={},
    )


def parse_json_response(raw: str) -> dict[str, Any]:
    """Extract the first JSON object from a model completion response."""
    clean = (raw or "").strip()
    if clean.startswith("```"):
        clean = clean.strip("`")
        if clean.startswith("json"):
            clean = clean[4:].strip()
    start = clean.find("{")
    if start == -1:
        raise ValueError("Model response did not contain a JSON object.")
    parsed, _ = json.JSONDecoder().raw_decode(clean, start)
    if not isinstance(parsed, dict):
        raise ValueError("Model JSON root must be an object.")
    return parsed


async def complete_json_async(
    *,
    models: LLMModelRepository,
    cipher: CipherService,
    llm: LLMGateway,
    prompt: str,
    system: str = "",
    temperature: float = 0.4,
    timeout: float = 120.0,  # noqa: ASYNC109
) -> dict[str, Any]:
    """Run a JSON completion against the workspace default chat LLM."""
    cfg = await resolve_model_config(models, cipher, kind="chat")
    tuned = LLMModelConfig(
        model_id=cfg.model_id,
        api_base=cfg.api_base,
        api_key=cfg.api_key,
        params={**cfg.params, "temperature": temperature, "timeout": timeout},
    )
    messages: list[dict[str, Any]] = []
    if system.strip():
        messages.append({"role": "system", "content": system.strip()})
    messages.append({"role": "user", "content": prompt})
    resp = await llm.complete(model=tuned, messages=messages, tools=None)
    return parse_json_response(resp.content)


async def generate_image_bytes(
    *,
    models: LLMModelRepository,
    cipher: CipherService,
    prompt: str,
    size: str = "1024x1024",
) -> bytes | None:
    """Generate a PNG/JPEG background image using the configured Image LLM model, if any."""
    if not prompt.strip():
        return None
    try:
        cfg = await resolve_model_config(models, cipher, kind="image")
    except LLMConfigurationError:
        return None

    kwargs: dict[str, Any] = {}
    if cfg.api_key:
        kwargs["api_key"] = cfg.api_key
    if cfg.api_base:
        kwargs["api_base"] = cfg.api_base

    try:
        res = await asyncio.to_thread(
            litellm.image_generation,
            prompt=prompt,
            model=cfg.model_id,
            size=size,
            n=1,
            timeout=120,
            **kwargs,
        )
        items = res.data or []
        if not items:
            return None
        item = items[0]
        b64_raw = getattr(item, "b64_json", None)
        if isinstance(b64_raw, str) and b64_raw:
            return base64.b64decode(b64_raw)
        if getattr(item, "url", None):
            async with httpx.AsyncClient(timeout=60.0) as client:
                img_resp = await client.get(str(item.url))
                img_resp.raise_for_status()
                return img_resp.content
    except Exception:
        logger.warning("image_model_failed", model=cfg.model_id, exc_info=True)
    return None
