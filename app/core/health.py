"""Liveness and readiness endpoints verifying SQLite and Redis connectivity."""

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.dependencies import CacheDep, SettingsDep, UnitOfWorkDep

router = APIRouter(tags=["Health"])


class HealthStatus(BaseModel):
    """Liveness probe response."""

    status: str
    service: str
    environment: str
    database_engine: str = "sqlite"


class ReadinessStatus(BaseModel):
    """Readiness probe verifying SQLite database and Redis availability."""

    status: str
    sqlite: str
    redis: str


@router.get("/health", response_model=HealthStatus, summary="Service liveness probe")
async def liveness(settings: SettingsDep) -> HealthStatus:
    """Return immediate process liveness status."""
    return HealthStatus(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
        database_engine="sqlite",
    )


@router.get("/ready", response_model=ReadinessStatus, summary="Dependency readiness probe")
async def readiness(
    response: Response,
    uow: UnitOfWorkDep,
    cache: CacheDep,
) -> ReadinessStatus:
    """Verify async SQLite execution and Redis cache responsiveness."""
    sqlite_status = "ok"
    redis_status = "ok"

    try:
        await uow.session.execute(text("SELECT 1"))
    except Exception:
        sqlite_status = "error"

    try:
        await cache.get("health:ping")
    except Exception:
        redis_status = "error"

    overall_ok = sqlite_status == "ok" and redis_status == "ok"
    if not overall_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessStatus(
        status="ok" if overall_ok else "degraded",
        sqlite=sqlite_status,
        redis=redis_status,
    )
