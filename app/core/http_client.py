"""Resilient outbound HTTP client wrapping httpx + tenacity retries."""

import asyncio
from typing import Any

import httpx
import structlog
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from app.core.exceptions import ExternalServiceError

logger = structlog.get_logger(__name__)


class _TransientHttpError(Exception):
    """Internal signal for tenacity to retry 429/5xx/network errors."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, (_TransientHttpError, httpx.TransportError, httpx.TimeoutException))


class ExternalHttpClient:
    """Shared resilient async HTTP client for third-party APIs and webhooks."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    @retry(
        retry=retry_if_exception(_is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(multiplier=0.5, max=6.0),
        reraise=True,
    )
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: Any = None,
        content: bytes | None = None,
        request_timeout: float | None = None,
        raise_for_status: bool = True,
    ) -> httpx.Response:
        """Execute an HTTP request with automatic retries on 429/5xx and transport errors."""
        try:
            response = await self._client.request(
                method=method,
                url=url,
                headers=headers,
                params=params,
                json=json,
                data=data,
                content=content,
                timeout=request_timeout,
            )
        except httpx.HTTPError as exc:
            # log host only: some URLs carry secrets in the path (Telegram bot token)
            logger.warning(
                "external_http_transport_error",
                method=method,
                host=httpx.URL(url).host,
                error=type(exc).__name__,
            )
            raise

        if response.status_code == 429 or response.status_code >= 500:
            retry_after_raw = response.headers.get("Retry-After")
            retry_after = (
                float(retry_after_raw) if retry_after_raw and retry_after_raw.isdigit() else None
            )
            if retry_after is not None:
                await asyncio.sleep(min(retry_after, 5.0))
            raise _TransientHttpError(
                f"Upstream {method} {httpx.URL(url).host} returned HTTP {response.status_code}",
                retry_after=retry_after,
            )

        if raise_for_status and response.is_error:
            raise ExternalServiceError(
                f"Upstream request failed with HTTP {response.status_code}.",
                details={"host": httpx.URL(url).host, "status_code": response.status_code},
            )
        return response
