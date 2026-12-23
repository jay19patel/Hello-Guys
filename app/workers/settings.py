"""arq worker & cron scheduler settings."""

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import CachePort, RedisCacheAdapter
from app.core.config import get_settings
from app.core.realtime import RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.shared.constants import CALENDAR_SYNC_MINUTES
from app.workers.job_tracker import (
    execute_tracked_job,
    on_job_end,
    on_job_start,
    on_shutdown,
    on_startup,
)


class _BoundSessionUoW(SQLAlchemyUnitOfWork):
    """Lightweight UnitOfWork adapter bound to an already-open worker AsyncSession."""

    def __init__(self, active_session: AsyncSession) -> None:
        self._session = active_session

    async def commit(self) -> None:
        await self.session.commit()


async def run_ping_task(session: AsyncSession) -> str:
    """Verify SQLite connectivity in worker task."""
    await session.execute(text("SELECT 1"))
    return "pong (sqlite ok)"


async def run_sweep_due_followups(
    session: AsyncSession, *, realtime: RealtimeHub | None = None
) -> str:
    """Notify once per pending follow-up when its reminder time (due - remind_before) is reached."""
    from app.modules.workspace_ops.repositories.followup_repository import FollowUpRepository
    from app.modules.workspace_ops.repositories.notification_repository import (
        NotificationRepository,
    )
    from app.modules.workspace_ops.services.followup_service import MAX_REMIND_MINUTES, as_utc
    from app.modules.workspace_ops.services.notification_service import NotificationService

    now = datetime.now(UTC)
    repo = FollowUpRepository(session)
    svc = (
        NotificationService(
            uow=_BoundSessionUoW(session),
            repo=NotificationRepository(session),
            realtime=realtime,
        )
        if realtime is not None
        else None
    )
    notified = 0
    for item in await repo.list_due_for_reminder(now, MAX_REMIND_MINUTES):
        due = as_utc(item.due_at) or now  # query excludes NULL due_at
        if due - timedelta(minutes=item.remind_before_minutes) > now:
            continue
        if not await repo.claim_for_notification(item.id, now):
            continue
        recipient = item.assigned_to_id or item.created_by_id
        if svc is not None and recipient is not None:
            early = due > now
            await svc.notify(
                user_ids=[recipient],
                title=(f"Coming up: {item.title}" if early else f"Due Follow-up: {item.title}"),
                body=item.note[:120] or f"Priority {item.priority} follow-up is due.",
                url=item.related_url or "/my-day/follow-ups",
                category="follow_up",
                level="warning" if item.priority in ("urgent", "high") else "info",
                metadata={"followup_id": item.id},
                commit=False,
            )
        notified += 1
    await session.commit()
    return f"Checked due follow-ups; notified {notified} item(s)."


async def run_sync_cms_knowledge(session: AsyncSession) -> str:
    """Refresh company-public RAG knowledge base from CMS tables."""
    from app.modules.cms.repositories.cms_repository import (
        AboutRepository,
        BlogRepository,
        CatalogRepository,
        SiteSettingsRepository,
    )
    from app.modules.cms.services.knowledge_sync import CmsKnowledgeSyncService
    from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled

    if not await is_ai_enabled(session):
        return "Skipped CMS knowledge sync (AI mode is OFF)."

    syncer = CmsKnowledgeSyncService(
        uow=_BoundSessionUoW(session),
        session=session,
        site_repo=SiteSettingsRepository(session),
        about_repo=AboutRepository(session),
        catalog_repo=CatalogRepository(session),
        blog_repo=BlogRepository(session),
    )
    docs = await syncer.sync_company_knowledge()
    await session.commit()
    return f"Synced {docs} CMS document chunks into company-public KB."


async def ping_worker(ctx: dict[str, Any]) -> str:
    """Built-in health smoke job."""
    sf = ctx["session_factory"]
    log = await execute_tracked_job(
        sf,
        job_name="ping_worker",
        queue="default",
        detail="Worker & SQLite connectivity health ping",
        message_id=str(ctx.get("job_id") or ""),
        runner=run_ping_task,
    )
    return str(log.result)


async def sweep_due_followups(ctx: dict[str, Any]) -> str:
    """Periodic follow-up reminder sweep."""
    sf = ctx["session_factory"]
    realtime: RealtimeHub | None = ctx.get("realtime_hub")
    log = await execute_tracked_job(
        sf,
        job_name="sweep_due_followups",
        queue="default",
        detail="Periodic sweep for due follow-up reminders",
        message_id=str(ctx.get("job_id") or ""),
        runner=lambda s: run_sweep_due_followups(s, realtime=realtime),
    )
    return str(log.result)


async def sync_cms_knowledge(ctx: dict[str, Any]) -> str:
    """Periodic CMS -> SQLite RAG Knowledge Base synchronization."""
    sf = ctx["session_factory"]
    log = await execute_tracked_job(
        sf,
        job_name="sync_cms_knowledge",
        queue="default",
        detail="Full re-index of CMS content into company-public RAG KB",
        message_id=str(ctx.get("job_id") or ""),
        runner=run_sync_cms_knowledge,
    )
    return str(log.result)


async def run_sync_google_calendars(session: AsyncSession, *, cache: CachePort) -> str:
    """Read every connected person's Google Calendar and link customer meetings to the CRM."""
    import httpx

    from app.core.http_client import ExternalHttpClient
    from app.core.security import CipherService
    from app.modules.crm.services.calendar_sync_service import CalendarSyncService

    settings = get_settings()
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
        return await CalendarSyncService.sync_everyone(
            uow=_BoundSessionUoW(session),
            cipher=CipherService(settings.field_encryption_key),
            cache=cache,
            http=ExternalHttpClient(client),
        )


async def sync_google_calendars(ctx: dict[str, Any]) -> str:
    """Periodic Google Calendar sync for the Meetings page."""
    log = await execute_tracked_job(
        ctx["session_factory"],
        job_name="sync_google_calendars",
        queue="default",
        detail="Read team Google Calendars into Meetings",
        message_id=str(ctx.get("job_id") or ""),
        runner=lambda s: run_sync_google_calendars(s, cache=RedisCacheAdapter(ctx["redis"])),
    )
    return str(log.result)


async def run_transcribe_recordings(session: AsyncSession) -> str:
    """Turn waiting meeting recordings into text."""
    from app.core.security import CipherService
    from app.core.storage import LocalStorageAdapter
    from app.modules.crm.services.recording_service import RecordingService
    from app.modules.hello_guy_ai.dependencies import get_speech_adapter

    settings = get_settings()
    uow = _BoundSessionUoW(session)
    speech = await get_speech_adapter(uow, CipherService(settings.field_encryption_key))
    return await RecordingService(
        uow=uow, storage=LocalStorageAdapter(settings.media_root)
    ).transcribe_waiting(speech)


async def transcribe_recordings(ctx: dict[str, Any]) -> str:
    """Every minute, but only logged as a job when there is something to do."""
    from app.core.storage import LocalStorageAdapter
    from app.modules.crm.services.recording_service import RecordingService
    from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled

    async with ctx["session_factory"]() as session:
        service = RecordingService(
            uow=_BoundSessionUoW(session),
            storage=LocalStorageAdapter(get_settings().media_root),
        )
        if not await service.has_waiting() or not await is_ai_enabled(session):
            return "Nothing to transcribe."
    log = await execute_tracked_job(
        ctx["session_factory"],
        job_name="transcribe_recordings",
        queue="default",
        detail="Turn meeting recordings into text",
        message_id=str(ctx.get("job_id") or ""),
        runner=run_transcribe_recordings,
    )
    return str(log.result)


class WorkerSettings:
    """arq worker settings with tracked background functions and schedules."""

    functions: ClassVar[list[Any]] = [
        ping_worker,
        sweep_due_followups,
        sync_cms_knowledge,
        sync_google_calendars,
        transcribe_recordings,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        # Every 5 min so a reminder is never more than 5 min late.
        cron(sweep_due_followups, minute=set(range(0, 60, 5))),
        cron(sync_cms_knowledge, hour={2}, minute={0}),
        cron(sync_google_calendars, minute=set(range(0, 60, CALENDAR_SYNC_MINUTES))),
        cron(transcribe_recordings, second=30),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    on_job_start = on_job_start
    on_job_end = on_job_end
    max_jobs = 10
    job_timeout = 3600
    # Cron hours above are workspace-local (IST), not the container's UTC clock.
    timezone = ZoneInfo(get_settings().timezone)

    @classmethod
    def get_redis_settings(cls) -> RedisSettings:
        return RedisSettings.from_dsn(get_settings().redis_url)

    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
