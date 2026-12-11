"""AuditLog and JobRunLog repositories."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.workspace_ops.models.audit_job import AuditLog, JobRunLog


class AuditLogRepository(SQLAlchemyRepository[AuditLog, int]):
    """Persistence for security and mutation audit records."""

    model = AuditLog

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AuditLog)

    async def list_recent(
        self, *, app_name: str | None = None, offset: int = 0, limit: int = 50
    ) -> tuple[Sequence[AuditLog], int]:
        stmt = select(AuditLog)
        count_stmt = select(func.count(AuditLog.id))
        if app_name:
            stmt = stmt.where(AuditLog.app == app_name)
            count_stmt = count_stmt.where(AuditLog.app == app_name)
        stmt = stmt.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total


class JobRunLogRepository(SQLAlchemyRepository[JobRunLog, int]):
    """Persistence for background worker telemetry."""

    model = JobRunLog

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, JobRunLog)

    async def list_recent(
        self, *, status: str | None = None, offset: int = 0, limit: int = 50
    ) -> tuple[Sequence[JobRunLog], int]:
        stmt = select(JobRunLog)
        count_stmt = select(func.count(JobRunLog.id))
        if status:
            stmt = stmt.where(JobRunLog.status == status)
            count_stmt = count_stmt.where(JobRunLog.status == status)
        stmt = (
            stmt.order_by(JobRunLog.started_at.desc(), JobRunLog.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def get_stats(self) -> dict[str, int | None]:
        rows = (
            await self._session.execute(
                select(JobRunLog.status, JobRunLog.duration_ms, JobRunLog.started_at)
            )
        ).all()
        cutoff_24h = datetime.now(UTC) - timedelta(hours=24)
        total = len(rows)
        running = success = failed = failed_24h = 0
        durations: list[int] = []
        for st, dur, started in rows:
            if st == "running":
                running += 1
            elif st == "success":
                success += 1
            elif st == "failed":
                failed += 1
                cmp_started = started if started.tzinfo is not None else started.replace(tzinfo=UTC)
                if cmp_started >= cutoff_24h:
                    failed_24h += 1
            if dur is not None:
                durations.append(int(dur))
        avg_duration = round(sum(durations) / len(durations)) if durations else None
        return {
            "total": total,
            "running": running,
            "success": success,
            "failed": failed,
            "failed_24h": failed_24h,
            "avg_duration_ms": avg_duration,
        }

    async def latest_by_job_name(self) -> dict[str, JobRunLog]:
        stmt = (
            select(JobRunLog).order_by(JobRunLog.started_at.desc(), JobRunLog.id.desc()).limit(200)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        latest: dict[str, JobRunLog] = {}
        for row in rows:
            if row.job_name not in latest:
                latest[row.job_name] = row
        return latest

    async def prune_older_than(self, days: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        stmt = delete(JobRunLog).where(JobRunLog.started_at < cutoff)
        res = await self._session.execute(stmt)
        return int(getattr(res, "rowcount", 0) or 0)
