"""Audit trail, scheduler inventory, and background job monitoring service."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.base_service import BaseService
from app.core.realtime import RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.workspace_ops.models.audit_job import AuditLog, JobRunLog
from app.modules.workspace_ops.repositories.ops_log_repository import (
    AuditLogRepository,
    JobRunLogRepository,
)
from app.shared.constants import CALENDAR_SYNC_MINUTES
from app.shared.schemas import Page, PageParams
from app.workers.job_tracker import execute_tracked_job
from app.workers.settings import (
    run_ping_task,
    run_sweep_due_followups,
    run_sync_cms_knowledge,
)

_SCHEDULER_CATALOG: tuple[dict[str, str], ...] = (
    {
        "key": "sweep_due_followups",
        "name": "Due Follow-Up Notification Sweep",
        "category": "Workspace Ops",
        "schedule": "Every 5 min",
        "summary": (
            "Scans pending follow-ups whose due time passed and delivers real-time notifications."
        ),
        "queue": "default",
    },
    {
        "key": "sync_cms_knowledge",
        "name": "CMS -> AI Knowledge Base Sync",
        "category": "CMS & RAG",
        "schedule": "Daily at 02:00",
        "summary": (
            "Re-indexes Solutions, Projects, About, FAQs, and Blogs into company-public RAG store."
        ),
        "queue": "default",
    },
    {
        "key": "sync_google_calendars",
        "name": "Google Calendar Sync",
        "category": "Google",
        "schedule": f"Every {CALENDAR_SYNC_MINUTES} min",
        "summary": "Reads everyone's Google Calendar and links customer meetings to the CRM.",
        "queue": "default",
    },
    {
        "key": "transcribe_recordings",
        "name": "Meeting Recordings to Text",
        "category": "Meetings",
        "schedule": "Every minute, when a recording is waiting",
        "summary": "Turns uploaded or recorded meeting audio into a transcript.",
        "queue": "default",
    },
    {
        "key": "ping_worker",
        "name": "Worker & SQLite Health Probe",
        "category": "Infrastructure",
        "schedule": "On-demand probe",
        "summary": "Verifies async SQLite connectivity and worker telemetry logging end-to-end.",
        "queue": "default",
    },
)


class AuditJobService(BaseService):
    """Records security audit logs and monitors background job logs."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        audits: AuditLogRepository,
        jobs: JobRunLogRepository,
    ) -> None:
        self._uow = uow
        self._audits = audits
        self._jobs = jobs

    async def log_action(
        self,
        *,
        actor_id: int | None,
        app: str,
        action: str,
        target_label: str = "",
        target_url: str = "",
        metadata: dict[str, Any] | None = None,
        ip_address: str = "",
        commit: bool = True,
    ) -> AuditLog:
        entry = AuditLog(
            actor_id=actor_id,
            app=app,
            action=action,
            target_label=target_label[:200],
            target_url=target_url[:500],
            metadata_json=metadata or {},
            ip_address=ip_address[:64],
        )
        await self._audits.add(entry)
        if commit:
            await self._uow.commit()
        return entry

    async def list_audits(
        self, *, app_name: str | None = None, params: PageParams
    ) -> Page[AuditLog]:
        items, total = await self._audits.list_recent(
            app_name=app_name, offset=params.offset, limit=params.page_size
        )
        return self.paginate(list(items), total, params)

    async def list_jobs(self, *, status: str | None = None, params: PageParams) -> Page[JobRunLog]:
        items, total = await self._jobs.list_recent(
            status=status, offset=params.offset, limit=params.page_size
        )
        return self.paginate(list(items), total, params)

    async def get_job_stats(self, *, redis_client: Any = None) -> dict[str, Any]:
        stats = await self._jobs.get_stats()
        redis_ok = False
        workers_online = 0
        if redis_client is not None:
            try:
                await redis_client.ping()
                redis_ok = True
                # arq writes "<queue_name>:health-check", e.g. "arq:queue:health-check".
                if hasattr(redis_client, "scan_iter"):
                    workers_online = 0
                    async for _ in redis_client.scan_iter(match=b"*:health-check", count=100):
                        workers_online += 1
                else:
                    keys = await redis_client.keys(b"*:health-check")
                    workers_online = len(keys)
            except Exception:
                redis_ok = False
                workers_online = 0
        return {
            **stats,
            "workers_online": workers_online,
            "redis_ok": redis_ok,
        }

    async def list_schedulers(self) -> list[dict[str, Any]]:
        from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled

        ai_on = await is_ai_enabled(self._uow.session)
        latest_map = await self._jobs.latest_by_job_name()
        rows: list[dict[str, Any]] = []
        for entry in _SCHEDULER_CATALOG:
            last = latest_map.get(entry["key"])
            is_ai_job = entry["key"] in ("sync_cms_knowledge", "transcribe_recordings")
            rows.append(
                {
                    **entry,
                    "enabled": ai_on if is_ai_job else True,
                    "last_status": last.status if last else None,
                    "last_run_at": last.started_at if last else None,
                    "last_duration_ms": last.duration_ms if last else None,
                }
            )
        return rows

    async def trigger_job(
        self,
        *,
        job_name: str,
        actor_id: int | None,
        session_factory: async_sessionmaker[AsyncSession],
        realtime: RealtimeHub,
    ) -> JobRunLog:
        runners = {
            "ping_worker": (
                "Manual worker health ping",
                run_ping_task,
            ),
            "sweep_due_followups": (
                "Manual due follow-up notification sweep",
                lambda s: run_sweep_due_followups(s, realtime=realtime),
            ),
            "sync_cms_knowledge": (
                "Manual CMS -> AI Knowledge Base re-index",
                run_sync_cms_knowledge,
            ),
        }
        detail, runner = runners[job_name]
        saved: JobRunLog = await execute_tracked_job(
            session_factory,
            job_name=job_name,
            queue="default",
            detail=detail,
            runner=runner,
        )
        await self.log_action(
            actor_id=actor_id,
            app="ops",
            action="trigger_job",
            target_label=job_name,
            target_url="/settings/jobs",
            metadata={"job_log_id": saved.id, "status": saved.status},
            commit=True,
        )
        return saved

    async def prune_job_logs(self, *, days: int = 30) -> int:
        deleted = await self._jobs.prune_older_than(days)
        await self._uow.commit()
        return deleted
