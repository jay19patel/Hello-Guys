"""Async LLMGateway interface, OpenAI-compatible HTTP adapter, and LiteLLM router."""

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from app.core.http_client import ExternalHttpClient
from app.modules.hello_guy_ai.exceptions import LLMConfigurationError

# Prevent LiteLLM from fetching remote GitHub pricing JSON on startup/offline runs.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

_LITELLM_CLOUD_PREFIXES: tuple[str, ...] = (
    "groq/",
    "gemini/",
    "anthropic/",
    "ollama/",
    "ollama_chat/",
    "openrouter/",
    "mistral/",
    "deepseek/",
    "cohere/",
    "azure/",
    "bedrock/",
    "vertex_ai/",
    "together_ai/",
    "fireworks_ai/",
    "perplexity/",
    "xai/",
)

_INTERNAL_PARAM_KEYS = frozenset({"provider", "transport", "timeout"})


@dataclass(frozen=True, slots=True)
class ToolCallSpec:
    """Normalized tool call emitted by an LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Normalized response from any chat LLM completion call."""

    content: str
    tool_calls: list[ToolCallSpec] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(frozen=True, slots=True)
class LLMModelConfig:
    """Resolved runtime model endpoint & decrypted API key."""

    model_id: str
    api_base: str
    api_key: str
    params: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class LLMGateway(Protocol):
    """Decouples AgentRunner from any specific LLM vendor SDK (DIP)."""

    async def complete(
        self,
        *,
        model: LLMModelConfig,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


def _is_valid_http_url(url: str) -> bool:
    clean = url.strip().lower()
    return clean.startswith("http://") or clean.startswith("https://")


def _parse_tool_calls(raw_calls: list[Any] | None) -> list[ToolCallSpec]:
    parsed: list[ToolCallSpec] = []
    for tc in raw_calls or []:
        if isinstance(tc, dict):
            tc_id = tc.get("id", "")
            fn = tc.get("function", {}) or {}
            fn_name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
        else:
            tc_id = getattr(tc, "id", "")
            fn = getattr(tc, "function", None)
            fn_name = getattr(fn, "name", "") if fn is not None else ""
            raw_args = getattr(fn, "arguments", "{}") if fn is not None else "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except (json.JSONDecodeError, TypeError):
            args = {}
        parsed.append(
            ToolCallSpec(
                id=str(tc_id or ""),
                name=str(fn_name or ""),
                arguments=args,
            )
        )
    return parsed


class OpenAICompatibleLLMGateway:
    """Works with OpenAI, LiteLLM Proxy, vLLM, and OpenAI-compatible HTTP endpoints."""

    def __init__(self, http: ExternalHttpClient) -> None:
        self._http = http

    async def complete(
        self,
        *,
        model: LLMModelConfig,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        is_local = "localhost" in model.api_base or "127.0.0.1" in model.api_base
        if not model.api_key and not is_local:
            raise LLMConfigurationError(
                f"LLM model '{model.model_id}' requires a configured API key."
            )

        base = (model.api_base or "https://api.openai.com/v1").rstrip("/")
        url = f"{base}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if model.api_key:
            headers["Authorization"] = f"Bearer {model.api_key}"

        extra_params = {k: v for k, v in model.params.items() if k not in _INTERNAL_PARAM_KEYS}
        raw_timeout = model.params.get("timeout")
        request_timeout = float(raw_timeout) if isinstance(raw_timeout, (int, float)) else None
        payload: dict[str, Any] = {
            "model": model.model_id,
            "messages": messages,
            **extra_params,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        resp = await self._http.request(
            "POST",
            url,
            headers=headers,
            json=payload,
            request_timeout=request_timeout,
        )
        data = resp.json()
        choice = data["choices"][0]["message"]
        usage = data.get("usage", {})

        return LLMResponse(
            content=choice.get("content") or "",
            tool_calls=_parse_tool_calls(choice.get("tool_calls")),
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
        )


class LiteLLMGateway:
    """Unified multi-provider gateway supporting LiteLLM native routing & OpenAI HTTP endpoints."""

    def __init__(self, http: ExternalHttpClient) -> None:
        self._http_fallback = OpenAICompatibleLLMGateway(http)

    @staticmethod
    def resolve_model_string(model: LLMModelConfig) -> str:
        raw_id = model.model_id.strip()
        provider = str(model.params.get("provider", "")).strip().lower()
        if (
            provider
            and provider not in {"openai", "openai_compatible", "litellm_proxy", "litellm", "auto"}
            and not raw_id.lower().startswith(f"{provider}/")
            and not (provider == "ollama" and raw_id.lower().startswith("ollama_chat/"))
        ):
            return f"{provider}/{raw_id}"
        return raw_id

    @staticmethod
    def _should_use_http_compat(model: LLMModelConfig, resolved_model: str) -> bool:
        if model.params.get("transport") == "litellm":
            return False
        lowered = resolved_model.lower()
        if lowered.startswith(_LITELLM_CLOUD_PREFIXES):
            return False
        provider = str(model.params.get("provider", "")).strip().lower()
        if provider in {
            "groq",
            "gemini",
            "anthropic",
            "ollama",
            "openrouter",
            "mistral",
            "deepseek",
        }:
            return False
        if _is_valid_http_url(model.api_base):
            return True
        # Bare OpenAI model IDs without a LiteLLM provider prefix default to OpenAI HTTP.
        return not model.api_base.strip() and "/" not in resolved_model

    async def complete(
        self,
        *,
        model: LLMModelConfig,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        resolved_model = self.resolve_model_string(model)
        if self._should_use_http_compat(model, resolved_model):
            return await self._http_fallback.complete(
                model=LLMModelConfig(
                    model_id=resolved_model,
                    api_base=model.api_base,
                    api_key=model.api_key,
                    params=model.params,
                ),
                messages=messages,
                tools=tools,
            )

        is_local = resolved_model.lower().startswith(("ollama/", "ollama_chat/")) or (
            "localhost" in model.api_base
            or "127.0.0.1" in model.api_base
            or "host.docker.internal" in model.api_base
        )
        if not model.api_key and not is_local:
            raise LLMConfigurationError(
                f"LLM model '{resolved_model}' requires a configured API key."
            )

        import litellm

        litellm.suppress_debug_info = True
        litellm.drop_params = True
        extra_params = {k: v for k, v in model.params.items() if k not in _INTERNAL_PARAM_KEYS}
        kwargs: dict[str, Any] = {
            "model": resolved_model,
            "messages": messages,
            **extra_params,
        }
        if resolved_model.lower().startswith(("ollama/", "ollama_chat/")) and "think" not in kwargs:
            # Disable hidden CoT thinking tokens on Ollama reasoning models (e.g. qwen3.5)
            # unless explicitly enabled via model params, preventing >120s timeouts in tools/studio.
            kwargs["think"] = False
        if model.api_key:
            kwargs["api_key"] = model.api_key
        if _is_valid_http_url(model.api_base):
            kwargs["api_base"] = model.api_base.strip()
        if isinstance(model.params.get("timeout"), (int, float)):
            kwargs["timeout"] = float(model.params["timeout"])
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        try:
            resp = await litellm.acompletion(**kwargs)
        except Exception as exc:
            raise LLMConfigurationError(f"LiteLLM error for '{resolved_model}': {exc}") from exc

        choices = getattr(resp, "choices", None) or []
        msg = choices[0].message if choices else None
        content = (getattr(msg, "content", None) or "") if msg is not None else ""
        raw_calls = getattr(msg, "tool_calls", None) if msg is not None else None
        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage is not None else 0
        completion_tokens = (
            int(getattr(usage, "completion_tokens", 0) or 0) if usage is not None else 0
        )

        return LLMResponse(
            content=content,
            tool_calls=_parse_tool_calls(raw_calls),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
