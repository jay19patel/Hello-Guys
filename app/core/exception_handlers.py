"""Centralized FastAPI exception handlers returning uniform ErrorResponse JSON."""

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions import AppError
from app.shared.schemas import ErrorDetail, ErrorResponse

logger = structlog.get_logger(__name__)


def _request_id_from(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorDetail(
            code=exc.code,
            message=exc.message,
            details=exc.details,
            request_id=_request_id_from(request),
        )
    )
    return JSONResponse(status_code=exc.status_code, content=body.model_dump())


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    sanitized_errors = [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": err.get("msg", "Invalid value"),
            "type": err.get("type", "value_error"),
        }
        for err in exc.errors()
    ]
    body = ErrorResponse(
        error=ErrorDetail(
            code="request_validation_error",
            message="One or more request parameters failed validation.",
            details=sanitized_errors,
            request_id=_request_id_from(request),
        )
    )
    return JSONResponse(status_code=422, content=body.model_dump())


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorDetail(
            code=f"http_{exc.status_code}",
            message=str(exc.detail),
            request_id=_request_id_from(request),
        )
    )
    return JSONResponse(status_code=exc.status_code, content=body.model_dump())


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "unhandled_server_error",
        path=request.url.path,
        method=request.method,
        error=str(exc),
    )
    body = ErrorResponse(
        error=ErrorDetail(
            code="internal_server_error",
            message="An unexpected internal error occurred.",
            request_id=_request_id_from(request),
        )
    )
    return JSONResponse(status_code=500, content=body.model_dump())


def register_exception_handlers(app: FastAPI) -> None:
    """Attach standardized JSON error handlers to the FastAPI instance."""
    app.add_exception_handler(AppError, _handle_app_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _handle_validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _handle_unexpected_error)
