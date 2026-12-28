"""ChatService orchestrating threads, runs, SSE streams, and multi-agent delegation."""

from datetime import UTC, datetime
from typing import Any

from app.core.base_service import BaseService
from app.core.exceptions import ForbiddenError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.hello_guy_ai.engine.agent_registry import (
    DEFAULT_AGENT_BLUEPRINTS,
    LEGACY_PROMPT_SNIPPETS,
    OBSOLETE_AGENT_IDS,
    OBSOLETE_TOOL_NAMES,
)
from app.modules.hello_guy_ai.engine.runner import AgentRunner
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext
from app.modules.hello_guy_ai.exceptions import (
    AgentNotFoundError,
    DailyTokenQuotaError,
    RunNotFoundError,
    ThreadBusyError,
    ThreadNotFoundError,
)
from app.modules.hello_guy_ai.models.ai_models import AgentProfile, Message, Run, Thread
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AgentProfileRepository,
    AIConfigRepository,
    MessageRepository,
    RunRepository,
    ThreadRepository,
)
from app.shared.schemas import Page, PageParams


class ChatService(BaseService):
    """Manages multi-agent conversations, active-run locking, delegation, and human handoff."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        threads: ThreadRepository,
        runs: RunRepository,
        messages: MessageRepository,
        agents: AgentProfileRepository,
        runner: AgentRunner,
        ai_configs: AIConfigRepository,
    ) -> None:
        self._ai_configs = ai_configs
        self._uow = uow
        self._threads = threads
        self._runs = runs
        self._messages = messages
        self._agents = agents
        self._runner = runner

    async def ensure_default_agents(self) -> list[AgentProfile]:
        """Seed streamlined AI agents idempotently and remove obsolete duplicate personas."""
        removed = await self._agents.delete_by_agent_ids(OBSOLETE_AGENT_IDS)
        created_or_existing: list[AgentProfile] = []
        changed = removed > 0
        for bp in DEFAULT_AGENT_BLUEPRINTS:
            existing = await self._agents.get_by_agent_id(bp.agent_id)
            if existing is None:
                existing = AgentProfile(
                    agent_id=bp.agent_id,
                    name=bp.name,
                    role=bp.role,
                    description=bp.description,
                    system_prompt=bp.system_prompt,
                    allowed_tools_json=list(bp.allowed_tools),
                    in_meeting=bp.agent_id != "website_assistant",
                    is_active=True,
                )
                await self._agents.add(existing)
                changed = True
            else:
                saved = list(existing.allowed_tools_json or [])
                current = [tool for tool in saved if tool not in OBSOLETE_TOOL_NAMES]
                missing = [tool for tool in bp.allowed_tools if tool not in current]
                if missing or current != saved:
                    existing.allowed_tools_json = [*current, *missing]
                    changed = True
                if (
                    "crm_assistant" in existing.system_prompt
                    or (
                        bp.agent_id == "sales_assistant"
                        and "create_customer" not in existing.system_prompt
                    )
                    or (
                        bp.agent_id == "website_assistant"
                        and (
                            "whatsapp" not in existing.system_prompt.lower()
                            or "instagram" not in existing.system_prompt.lower()
                        )
                    )
                    or any(
                        stale in existing.system_prompt
                        for stale in (
                            "studio_producer",
                            "studio_pipeline_status",
                            *LEGACY_PROMPT_SNIPPETS,
                        )
                    )
                ):
                    existing.role = bp.role
                    existing.description = bp.description
                    existing.system_prompt = bp.system_prompt
                    changed = True
            created_or_existing.append(existing)
        if changed:
            await self._uow.commit()
        return created_or_existing

    async def list_available_agents(self) -> list[AgentProfile]:
        await self.ensure_default_agents()
        return list(await self._agents.list_active())

    async def create_thread(
        self,
        *,
        agent_id: str,
        title: str = "New conversation",
        actor: AuthenticatedPrincipal,
        timezone_name: str = "Asia/Kolkata",
    ) -> Thread:
        await self.ensure_default_agents()
        agent = await self._agents.get_by_agent_id(agent_id)
        if agent is None or not agent.is_active:
            raise AgentNotFoundError(f"Agent '{agent_id}' is not active or does not exist.")
        thread = Thread(
            agent_id=agent.agent_id,
            user_id=actor.user_id,
            title=title.strip()[:200] or agent.name,
            timezone=timezone_name,
        )
        await self._threads.add(thread)
        await self._uow.commit()
        return thread

    async def get_thread(self, thread_id: str, actor: AuthenticatedPrincipal) -> Thread:
        thread = await self._threads.get_by_id(thread_id)
        if thread is None:
            raise ThreadNotFoundError(f"Thread '{thread_id}' not found.")
        # Ownerless threads (website/channel/trigger) are admin- or system-bot-only, as in Django.
        system_ok = actor.is_system_bot and thread.user_id is None
        if actor.role != UserRole.ADMIN and thread.user_id != actor.user_id and not system_ok:
            raise ForbiddenError("You do not have access to this conversation thread.")
        return thread

    async def get_run(self, run_id: str, actor: AuthenticatedPrincipal) -> Run:
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise RunNotFoundError(f"Run '{run_id}' not found.")
        await self.get_thread(run.thread_id, actor)
        return run

    async def _check_daily_quota(self, actor: AuthenticatedPrincipal) -> None:
        limit = (await self._ai_configs.get_singleton()).daily_token_limit_per_user
        since = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        used = await self._runs.tokens_used_since(user_id=actor.user_id, since=since)
        if limit and used >= limit:
            raise DailyTokenQuotaError(
                f"Daily AI token limit reached ({used}/{limit}). Try again tomorrow."
            )

    async def list_threads(
        self,
        *,
        actor: AuthenticatedPrincipal,
        params: PageParams,
        exclude_sources: tuple[str, ...] = (),
    ) -> Page[Thread]:
        uid = None if actor.role == UserRole.ADMIN else actor.user_id
        items, total = await self._threads.list_for_user(
            user_id=uid,
            offset=params.offset,
            limit=params.page_size,
            exclude_sources=exclude_sources,
        )
        return self.paginate(list(items), total, params)

    async def summarize_threads(self, thread_ids: list[str]) -> dict[str, dict[str, Any]]:
        return await self._messages.summarize_threads(thread_ids)

    async def delete_thread(self, *, thread_id: str, actor: AuthenticatedPrincipal) -> None:
        thread = await self.get_thread(thread_id, actor)
        await self._threads.delete_thread(thread)
        await self._uow.commit()

    async def list_messages(self, thread_id: str, actor: AuthenticatedPrincipal) -> list[Message]:
        await self.get_thread(thread_id, actor)
        return list(await self._messages.list_for_thread(thread_id))

    async def send_message(
        self,
        *,
        thread_id: str,
        content: str,
        actor: AuthenticatedPrincipal,
        voice_call: bool = False,
        agent_id: str | None = None,
        save_user_message: bool = True,
    ) -> tuple[Run, Message | None]:
        """Append user message, claim active Run, run AgentRunner, return Run + final reply."""
        thread = await self.get_thread(thread_id, actor)
        if thread.human_mode:
            raise ThreadBusyError("A team member is handling this chat.")
        await self._check_daily_quota(actor)
        await self._runs.recover_stale_runs(thread.id)
        if save_user_message:
            user_msg = Message(thread_id=thread.id, role="user", content=content.strip())
            await self._messages.add(user_msg)

        target_agent_id = (agent_id or thread.agent_id).strip() or thread.agent_id
        run = Run(thread_id=thread.id, agent_id=target_agent_id, status="queued")
        await self._runs.create_active_run(run)
        await self._uow.commit()

        completed_run = await self._runner.execute_run(
            run=run,
            thread=thread,
            delegation_depth=0,
            voice_call=voice_call,
        )
        messages = await self._messages.list_for_thread(thread.id)
        final_assistant = next(
            (
                m
                for m in reversed(messages)
                if m.run_id == completed_run.id and m.role == "assistant"
            ),
            None,
        )
        return completed_run, final_assistant

    async def delegate(
        self,
        *,
        target_agent_id: str,
        instruction: str,
        parent_ctx: ToolContext,
    ) -> str:
        """Delegate a sub-task to another specialist agent cleanly with cycle guard."""
        await self.ensure_default_agents()
        target = await self._agents.get_by_agent_id(target_agent_id)
        if target is None or not target.is_active:
            raise AgentNotFoundError(f"Target agent '{target_agent_id}' is unavailable.")

        sub_thread = Thread(
            agent_id=target.agent_id,
            user_id=parent_ctx.user_id,
            title=f"Delegated from {parent_ctx.agent_id}",
            source="delegation",
            timezone=parent_ctx.timezone,
        )
        await self._threads.add(sub_thread)
        await self._messages.add(
            Message(thread_id=sub_thread.id, role="user", content=instruction.strip())
        )
        sub_run = Run(thread_id=sub_thread.id, agent_id=target.agent_id, status="queued")
        await self._runs.create_active_run(sub_run)
        await self._uow.commit()

        done_run = await self._runner.execute_run(
            run=sub_run,
            thread=sub_thread,
            delegation_depth=parent_ctx.delegation_depth + 1,
            root_thread_id=parent_ctx.root_thread_id or parent_ctx.thread_id,
        )
        if done_run.status != "succeeded":
            return (
                f"Delegated agent '{target_agent_id}' ended with "
                f"status={done_run.status}: {done_run.error_message}"
            )
        msgs = await self._messages.list_for_thread(sub_thread.id)
        last_reply = next(
            (m.content for m in reversed(msgs) if m.role == "assistant" and m.content),
            "",
        )
        return last_reply or "Completed."

    async def resume_run(
        self, *, run_id: str, answers: dict[str, Any], actor: AuthenticatedPrincipal
    ) -> Run:
        run = await self.get_run(run_id, actor)
        thread = await self.get_thread(run.thread_id, actor)
        return await self._runner.resume_run(run_id=run_id, answers=answers, thread=thread)

    async def stop_run(self, *, run_id: str, actor: AuthenticatedPrincipal) -> None:
        await self.get_run(run_id, actor)
        await self._runner.request_stop(run_id)

    async def reset_thread_runs(self, *, thread_id: str, actor: AuthenticatedPrincipal) -> int:
        await self.get_thread(thread_id, actor)
        cleared = await self._runs.clear_active_runs(thread_id)
        await self._uow.commit()
        return cleared
