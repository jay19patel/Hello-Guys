"""FastAPI application factory and lifespan resource wiring."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlencode

import httpx
import structlog
from fastapi import APIRouter, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.cache import RedisCacheAdapter
from app.core.config import AppSettings, get_settings
from app.core.container import PortRegistry
from app.core.database import create_session_factory, create_sqlite_engine
from app.core.events import InProcessEventBus
from app.core.exception_handlers import register_exception_handlers
from app.core.health import router as health_router
from app.core.http_client import ExternalHttpClient
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.realtime import RealtimeHub
from app.core.security import CipherService, PyJWTProvider
from app.core.storage import LocalStorageAdapter
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.api.router import router as auth_router
from app.modules.channels.api import router as channels_router
from app.modules.channels.providers.senders import build_channel_senders
from app.modules.channels.repositories.channel_repository import (
    AutoReplyRepository,
    ChannelAccountRepository,
    ChannelConfigRepository,
    ChannelContactRepository,
    ChannelMessageRepository,
    PendingAIReplyRepository,
)
from app.modules.channels.services.channel_service import ChannelService
from app.modules.channels.services.meta_inspector import MetaChannelInspector
from app.modules.cms.api import router as cms_router
from app.modules.conversations.router import router as conversations_router
from app.modules.crm.api import router as crm_router
from app.modules.google_workspace.api import router as google_router
from app.modules.hello_guy_ai.api import router as ai_router
from app.modules.pms.api import router as pms_router
from app.modules.webhooks_gateway.api import router as webhooks_router
from app.modules.webhooks_gateway.services.gateway_service import WebhookNormalizedDomainEvent
from app.modules.workspace_ops.api import router as workspace_ops_router
from app.modules.workspace_ops.services.portal_providers import (
    WorkspacePortalMetricsProvider,
    WorkspaceSearchProvider,
)
from app.web import web_router
from app.web.deps import STATIC_DIR, PersistRotatedCookiesMiddleware, WebLoginRequiredError

logger = structlog.get_logger(__name__)


def wire_event_subscribers(app: FastAPI) -> None:
    """Subscribe cross-module handlers on EventBus cleanly via DIP."""
    bus: InProcessEventBus = app.state.event_bus

    async def _on_webhook_event(event: WebhookNormalizedDomainEvent) -> None:
        uow = SQLAlchemyUnitOfWork(app.state.session_factory)
        async with uow:
            svc = ChannelService(
                uow=uow,
                configs=ChannelConfigRepository(uow.session),
                accounts=ChannelAccountRepository(uow.session),
                contacts=ChannelContactRepository(uow.session),
                messages=ChannelMessageRepository(uow.session),
                pending=PendingAIReplyRepository(uow.session),
                autorules=AutoReplyRepository(uow.session),
                senders=build_channel_senders(app.state.external_http),
                cipher=app.state.cipher,
                realtime=app.state.realtime_hub,
                inspector=MetaChannelInspector(http=app.state.external_http),
            )
            await svc.handle_normalized_event(event.normalized)

    bus.subscribe(WebhookNormalizedDomainEvent, _on_webhook_event)

    ports: PortRegistry = app.state.ports
    ports.search_providers["workspace"] = WorkspaceSearchProvider(app.state.session_factory)
    ports.portal_metric_providers["workspace_metrics"] = WorkspacePortalMetricsProvider(
        app.state.session_factory
    )


@asynccontextmanager
async def _default_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage singleton SQLite engine, Redis, HTTP client, and storage lifecycles."""
    settings: AppSettings = app.state.settings
    settings.ensure_sqlite_parent_dir()

    engine = create_sqlite_engine(
        settings.database_url,
        echo=settings.database_echo,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
    session_factory = create_session_factory(engine)

    redis_client = Redis.from_url(settings.redis_url, decode_responses=False)
    http_client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))

    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.redis = redis_client
    app.state.cache = RedisCacheAdapter(redis_client)
    app.state.realtime_hub = RealtimeHub(redis_client)
    app.state.external_http = ExternalHttpClient(http_client)
    app.state.event_bus = InProcessEventBus()
    app.state.storage = LocalStorageAdapter(
        settings.media_root, max_bytes=settings.max_upload_bytes
    )
    app.state.cipher = CipherService(settings.field_encryption_key)
    app.state.jwt_provider = PyJWTProvider(
        secret_key=settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
        access_ttl_minutes=settings.access_token_expire_minutes,
    )
    app.state.ports = PortRegistry()
    wire_event_subscribers(app)

    logger.info("application_started", env=settings.app_env, database="sqlite")
    try:
        yield
    finally:
        await http_client.aclose()
        await redis_client.aclose()
        await engine.dispose()
        logger.info("application_stopped")


class _ConditionalGZipMiddleware:
    """Apply GZip compression except on SSE streaming endpoints to prevent chunk buffering."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1024) -> None:
        self._app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = str(scope.get("path", ""))
            headers = dict(scope.get("headers", []))
            accept = headers.get(b"accept", b"").decode("latin-1").lower()
            if path.endswith("/stream") or "text/event-stream" in accept:
                await self._app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Create and configure the modular FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(log_level=resolved_settings.log_level, json_logs=resolved_settings.log_json)
    is_prod = resolved_settings.app_env == "production"

    app = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        debug=resolved_settings.debug,
        lifespan=_default_lifespan,
        # API docs are a recon map; keep them off in production.
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else f"{resolved_settings.api_v1_prefix}/openapi.json",
    )
    app.state.settings = resolved_settings

    # Middleware ordering: outer runs first on incoming requests.
    app.add_middleware(_ConditionalGZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(PersistRotatedCookiesMiddleware)

    register_exception_handlers(app)

    @app.exception_handler(WebLoginRequiredError)
    async def _web_login_redirect(request: Request, exc: WebLoginRequiredError) -> Response:
        login_url = (
            f"/login?{urlencode({'next': exc.next_url})}" if exc.next_url != "/" else "/login"
        )
        if request.headers.get("hx-request") == "true":
            return Response(status_code=status.HTTP_200_OK, headers={"HX-Redirect": login_url})
        return RedirectResponse(url=login_url, status_code=status.HTTP_303_SEE_OTHER)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(web_router)

    v1_router = APIRouter(prefix=resolved_settings.api_v1_prefix)
    v1_router.include_router(health_router)
    v1_router.include_router(auth_router)
    v1_router.include_router(workspace_ops_router)
    v1_router.include_router(cms_router)
    v1_router.include_router(google_router)
    v1_router.include_router(crm_router)
    v1_router.include_router(pms_router)
    v1_router.include_router(webhooks_router)
    v1_router.include_router(channels_router)
    v1_router.include_router(conversations_router)
    v1_router.include_router(ai_router)
    app.include_router(v1_router)

    return app


app = create_app()
