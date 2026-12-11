"""Unit tests covering Phase 0 core infrastructure, SQLite, security, and HTTP resilience."""

import base64
import hashlib
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
import respx
from app.core.base_repository import SQLAlchemyRepository
from app.core.cache import cache_get_or_set_json, safe_bump_namespace_version
from app.core.config import AppSettings
from app.core.database import Base, create_session_factory, create_sqlite_engine
from app.core.events import DomainEvent, InProcessEventBus
from app.core.exceptions import UnauthorizedError, ValidationError
from app.core.http_client import ExternalHttpClient
from app.core.permissions import AuthenticatedPrincipal, RoleGuard, UserRole
from app.core.security import (
    CipherService,
    HybridArgon2Hasher,
    PyJWTProvider,
    verify_hmac_sha256_signature,
)
from app.core.storage import LocalStorageAdapter
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.shared.csv_export import safe_csv_cell
from app.shared.mixins import TimestampMixin
from app.shared.text_utils import normalize_phone, salted_ip_hash, slugify
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import String, text
from sqlalchemy.orm import Mapped, mapped_column


class _SampleItem(TimestampMixin, Base):
    __tablename__ = "_test_sample_items"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)


class _SampleRepo(SQLAlchemyRepository[_SampleItem, int]):
    model = _SampleItem


@dataclass(frozen=True, kw_only=True)
class _PingEvent(DomainEvent):
    note: str


def test_settings_reject_non_sqlite_urls() -> None:
    with pytest.raises(PydanticValidationError):
        AppSettings(database_url="postgresql+asyncpg://user:pass@localhost/db")


async def test_sqlite_wal_pragma_and_repository_uow(tmp_path: Path) -> None:
    db_path = tmp_path / "wal_check.db"
    engine = create_sqlite_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        journal_mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar_one()
        fk_enabled = (await conn.execute(text("PRAGMA foreign_keys"))).scalar_one()

    assert str(journal_mode).lower() == "wal"
    assert fk_enabled == 1

    factory = create_session_factory(engine)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        repo = _SampleRepo(uow.session)
        created = await repo.add(_SampleItem(name="alpha"))
        await uow.commit()
        created_id = created.id

    async with SQLAlchemyUnitOfWork(factory) as uow:
        repo = _SampleRepo(uow.session)
        fetched = await repo.get_by_id(created_id)
        assert fetched is not None
        assert fetched.name == "alpha"
        assert await repo.count() == 1

    await engine.dispose()


def test_cipher_roundtrip_and_invalid_token(test_settings: AppSettings) -> None:
    cipher = CipherService(test_settings.field_encryption_key)
    token = cipher.encrypt("super-secret-api-key")
    assert token != "super-secret-api-key"
    assert cipher.decrypt(token) == "super-secret-api-key"

    with pytest.raises(ValidationError):
        cipher.decrypt("not-a-valid-fernet-ciphertext")


def test_non_prod_fallback_encryption_key_is_deterministic() -> None:
    first = AppSettings(
        app_env="local",
        jwt_secret_key="shared-dev-secret-key-at-least-32-bytes",
        field_encryption_key="",
    )
    second = AppSettings(
        app_env="local",
        jwt_secret_key="shared-dev-secret-key-at-least-32-bytes",
        field_encryption_key="",
    )
    assert first.field_encryption_key == second.field_encryption_key
    token = CipherService(first.field_encryption_key).encrypt("persisted-across-reloads")
    assert CipherService(second.field_encryption_key).decrypt(token) == "persisted-across-reloads"


def test_hybrid_argon2_and_legacy_django_pbkdf2() -> None:
    hasher = HybridArgon2Hasher()
    argon_hash = hasher.hash("MySecret!123")
    ok, upgrade = hasher.verify_and_check_rehash("MySecret!123", argon_hash)
    assert ok is True
    assert upgrade is None

    # Construct authentic Django-style pbkdf2_sha256 hash.
    salt = "testsalt123"
    iterations = 100_000
    digest = base64.b64encode(
        hashlib.pbkdf2_hmac("sha256", b"LegacyPass99", salt.encode("utf-8"), iterations)
    ).decode("ascii")
    django_hash = f"pbkdf2_sha256${iterations}${salt}${digest}"

    ok_legacy, rehash = hasher.verify_and_check_rehash("LegacyPass99", django_hash)
    assert ok_legacy is True
    assert rehash is not None and rehash.startswith("$argon2")

    bad_legacy, no_rehash = hasher.verify_and_check_rehash("Wrong", django_hash)
    assert bad_legacy is False
    assert no_rehash is None


def test_jwt_and_hmac_and_role_guard() -> None:
    provider = PyJWTProvider(secret_key="a-very-long-test-secret-key-for-jwt-signing")
    token = provider.create_access_token(subject="42", role=UserRole.ADMIN.value)
    claims = provider.decode_access_token(token)
    assert claims["sub"] == "42"
    assert claims["role"] == "Admin"

    with pytest.raises(UnauthorizedError):
        provider.decode_access_token(token + "tamper")

    body = b'{"event":"test"}'
    secret = "webhook-secret"
    import hmac

    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert verify_hmac_sha256_signature(raw_body=body, secret=secret, header_signature=sig) is True
    assert (
        verify_hmac_sha256_signature(raw_body=body, secret=secret, header_signature="sha256=bad")
        is False
    )

    guard = RoleGuard(UserRole.ADMIN)
    principal = AuthenticatedPrincipal(user_id=1, username="admin", role=UserRole.ADMIN)
    assert guard.verify(principal) == principal


async def test_event_bus_and_storage_and_utils(tmp_path: Path) -> None:
    bus = InProcessEventBus()
    received: list[str] = []

    async def _on_ping(ev: _PingEvent) -> None:
        received.append(ev.note)

    bus.subscribe(_PingEvent, _on_ping)
    await bus.publish(_PingEvent(note="hello-bus"))
    assert received == ["hello-bus"]

    storage = LocalStorageAdapter(tmp_path, max_bytes=16)
    saved = await storage.save_bytes("nested/test.txt", b"12345")
    assert saved.size_bytes == 5
    assert await storage.delete("nested/test.txt") is True

    with pytest.raises(ValidationError):
        storage.resolve_path("../../etc/passwd")

    with pytest.raises(ValidationError):
        await storage.save_bytes("too_big.bin", b"x" * 32)

    assert safe_csv_cell("=CMD()") == "'=CMD()"
    assert normalize_phone("+91 (987) 654-3210") == "+919876543210"
    assert slugify("Hello FastAPI World!") == "hello-fastapi-world"
    assert len(salted_ip_hash("127.0.0.1", salt="s1")) == 64


@respx.mock
async def test_external_http_client_retries_429_then_succeeds() -> None:
    route = respx.get("https://api.example.com/ping").mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    async with httpx.AsyncClient() as raw_client:
        client = ExternalHttpClient(raw_client)
        resp = await client.request("GET", "https://api.example.com/ping")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert route.call_count == 3


async def test_versioned_json_cache_and_invalidation() -> None:
    class _InMemoryCache:
        def __init__(self) -> None:
            self._data: dict[str, bytes] = {}
            self._ns: dict[str, int] = {}

        async def get(self, key: str) -> bytes | None:
            return self._data.get(key)

        async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
            _ = ttl_seconds
            self._data[key] = value

        async def delete(self, key: str) -> None:
            self._data.pop(key, None)

        async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
            _ = ttl_seconds
            val = int(self._data.get(key, b"0")) + 1
            self._data[key] = str(val).encode()
            return val

        async def get_namespace_version(self, namespace: str) -> int:
            return self._ns.get(namespace, 1)

        async def bump_namespace_version(self, namespace: str) -> int:
            self._ns[namespace] = self._ns.get(namespace, 1) + 1
            return self._ns[namespace]

    cache = _InMemoryCache()
    calls = 0

    async def loader() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"count": calls}

    first = await cache_get_or_set_json(cache, "portal", "u1", loader, ttl_seconds=60)
    second = await cache_get_or_set_json(cache, "portal", "u1", loader, ttl_seconds=60)
    assert first == {"count": 1}
    assert second == {"count": 1}
    assert calls == 1

    await safe_bump_namespace_version(cache, "portal")
    third = await cache_get_or_set_json(cache, "portal", "u1", loader, ttl_seconds=60)
    assert third == {"count": 2}
    assert calls == 2
