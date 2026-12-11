"""Cache abstraction, Redis adapter, and weak ETag conditional helpers."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast, runtime_checkable

import structlog
from fastapi import Request, Response
from redis.asyncio import Redis

logger = structlog.get_logger(__name__)


@runtime_checkable
class CachePort(Protocol):
    """Segregated key-value & namespace-versioning cache contract."""

    async def get(self, key: str) -> bytes | None: ...
    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int: ...
    async def get_namespace_version(self, namespace: str) -> int: ...
    async def bump_namespace_version(self, namespace: str) -> int: ...


class RedisCacheAdapter:
    """Async Redis implementation of CachePort."""

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def get(self, key: str) -> bytes | None:
        return cast(bytes | None, await self._client.get(key))

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        await self._client.set(key, value, ex=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self._client.delete(key)

    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
        value = int(await self._client.incr(key))
        if ttl_seconds is not None and value == 1:
            await self._client.expire(key, ttl_seconds)
        return value

    async def get_namespace_version(self, namespace: str) -> int:
        raw = await self._client.get(f"cache_ns:{namespace}")
        return int(raw) if raw is not None else 1

    async def bump_namespace_version(self, namespace: str) -> int:
        return int(await self._client.incr(f"cache_ns:{namespace}"))


def build_weak_etag(namespace: str, version: int, payload_bytes: bytes) -> str:
    """Create deterministic weak ETag matching conditional GET expectations."""
    digest = hashlib.blake2b(payload_bytes, digest_size=12).hexdigest()
    return f'W/"{namespace}:{version}:{digest}"'


def is_etag_fresh(request: Request, etag: str) -> bool:
    """Check whether client's If-None-Match header matches current ETag."""
    header = request.headers.get("if-none-match")
    if not header:
        return False
    candidates = [item.strip() for item in header.split(",")]
    return "*" in candidates or etag in candidates


def apply_etag_headers(response: Response, etag: str, *, max_age: int = 60) -> None:
    """Attach ETag and Cache-Control headers on public GET responses."""
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = f"public, max-age={max_age}"


async def safe_get_namespace_version(cache: CachePort | None, namespace: str) -> int:
    """Read cache namespace version safely, falling back to 1 on cache errors."""
    if cache is None:
        return 1
    try:
        return await cache.get_namespace_version(namespace)
    except Exception as exc:
        logger.debug("cache_ns_read_failed", namespace=namespace, error=str(exc))
        return 1


async def safe_bump_namespace_version(cache: CachePort | None, *namespaces: str) -> None:
    """Invalidate one or more cache namespaces cleanly without Redis KEYS scans."""
    if cache is None:
        return
    for ns in namespaces:
        try:
            await cache.bump_namespace_version(ns)
        except Exception as exc:
            logger.debug("cache_ns_bump_failed", namespace=ns, error=str(exc))


async def cache_get_json(cache: CachePort | None, key: str) -> Any | None:
    """Read and decode JSON payload from cache, returning None on miss or error."""
    if cache is None:
        return None
    try:
        raw = await cache.get(key)
        return json.loads(raw.decode("utf-8")) if raw is not None else None
    except Exception as exc:
        logger.debug("cache_json_read_failed", key=key, error=str(exc))
        return None


async def cache_set_json(
    cache: CachePort | None, key: str, value: Any, *, ttl_seconds: int
) -> None:
    """Encode JSON payload into cache safely with TTL."""
    if cache is None:
        return
    try:
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
        await cache.set(key, raw, ttl_seconds=ttl_seconds)
    except Exception as exc:
        logger.debug("cache_json_write_failed", key=key, error=str(exc))


async def cache_get_or_set_json(
    cache: CachePort | None,
    namespace: str,
    key_suffix: str,
    loader: Callable[[], Awaitable[Any]],
    *,
    ttl_seconds: int = 60,
) -> Any:
    """Versioned read-through Redis JSON cache scoped by namespace."""
    version = await safe_get_namespace_version(cache, namespace)
    full_key = f"{namespace}:v{version}:{key_suffix}"
    cached = await cache_get_json(cache, full_key)
    if cached is not None:
        return cached
    value = await loader()
    await cache_set_json(cache, full_key, value, ttl_seconds=ttl_seconds)
    return value
