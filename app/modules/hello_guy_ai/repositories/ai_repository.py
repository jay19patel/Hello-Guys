"""Async SQLAlchemy repositories for AI threads, runs, models, agents, KB, memory, triggers."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.hello_guy_ai.exceptions import ThreadBusyError
from app.modules.hello_guy_ai.models.ai_models import (
    AgentMemory,
    AgentProfile,
    AIConfig,
    Document,
    KnowledgeBase,
    LLMModel,
    Message,
    Run,
    Thread,
    Trigger,
)


class AIConfigRepository(SQLAlchemyRepository[AIConfig, int]):
    model = AIConfig

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AIConfig)

    async def get_singleton(self) -> AIConfig:
        cfg = await self.get_by_id(1)
        if cfg is None:
            cfg = AIConfig(id=1)
            await self.add(cfg)
        return cfg


class LLMModelRepository(SQLAlchemyRepository[LLMModel, int]):
    model = LLMModel

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, LLMModel)

    async def get_by_name(self, name: str) -> LLMModel | None:
        stmt = select(LLMModel).where(LLMModel.name == name.strip())
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_default_chat_model(self) -> LLMModel | None:
        stmt = (
            select(LLMModel)
            .where(LLMModel.kind == "chat", LLMModel.is_active.is_(True))
            .order_by(LLMModel.is_default.desc(), LLMModel.id.asc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def clear_defaults(self, kind: str) -> None:
        stmt = update(LLMModel).where(LLMModel.kind == kind).values(is_default=False)
        await self._session.execute(stmt)


class AgentProfileRepository(SQLAlchemyRepository[AgentProfile, int]):
    model = AgentProfile

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AgentProfile)

    async def get_by_agent_id(self, agent_id: str) -> AgentProfile | None:
        stmt = select(AgentProfile).where(AgentProfile.agent_id == agent_id.strip())
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_active(self) -> Sequence[AgentProfile]:
        stmt = (
            select(AgentProfile)
            .where(AgentProfile.is_active.is_(True))
            .order_by(AgentProfile.id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def delete_by_agent_ids(self, agent_ids: tuple[str, ...] | list[str]) -> int:
        if not agent_ids:
            return 0
        stmt = select(AgentProfile).where(AgentProfile.agent_id.in_(tuple(agent_ids)))
        rows = (await self._session.execute(stmt)).scalars().all()
        for row in rows:
            await self._session.delete(row)
        return len(rows)


class ThreadRepository(SQLAlchemyRepository[Thread, str]):
    model = Thread

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Thread)

    async def list_for_user(
        self,
        *,
        user_id: int | None = None,
        offset: int = 0,
        limit: int = 20,
        exclude_sources: tuple[str, ...] = (),
    ) -> tuple[Sequence[Thread], int]:
        stmt = select(Thread)
        count_stmt = select(func.count(Thread.id))
        if user_id is not None:
            stmt = stmt.where(Thread.user_id == user_id)
            count_stmt = count_stmt.where(Thread.user_id == user_id)
        if exclude_sources:
            stmt = stmt.where(Thread.source.notin_(exclude_sources))
            count_stmt = count_stmt.where(Thread.source.notin_(exclude_sources))
        stmt = stmt.order_by(Thread.updated_at.desc()).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def delete_thread(self, thread: Thread) -> None:
        await self._session.delete(thread)


class RunRepository(SQLAlchemyRepository[Run, str]):
    model = Run

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Run)

    async def create_active_run(self, run: Run) -> Run:
        try:
            async with self._session.begin_nested():
                self._session.add(run)
                await self._session.flush()
        except IntegrityError as exc:
            raise ThreadBusyError(f"Thread '{run.thread_id}' already has an active run.") from exc
        return run

    async def recover_stale_runs(self, thread_id: str, *, stale_seconds: int = 120) -> int:
        """Fail orphaned queued/running runs whose worker or request died."""
        now = datetime.now(UTC)
        running_cutoff = now - timedelta(seconds=stale_seconds)
        queued_cutoff = now - timedelta(seconds=15)
        stmt = (
            update(Run)
            .where(
                Run.thread_id == thread_id,
                (
                    ((Run.status == "running") & (Run.updated_at < running_cutoff))
                    | ((Run.status == "queued") & (Run.updated_at < queued_cutoff))
                ),
            )
            .values(
                status="failed",
                error_message="Previous run timed out or was interrupted.",
                updated_at=now,
            )
        )
        res = await self._session.execute(stmt)
        await self._session.flush()
        return int(getattr(res, "rowcount", 0) or 0)

    async def clear_active_runs(self, thread_id: str) -> int:
        """Explicitly mark any active/paused runs on a thread as stopped."""
        now = datetime.now(UTC)
        stmt = (
            update(Run)
            .where(Run.thread_id == thread_id, Run.status.in_(("queued", "running", "paused")))
            .values(
                status="stopped",
                error_message="Cleared by user reset.",
                updated_at=now,
            )
        )
        res = await self._session.execute(stmt)
        await self._session.flush()
        return int(getattr(res, "rowcount", 0) or 0)

    async def tokens_used_since(self, *, user_id: int, since: datetime) -> int:
        stmt = (
            select(func.coalesce(func.sum(Run.prompt_tokens + Run.completion_tokens), 0))
            .join(Thread, Run.thread_id == Thread.id)
            .where(Thread.user_id == user_id, Run.created_at >= since)
        )
        return int((await self._session.execute(stmt)).scalar_one())


class MessageRepository(SQLAlchemyRepository[Message, int]):
    model = Message

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Message)

    async def list_for_thread(self, thread_id: str, *, limit: int = 100) -> Sequence[Message]:
        """Latest `limit` messages of the thread, oldest first."""
        stmt = (
            select(Message)
            .where(Message.thread_id == thread_id)
            .order_by(Message.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return list(reversed(rows))

    async def summarize_threads(self, thread_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Return count, first user prompt, and latest message snippet per thread."""
        if not thread_ids:
            return {}
        stmt = (
            select(Message)
            .where(
                Message.thread_id.in_(thread_ids),
                Message.role.in_(("user", "assistant")),
                Message.content != "",
            )
            .order_by(Message.id.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        summaries: dict[str, dict[str, Any]] = {}
        for msg in rows:
            text = " ".join((msg.content or "").split())
            if not text:
                continue
            entry = summaries.setdefault(
                msg.thread_id,
                {
                    "count": 0,
                    "first_user": "",
                    "last_preview": "",
                    "last_role": "",
                    "last_at": None,
                },
            )
            entry["count"] += 1
            if msg.role == "user" and not entry["first_user"]:
                entry["first_user"] = text[:72]
            entry["last_preview"] = text[:96]
            entry["last_role"] = msg.role
            entry["last_at"] = msg.created_at
        return summaries


class KnowledgeRepository(SQLAlchemyRepository[KnowledgeBase, int]):
    model = KnowledgeBase

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, KnowledgeBase)

    async def get_by_slug(self, slug: str) -> KnowledgeBase | None:
        stmt = select(KnowledgeBase).where(KnowledgeBase.slug == slug.strip())
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def add_document(self, doc: Document) -> Document:
        self._session.add(doc)
        await self._session.flush()
        return doc

    async def list_enabled_documents(self) -> Sequence[Document]:
        stmt = (
            select(Document)
            .join(KnowledgeBase, Document.knowledge_base_id == KnowledgeBase.id)
            .where(KnowledgeBase.enabled.is_(True))
        )
        return (await self._session.execute(stmt)).scalars().all()


class AgentMemoryRepository(SQLAlchemyRepository[AgentMemory, int]):
    model = AgentMemory

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AgentMemory)

    async def list_for_agent(
        self, *, agent_id: str, user_id: int | None = None, limit: int = 20
    ) -> Sequence[AgentMemory]:
        stmt = select(AgentMemory).where(AgentMemory.agent_id == agent_id)
        if user_id is not None:
            stmt = stmt.where(
                (AgentMemory.scope == "agent")
                | ((AgentMemory.scope == "user") & (AgentMemory.user_id == user_id))
            )
        stmt = stmt.order_by(AgentMemory.created_at.desc()).limit(limit)
        return (await self._session.execute(stmt)).scalars().all()


class TriggerRepository(SQLAlchemyRepository[Trigger, int]):
    model = Trigger

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Trigger)

    async def get_by_name(self, name: str) -> Trigger | None:
        stmt = select(Trigger).where(Trigger.name == name.strip())
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_enabled(self, *, event_type: str | None = None) -> Sequence[Trigger]:
        stmt = select(Trigger).where(Trigger.enabled.is_(True))
        if event_type is not None:
            stmt = stmt.where(Trigger.event_type == event_type)
        return (await self._session.execute(stmt)).scalars().all()
