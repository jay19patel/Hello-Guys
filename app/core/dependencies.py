"""Reusable FastAPI Depends() providers for core infrastructure services."""

from collections.abc import AsyncIterator
from typing import Annotated, TypeVar, cast

from fastapi import Depends, Request

from app.core.cache import CachePort
from app.core.config import AppSettings
from app.core.container import PortRegistry
from app.core.events import EventBus
from app.core.http_client import ExternalHttpClient
from app.core.realtime import RealtimeHub
from app.core.security import CipherService, HybridArgon2Hasher, PyJWTProvider
from app.core.storage import StoragePort
from app.core.unit_of_work import SQLAlchemyUnitOfWork

StateT = TypeVar("StateT")


def _app_state(request: Request, attr: str, _expected_type: type[StateT]) -> StateT:
    """Typed accessor reading singleton dependencies stored on FastAPI app.state."""
    return cast(StateT, getattr(request.app.state, attr))


def get_app_settings(request: Request) -> AppSettings:
    """Resolve AppSettings bound to FastAPI lifespan state."""
    return _app_state(request, "settings", AppSettings)


async def get_uow(request: Request) -> AsyncIterator[SQLAlchemyUnitOfWork]:
    """Provide a per-request SQLAlchemyUnitOfWork wrapping an async SQLite session."""
    uow = SQLAlchemyUnitOfWork(request.app.state.session_factory)
    async with uow:
        yield uow


def get_cache(request: Request) -> CachePort:
    """Resolve singleton CachePort (Redis)."""
    return cast(CachePort, request.app.state.cache)


def get_event_bus(request: Request) -> EventBus:
    """Resolve singleton async domain EventBus."""
    return cast(EventBus, request.app.state.event_bus)


def get_http_client(request: Request) -> ExternalHttpClient:
    """Resolve shared resilient ExternalHttpClient."""
    return _app_state(request, "external_http", ExternalHttpClient)


def get_realtime_hub(request: Request) -> RealtimeHub:
    """Resolve singleton RealtimeHub."""
    return _app_state(request, "realtime_hub", RealtimeHub)


def get_storage(request: Request) -> StoragePort:
    """Resolve configured StoragePort."""
    return cast(StoragePort, request.app.state.storage)


def get_cipher_service(request: Request) -> CipherService:
    """Resolve Fernet CipherService."""
    return _app_state(request, "cipher", CipherService)


def get_jwt_provider(request: Request) -> PyJWTProvider:
    """Resolve JWT issuer/verifier."""
    return _app_state(request, "jwt_provider", PyJWTProvider)


def get_password_hasher(request: Request) -> HybridArgon2Hasher:
    """Resolve Argon2id password hasher."""
    return _app_state(request, "password_hasher", HybridArgon2Hasher)


def get_port_registry(request: Request) -> PortRegistry:
    """Resolve cross-module PortRegistry."""
    return _app_state(request, "ports", PortRegistry)


SettingsDep = Annotated[AppSettings, Depends(get_app_settings)]
UnitOfWorkDep = Annotated[SQLAlchemyUnitOfWork, Depends(get_uow)]
CacheDep = Annotated[CachePort, Depends(get_cache)]
EventBusDep = Annotated[EventBus, Depends(get_event_bus)]
HttpClientDep = Annotated[ExternalHttpClient, Depends(get_http_client)]
RealtimeHubDep = Annotated[RealtimeHub, Depends(get_realtime_hub)]
StorageDep = Annotated[StoragePort, Depends(get_storage)]
CipherDep = Annotated[CipherService, Depends(get_cipher_service)]
JwtProviderDep = Annotated[PyJWTProvider, Depends(get_jwt_provider)]
PasswordHasherDep = Annotated[HybridArgon2Hasher, Depends(get_password_hasher)]
PortRegistryDep = Annotated[PortRegistry, Depends(get_port_registry)]
