"""Worker lifecycle tracking and tracked SQLite JobRunLog execution."""

import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = structlog.get_logger(__name__)


async def execute_tracked_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_name: str,
    queue: str = "default",
    detail: str = "",
    message_id: str = "",
    runner: Callable[[AsyncSession], Awaitable[str]],
) -> Any:
    """Create a JobRunLog row, execute the async job coroutine, and persist completion state."""
    from app.modules.workspace_ops.models.audit_job import JobRunLog

    started_perf = time.perf_counter()
    started_at = datetime.now(UTC)

    async with session_factory() as session:
        entry = JobRunLog(
            job_name=job_name,
            queue=queue,
            status="running",
            message_id=message_id[:120],
            detail=detail,
            started_at=started_at,
        )
        session.add(entry)
        await session.commit()
        await session.refresh(entry)
        entry_id = entry.id

    status = "success"
    result_text = ""
    error_text = ""
    try:
        async with session_factory() as job_session:
            result_text = await runner(job_session)
    except Exception as exc:
        status = "failed"
        error_text = f"{type(exc).__name__}: {exc}"
        logger.exception("tracked_job_failed", job_name=job_name, error=error_text)

    duration_ms = max(1, round((time.perf_counter() - started_perf) * 1000))
    finished_at = datetime.now(UTC)

    async with session_factory() as finish_session:
        res = await finish_session.execute(select(JobRunLog).where(JobRunLog.id == entry_id))
        saved = res.scalar_one()
        saved.status = status
        saved.duration_ms = duration_ms
        saved.result = result_text[:2000]
        saved.error = error_text[:2000]
        saved.finished_at = finished_at
        await finish_session.commit()
        await finish_session.refresh(saved)
        return saved


async def on_startup(ctx: dict[str, Any]) -> None:
    """Initialize shared SQLite engine, settings, and RealtimeHub on arq worker boot."""
    from redis.asyncio import Redis

    from app.core.config import get_settings
    from app.core.database import create_session_factory, create_sqlite_engine
    from app.core.realtime import RealtimeHub

    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url,
        echo=settings.database_echo,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
    redis_client = Redis.from_url(settings.redis_url, decode_responses=False)
    ctx["settings"] = settings
    ctx["engine"] = engine
    ctx["session_factory"] = create_session_factory(engine)
    ctx["redis"] = redis_client
    ctx["realtime_hub"] = RealtimeHub(redis_client)
    logger.info("arq_worker_started", database="sqlite")


async def on_shutdown(ctx: dict[str, Any]) -> None:
    """Dispose worker SQLite engine and Redis cleanly on shutdown."""
    redis_client = ctx.get("redis")
    if redis_client is not None:
        await redis_client.aclose()
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("arq_worker_stopped")


async def on_job_start(ctx: dict[str, Any]) -> None:
    """Record job start timestamp in context."""
    ctx["_job_started_at"] = time.perf_counter()
    logger.info("arq_job_started", job_id=ctx.get("job_id"))


async def on_job_end(ctx: dict[str, Any]) -> None:
    """Emit structured job duration telemetry."""
    started = ctx.pop("_job_started_at", None)
    duration_ms = round((time.perf_counter() - started) * 1000, 2) if started else None
    logger.info("arq_job_finished", job_id=ctx.get("job_id"), duration_ms=duration_ms)
