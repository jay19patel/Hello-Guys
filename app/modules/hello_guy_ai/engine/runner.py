"""Async AgentRunner executing multi-turn LLM + tool loops and SSE event streaming."""

import asyncio
import json
from typing import Any

import structlog

from app.core.cache import CachePort, safe_bump_namespace_version
from app.core.exceptions import ValidationError
from app.core.realtime import RealtimeEvent, RealtimeHub
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.hello_guy_ai.engine.llm_gateway import LLMGateway, LLMModelConfig
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry
from app.modules.hello_guy_ai.exceptions import (
    AgentNotFoundError,
    LLMConfigurationError,
    RunNotFoundError,
    ThreadBusyError,
)
from app.modules.hello_guy_ai.models.ai_models import AgentProfile, Message, Run, Thread
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AgentMemoryRepository,
    AgentProfileRepository,
    AIConfigRepository,
    LLMModelRepository,
    MessageRepository,
    RunRepository,
)

# All a website visitor's bot may use: public company knowledge and the clock.
VISITOR_TOOLS = frozenset({"search_knowledge", "get_current_datetime"})


class AgentRunner:
    """Runs multi-turn tool-calling agent loops and persists every message turn cleanly."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        ai_configs: AIConfigRepository,
        models: LLMModelRepository,
        agents: AgentProfileRepository,
        runs: RunRepository,
        messages: MessageRepository,
        memories: AgentMemoryRepository,
        tools: ToolRegistry,
        llm: LLMGateway,
        cipher: CipherService,
        cache: CachePort,
        realtime: RealtimeHub,
        max_steps: int = 12,
    ) -> None:
        self._uow = uow
        self._ai_configs = ai_configs
        self._models = models
        self._agents = agents
        self._runs = runs
        self._messages = messages
        self._memories = memories
        self._tools = tools
        self._llm = llm
        self._cipher = cipher
        self._cache = cache
        self._realtime = realtime
        self._max_steps = max_steps

    async def execute_run(
        self,
        *,
        run: Run,
        thread: Thread,
        delegation_depth: int = 0,
        voice_call: bool = False,
        root_thread_id: str = "",
    ) -> Run:
        """Execute an agent Run through tool calls until completion, pause, or stop."""
        try:
            # In try: a config error must fail the run, not leave it "queued" (locks the thread).
            target_agent_id = run.agent_id or thread.agent_id
            agent = await self._agents.get_by_agent_id(target_agent_id)
            if agent is None or not agent.is_active:
                raise AgentNotFoundError(f"Agent '{target_agent_id}' was not found or is inactive.")
            model_cfg = await self._resolve_model(agent)
            run.status = "running"
            await self._uow.commit()
            await self._emit(run.id, "run.started", {"run_id": run.id, "agent_id": agent.agent_id})

            system_prompt = await self._build_system_prompt(
                agent=agent, user_id=thread.user_id, voice_call=voice_call
            )
            history = await self._messages.list_for_thread(thread.id, limit=40)
            llm_messages = self._format_messages(system_prompt=system_prompt, history=list(history))
            # No signed-in user means a website visitor (or work delegated from one): read-only
            # public knowledge, whatever the agent's own list says. An empty list means "all".
            visitor = thread.user_id is None
            tool_names = list(agent.allowed_tools_json)
            if visitor:
                tool_names = [name for name in tool_names if name in VISITOR_TOOLS]
            tool_specs = self._tools.openai_specs(tool_names) if tool_names or not visitor else []

            for _step in range(self._max_steps):
                if await self._is_stopped(run.id):
                    run.status = "stopped"
                    await self._uow.commit()
                    await self._emit(run.id, "run.stopped", {"run_id": run.id})
                    return run

                response = await self._llm.complete(
                    model=model_cfg,
                    messages=llm_messages,
                    tools=tool_specs or None,
                )
                run.prompt_tokens += response.prompt_tokens
                run.completion_tokens += response.completion_tokens

                raw_tool_calls = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments),
                        },
                    }
                    for tc in response.tool_calls
                ]
                assistant_msg = Message(
                    thread_id=thread.id,
                    run_id=run.id,
                    role="assistant",
                    content=response.content,
                    tool_calls_json=raw_tool_calls,
                    name=agent.agent_id,
                )
                await self._messages.add(assistant_msg)
                llm_messages.append(
                    {
                        "role": "assistant",
                        "content": response.content,
                        **({"tool_calls": raw_tool_calls} if raw_tool_calls else {}),
                    }
                )

                if not response.tool_calls:
                    run.status = "succeeded"
                    await self._uow.commit()
                    await self._emit(
                        run.id,
                        "run.succeeded",
                        {"run_id": run.id, "content": response.content},
                    )
                    return run

                # Execute requested tools sequentially inside active UoW context.
                ctx = ToolContext(
                    user_id=thread.user_id,
                    agent_id=agent.agent_id,
                    thread_id=thread.id,
                    run_id=run.id,
                    timezone=thread.timezone,
                    delegation_depth=delegation_depth,
                    root_thread_id=root_thread_id or thread.id,
                )
                allowed = set(tool_names)
                any_ok = False
                for tc in response.tool_calls:
                    # Enforce the agent's whitelist: the LLM may name tools it was never offered.
                    offered = tc.name in allowed or (not allowed and not visitor)
                    tool = self._tools.get(tc.name) if offered else None
                    if tool is None:
                        result_payload = {"ok": False, "error": f"Unknown tool '{tc.name}'."}
                    else:
                        if tool.requires_confirmation and tc.id not in run.answers_json:
                            run.status = "paused"
                            run.questions_json = [
                                {"tool_call_id": tc.id, "tool": tc.name, "args": tc.arguments}
                            ]
                            await self._uow.commit()
                            await self._emit(
                                run.id,
                                "run.paused",
                                {"run_id": run.id, "questions": run.questions_json},
                            )
                            return run

                        await self._emit(
                            run.id,
                            "tool.started",
                            {"tool": tc.name, "args": tc.arguments},
                        )
                        res = await tool.execute(ctx, tc.arguments)
                        any_ok = any_ok or res.ok
                        result_payload = (
                            {"ok": True, "data": res.data}
                            if res.ok
                            else {"ok": False, "error": res.error}
                        )
                        await self._emit(
                            run.id,
                            "tool.finished",
                            {"tool": tc.name, "ok": res.ok},
                        )

                    serialized = json.dumps(result_payload, default=str)
                    await self._messages.add(
                        Message(
                            thread_id=thread.id,
                            run_id=run.id,
                            role="tool",
                            content=serialized,
                            tool_call_id=tc.id,
                            name=tc.name,
                        )
                    )
                    llm_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": serialized,
                        }
                    )

                await self._uow.commit()
                if any_ok:
                    # CRM and project pages are cached; AI writes must show up there at once.
                    await safe_bump_namespace_version(self._cache, "crm", "portal")

            # Out of steps: one last call without tools so the person still gets an answer.
            response = await self._llm.complete(model=model_cfg, messages=llm_messages, tools=None)
            run.prompt_tokens += response.prompt_tokens
            run.completion_tokens += response.completion_tokens
            await self._messages.add(
                Message(
                    thread_id=thread.id,
                    run_id=run.id,
                    role="assistant",
                    content=response.content,
                    name=agent.agent_id,
                )
            )
            run.status = "succeeded"
            await self._uow.commit()
            await self._emit(
                run.id, "run.succeeded", {"run_id": run.id, "content": response.content}
            )
            return run
        except asyncio.CancelledError:
            await self._fail_run_safely(
                run=run,
                error_message="Run interrupted or client disconnected.",
            )
            raise
        except Exception as exc:
            await self._fail_run_safely(run=run, error_message=str(exc))
            await self._emit(run.id, "run.failed", {"run_id": run.id, "error": str(exc)})
            return run

    async def _fail_run_safely(self, *, run: Run, error_message: str) -> None:
        try:
            run.status = "failed"
            run.error_message = error_message[:2000]
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            persisted = await self._runs.get_by_id(run.id)
            if persisted is not None:
                persisted.status = "failed"
                persisted.error_message = error_message[:2000]
                await self._uow.commit()

    async def resume_run(self, *, run_id: str, answers: dict[str, Any], thread: Thread) -> Run:
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise RunNotFoundError(f"Run '{run_id}' not found.")
        if run.status != "paused":
            raise ThreadBusyError(f"Run '{run_id}' is {run.status}, not waiting for answers.")
        run.answers_json = {**run.answers_json, **answers}
        return await self.execute_run(run=run, thread=thread)

    async def request_stop(self, run_id: str) -> None:
        await self._cache.set(f"ai:stop:{run_id}", b"1", ttl_seconds=600)

    async def _is_stopped(self, run_id: str) -> bool:
        return (await self._cache.get(f"ai:stop:{run_id}")) is not None

    async def _emit(self, run_id: str, event_type: str, payload: dict[str, Any]) -> None:
        try:
            await self._realtime.publish(
                f"ai_run:{run_id}", RealtimeEvent(event_type=event_type, payload=payload)
            )
        except Exception as exc:
            structlog.get_logger(__name__).warning(
                "ai_run_realtime_emit_failed", run_id=run_id, event_type=event_type, error=str(exc)
            )

    async def _resolve_model(self, agent: AgentProfile) -> LLMModelConfig:
        model = (
            await self._models.get_by_id(agent.llm_model_id)
            if agent.llm_model_id is not None
            else None
        )
        if model is None:
            model = await self._models.get_default_chat_model()
        if model is None or not model.is_active:
            raise LLMConfigurationError(
                "No active chat LLMModel configured. "
                "Register one via POST /api/v1/ai/console/models."
            )
        try:
            api_key = (
                self._cipher.decrypt(model.api_key_encrypted) if model.api_key_encrypted else ""
            )
        except ValidationError as exc:
            raise LLMConfigurationError(
                f"Stored API key for model '{model.name}' could not be decrypted "
                "(encryption key changed). Please re-enter and save it in Settings."
            ) from exc
        return LLMModelConfig(
            model_id=model.model_id,
            api_base=model.api_base,
            api_key=api_key,
            params=dict(model.params_json),
        )

    async def _build_system_prompt(
        self, *, agent: AgentProfile, user_id: int | None, voice_call: bool = False
    ) -> str:
        cfg = await self._ai_configs.get_singleton()
        parts: list[str] = []
        if cfg.default_system_prompt:
            parts.append(cfg.default_system_prompt.strip())
        if agent.system_prompt:
            parts.append(agent.system_prompt.strip())
        if voice_call:
            parts.append(
                "[LIVE VOICE CALL STYLE] Speak naturally like a sharp human teammate in a live "
                "meeting: 1 to 3 short, direct spoken sentences ONLY. Do NOT use markdown, "
                "asterisks, bullet points, or 'Report:' headers. Match the user's language: if "
                "the user speaks or asks in Hindi or Hinglish, reply in natural conversational "
                "Hindi using Devanagari script (keep product/tech terms like "
                "CRM, Lead, Projects in English). Never claim an action succeeded unless its tool "
                "returned ok=true."
            )
        elif user_id is None:
            parts.append(
                "You are chatting with a visitor on the company website. Reply in the language "
                "of their last message, in 2 to 4 short sentences. Never mention tools, agents, "
                "IDs, the CRM, the CMS or any internal system."
            )
        else:
            parts.append(
                "Reply clearly in the user's language (English, Hindi, or Hinglish) using "
                "exact IDs, statuses, or errors returned by tools."
            )
        # user_id 0 matches no user, so ownerless threads never see other users' private memories.
        memories = await self._memories.list_for_agent(
            agent_id=agent.agent_id, user_id=user_id or 0, limit=10
        )
        if memories:
            mem_lines = "\n".join(f"- {m.content}" for m in memories)
            parts.append(f"Remembered Context:\n{mem_lines}")
        return "\n\n".join(parts)

    @staticmethod
    def _format_messages(*, system_prompt: str, history: list[Message]) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = []
        if system_prompt:
            formatted.append({"role": "system", "content": system_prompt})
        # A truncated window can start with tool results whose assistant call was cut off.
        while history and history[0].role == "tool":
            history = history[1:]
        for msg in history:
            entry: dict[str, Any] = {"role": msg.role, "content": msg.content}
            if msg.tool_calls_json:
                entry["tool_calls"] = msg.tool_calls_json
            if msg.tool_call_id:
                entry["tool_call_id"] = msg.tool_call_id
            formatted.append(entry)
        return formatted
