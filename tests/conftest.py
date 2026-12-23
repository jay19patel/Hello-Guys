"""Shared Phase 0 pytest fixtures for async SQLite, FakeRedis, and FastAPI test client."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import fakeredis.aioredis
import httpx
import pytest
from app.core.cache import RedisCacheAdapter
from app.core.config import AppSettings
from app.core.container import PortRegistry
from app.core.database import Base, create_session_factory, create_sqlite_engine
from app.core.events import InProcessEventBus
from app.core.http_client import ExternalHttpClient
from app.core.realtime import RealtimeHub
from app.core.security import CipherService, PyJWTProvider
from app.core.storage import LocalStorageAdapter
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.main import create_app, wire_event_subscribers
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.fixture
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    """Create isolated per-test SQLite AppSettings without reading local .env."""
    db_file = tmp_path / "test_app.db"
    media_dir = tmp_path / "media"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes-long")
    return AppSettings.model_validate(
        {
            "app_env": "test",
            "debug": True,
            "database_url": f"sqlite+aiosqlite:///{db_file}",
            "media_root": media_dir,
            "jwt_secret_key": "test-jwt-secret-key-at-least-32-bytes-long",
            "field_encryption_key": "",
            "google_client_id": "",
            "google_client_secret": "",
            "admin_emails": "",
        }
    )


@pytest.fixture
async def sqlite_engine(test_settings: AppSettings) -> AsyncIterator[AsyncEngine]:
    """Yield clean async SQLite engine with schema created."""
    engine = create_sqlite_engine(
        test_settings.database_url,
        busy_timeout_ms=test_settings.sqlite_busy_timeout_ms,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def fake_redis() -> fakeredis.aioredis.FakeRedis:
    """Provide an in-memory async FakeRedis instance."""
    return fakeredis.aioredis.FakeRedis(decode_responses=False)


@pytest.fixture
async def test_app(
    test_settings: AppSettings,
    sqlite_engine: AsyncEngine,
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> AsyncIterator[FastAPI]:
    """Configure FastAPI app wired to temporary SQLite and FakeRedis."""
    app = create_app(test_settings)
    http_client = httpx.AsyncClient()

    app.state.engine = sqlite_engine
    app.state.session_factory = create_session_factory(sqlite_engine)
    app.state.redis = fake_redis
    app.state.cache = RedisCacheAdapter(fake_redis)
    app.state.realtime_hub = RealtimeHub(fake_redis)
    app.state.external_http = ExternalHttpClient(http_client)
    app.state.event_bus = InProcessEventBus()
    app.state.storage = LocalStorageAdapter(
        test_settings.media_root, max_bytes=test_settings.max_upload_bytes
    )
    app.state.cipher = CipherService(test_settings.field_encryption_key)
    app.state.jwt_provider = PyJWTProvider(
        secret_key=test_settings.jwt_secret_key,
        algorithm=test_settings.jwt_algorithm,
        access_ttl_minutes=test_settings.access_token_expire_minutes,
    )
    app.state.ports = PortRegistry()
    wire_event_subscribers(app)
    _ = SQLAlchemyUnitOfWork

    try:
        yield app
    finally:
        await http_client.aclose()
        await fake_redis.aclose()


@pytest.fixture
async def client(test_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Yield async HTTP test client without invoking real Redis lifespan."""
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
