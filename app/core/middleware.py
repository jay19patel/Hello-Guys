"""Pure ASGI HTTP middleware for request IDs, correlation IDs, and structured telemetry."""

import time
from uuid import uuid4

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger(__name__)


class RequestContextMiddleware:
    """Pure ASGI middleware binding request/correlation IDs without BaseHTTPMiddleware overhead."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_headers = dict(scope.get("headers", []))
        req_id_bytes = raw_headers.get(b"x-request-id")
        corr_id_bytes = raw_headers.get(b"x-correlation-id")
        request_id = req_id_bytes.decode("latin-1") if req_id_bytes else f"req_{uuid4().hex}"
        correlation_id = corr_id_bytes.decode("latin-1") if corr_id_bytes else request_id

        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["correlation_id"] = correlation_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            correlation_id=correlation_id,
            method=scope.get("method", ""),
            path=scope.get("path", ""),
        )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                headers.append((b"x-correlation-id", correlation_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        started = time.perf_counter()
        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info("http_request_completed", duration_ms=duration_ms)
            structlog.contextvars.clear_contextvars()
