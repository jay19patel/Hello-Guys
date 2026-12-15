"""arq worker & cron scheduler settings."""

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.realtime import RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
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
                url=item.related_url or "/follow-ups",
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


async def run_studio_research(
    session: AsyncSession, *, realtime: RealtimeHub | None = None, origin: str = "daily"
) -> str:
    """Run Creative Studio Google News & YouTube trend research."""
    import httpx

    from app.core.http_client import ExternalHttpClient
    from app.core.security import CipherService
    from app.modules.creative_studio.pipeline import run_research_pipeline
    from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway
    from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled

    if not await is_ai_enabled(session):
        return "Skipped Creative Studio trend research (AI mode is OFF)."

    settings = get_settings()
    cipher = CipherService(settings.field_encryption_key)
    async with httpx.AsyncClient(timeout=httpx.Timeout(240.0, connect=5.0)) as client:
        llm = LiteLLMGateway(ExternalHttpClient(client))
        return await run_research_pipeline(
            session, cipher=cipher, llm=llm, realtime=realtime, origin=origin
        )


async def studio_research_task(ctx: dict[str, Any], origin: str = "daily") -> str:
    """Tracked Creative Studio trend research task."""
    sf = ctx["session_factory"]
    realtime: RealtimeHub | None = ctx.get("realtime_hub")
    log = await execute_tracked_job(
        sf,
        job_name="studio_research_task",
        queue="default",
        detail="Research news & YouTube for Creative Studio ideas",
        message_id=str(ctx.get("job_id") or ""),
        runner=lambda s: run_studio_research(s, realtime=realtime, origin=origin),
    )
    return str(log.result)


async def studio_script_task(ctx: dict[str, Any], asset_id: int) -> str:
    """Tracked Creative Studio script-writing task."""
    import httpx

    from app.core.http_client import ExternalHttpClient
    from app.core.security import CipherService
    from app.modules.creative_studio.pipeline import run_script_pipeline
    from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway

    sf = ctx["session_factory"]
    realtime: RealtimeHub | None = ctx.get("realtime_hub")
    settings = get_settings()
    cipher = CipherService(settings.field_encryption_key)

    async def _runner(session: AsyncSession) -> str:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=5.0)) as client:
            llm = LiteLLMGateway(ExternalHttpClient(client))
            asset = await run_script_pipeline(
                session, asset_id=asset_id, cipher=cipher, llm=llm, realtime=realtime
            )
            if asset is not None and asset.status == "failed":
                raise RuntimeError(asset.error or f"Script failed for asset {asset_id}")
            return f"Scripted asset {asset_id} ({asset.status if asset else 'missing'})"

    log = await execute_tracked_job(
        sf,
        job_name="studio_script_task",
        queue="default",
        detail=f"Write Creative Studio script for asset #{asset_id}",
        message_id=str(ctx.get("job_id") or ""),
        runner=_runner,
    )
    return str(log.result)


async def studio_render_task(ctx: dict[str, Any], asset_id: int) -> str:
    """Tracked Creative Studio media rendering task."""
    import httpx

    from app.core.http_client import ExternalHttpClient
    from app.core.security import CipherService
    from app.modules.creative_studio.pipeline import run_render_pipeline
    from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway

    sf = ctx["session_factory"]
    realtime: RealtimeHub | None = ctx.get("realtime_hub")
    settings = get_settings()
    cipher = CipherService(settings.field_encryption_key)

    async def _runner(session: AsyncSession) -> str:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=5.0)) as client:
            llm = LiteLLMGateway(ExternalHttpClient(client))
            asset = await run_render_pipeline(
                session, asset_id=asset_id, cipher=cipher, llm=llm, realtime=realtime
            )
            if asset is not None and asset.status == "failed":
                raise RuntimeError(asset.error or f"Render failed for asset {asset_id}")
            return f"Rendered asset {asset_id} ({asset.status if asset else 'missing'})"

    log = await execute_tracked_job(
        sf,
        job_name="studio_render_task",
        queue="default",
        detail=f"Render Creative Studio asset #{asset_id}",
        message_id=str(ctx.get("job_id") or ""),
        runner=_runner,
    )
    return str(log.result)


class WorkerSettings:
    """arq worker settings with tracked background functions and schedules."""

    functions: ClassVar[list[Any]] = [
        ping_worker,
        sweep_due_followups,
        sync_cms_knowledge,
        studio_research_task,
        studio_script_task,
        studio_render_task,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep_due_followups, minute={0, 15, 30, 45}),
        cron(sync_cms_knowledge, hour={2}, minute={0}),
        cron(studio_research_task, hour={7}, minute={30}),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    on_job_start = on_job_start
    on_job_end = on_job_end
    max_jobs = 10
    job_timeout = 3600

    @classmethod
    def get_redis_settings(cls) -> RedisSettings:
        return RedisSettings.from_dsn(get_settings().redis_url)

    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
