"""Integration tests for health probes, middleware headers, and uniform error JSON."""

from typing import Any

import httpx
from app.core.exceptions import NotFoundError
from fastapi import FastAPI


async def test_liveness_and_readiness_endpoints(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/health", headers={"X-Correlation-ID": "corr-123"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["database_engine"] == "sqlite"
    assert resp.headers["X-Correlation-ID"] == "corr-123"
    assert resp.headers["X-Request-ID"].startswith("req_")

    ready = await client.get("/api/v1/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok", "sqlite": "ok", "redis": "ok"}


async def test_readiness_returns_503_when_redis_unavailable(
    test_app: FastAPI, client: httpx.AsyncClient
) -> None:
    class _BrokenCache:
        async def get(self, key: str) -> Any:
            raise ConnectionError("redis down")

    test_app.state.cache = _BrokenCache()
    ready = await client.get("/api/v1/ready")
    assert ready.status_code == 503
    assert ready.json() == {"status": "degraded", "sqlite": "ok", "redis": "error"}


async def test_centralized_error_envelope(test_app: FastAPI, client: httpx.AsyncClient) -> None:
    @test_app.get("/api/v1/_test-missing")
    async def _raise_missing() -> None:
        raise NotFoundError("Item was not found.", code="item_missing")

    resp = await client.get("/api/v1/_test-missing", headers={"X-Request-ID": "req-custom"})
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "item_missing"
    assert body["error"]["message"] == "Item was not found."
    assert body["error"]["request_id"] == "req-custom"

    not_found = await client.get("/api/v1/does-not-exist")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "http_404"
