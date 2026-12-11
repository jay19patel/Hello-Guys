"""Reusable fixed-window Redis rate limiter dependency for FastAPI routes."""

from fastapi import Request

from app.core.cache import CachePort
from app.core.exceptions import RateLimitError
from app.shared.text_utils import extract_client_ip


class RateLimiter:
    """Configurable per-endpoint rate limiter guard using CachePort."""

    def __init__(self, *, scope: str, max_requests: int, window_seconds: int) -> None:
        self.scope = scope
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def enforce(self, request: Request, cache: CachePort) -> None:
        fallback = request.client.host if request.client else "unknown"
        client_ip = extract_client_ip(request.headers, fallback)
        key = f"rl:{self.scope}:{client_ip}"
        hits = await cache.incr(key, ttl_seconds=self.window_seconds)
        if hits > self.max_requests:
            raise RateLimitError(
                f"Rate limit exceeded for '{self.scope}'. Try again later.",
                details={
                    "scope": self.scope,
                    "limit": self.max_requests,
                    "window_seconds": self.window_seconds,
                },
            )
