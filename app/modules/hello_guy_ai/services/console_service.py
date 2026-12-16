"""AI Console service managing LLM models, AgentProfiles, KB, Memory, Triggers & Analytics."""

import hashlib
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from croniter import croniter
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.hello_guy_ai.engine.agent_registry import DEFAULT_AGENT_BLUEPRINTS
from app.modules.hello_guy_ai.engine.llm_gateway import LLMGateway, LLMModelConfig
from app.modules.hello_guy_ai.engine.safe_expr import SafeExpressionEvaluator
from app.modules.hello_guy_ai.exceptions import AgentNotFoundError, SafeExpressionError
from app.modules.hello_guy_ai.models.ai_models import (
    AgentMemory,
    AgentProfile,
    AIConfig,
    Document,
    KnowledgeBase,
    LLMModel,
    Run,
    Thread,
    Trigger,
)
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AgentMemoryRepository,
    AgentProfileRepository,
    AIConfigRepository,
    KnowledgeRepository,
    LLMModelRepository,
    MessageRepository,
    TriggerRepository,
)


def _chunk_text(text: str, *, chunk_size: int = 800, overlap: int = 120) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        chunks.append(clean[start:end])
        if end == len(clean):
            break
        start = max(start + 1, end - overlap)
    return chunks


class AIConsoleService:
    """Admin workflows for LLM models, agents, knowledge, memory, triggers, and analytics."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        session: AsyncSession,
        ai_configs: AIConfigRepository,
        models: LLMModelRepository,
        agents: AgentProfileRepository,
        knowledge: KnowledgeRepository,
        memories: AgentMemoryRepository,
        triggers: TriggerRepository,
        cipher: CipherService,
        llm: LLMGateway | None = None,
        evaluator: SafeExpressionEvaluator | None = None,
    ) -> None:
        self._uow = uow
        self._session = session
        self._ai_configs = ai_configs
        self._models = models
        self._agents = agents
        self._knowledge = knowledge
        self._memories = memories
        self._triggers = triggers
        self._cipher = cipher
        self._llm = llm
        self._evaluator = evaluator or SafeExpressionEvaluator()

    async def register_llm_model(
        self,
        *,
        name: str,
        model_id: str,
        api_base: str,
        api_key: str,
        kind: str = "chat",
        is_default: bool = True,
        is_active: bool = True,
        params: dict[str, Any] | None = None,
    ) -> LLMModel:
        if is_default:
            await self._models.clear_defaults(kind)
        existing = await self._models.get_by_name(name)
        encrypted_key = self._cipher.encrypt(api_key.strip()) if api_key.strip() else ""
        if existing is not None:
            existing.model_id = model_id.strip()
            existing.api_base = api_base.strip()
            if encrypted_key:
                existing.api_key_encrypted = encrypted_key
            existing.is_default = is_default
            if params is not None:
                existing.params_json = params
            existing.is_active = is_active
            await self._uow.commit()
            return existing

        model = LLMModel(
            name=name.strip(),
            kind=kind,
            model_id=model_id.strip(),
            api_base=api_base.strip(),
            api_key_encrypted=encrypted_key,
            is_default=is_default,
            params_json=params or {},
            is_active=is_active,
        )
        await self._models.add(model)
        await self._uow.commit()
        return model

    async def list_llm_models(self) -> list[LLMModel]:
        return list(await self._models.list(limit=100))

    async def update_llm_model(
        self,
        model_pk: int,
        *,
        name: str | None = None,
        kind: str | None = None,
        model_id: str | None = None,
        api_base: str | None = None,
        api_key: str | None = None,
        clear_api_key: bool = False,
        is_default: bool | None = None,
        is_active: bool | None = None,
        params: dict[str, Any] | None = None,
    ) -> LLMModel:
        model = await self._models.get_by_id(model_pk)
        if model is None:
            raise NotFoundError(f"LLMModel {model_pk} not found.", code="ai.model_not_found")
        if name is not None and name.strip():
            clean_name = name.strip()[:120]
            if clean_name != model.name:
                clash = await self._models.get_by_name(clean_name)
                if clash is not None and clash.id != model.id:
                    raise ConflictError(
                        f"A model named '{clean_name}' already exists.",
                        code="ai.model_name_conflict",
                    )
                model.name = clean_name
        if kind is not None and kind in ("chat", "embedding", "image"):
            model.kind = kind
        if is_default:
            await self._models.clear_defaults(model.kind)
        if model_id is not None and model_id.strip():
            model.model_id = model_id.strip()
        if api_base is not None:
            model.api_base = api_base.strip()
        if clear_api_key:
            model.api_key_encrypted = ""
        elif api_key is not None and api_key.strip():
            model.api_key_encrypted = self._cipher.encrypt(api_key.strip())
        if is_default is not None:
            model.is_default = is_default
        if is_active is not None:
            model.is_active = is_active
        if params is not None:
            model.params_json = params
        await self._uow.commit()
        return model

    async def set_default_llm_model(self, model_pk: int) -> LLMModel:
        return await self.update_llm_model(model_pk, is_default=True, is_active=True)

    async def delete_llm_model(self, model_pk: int) -> None:
        model = await self._models.get_by_id(model_pk)
        if model is None:
            raise NotFoundError(f"LLMModel {model_pk} not found.", code="ai.model_not_found")
        await self._models.delete(model)
        await self._uow.commit()

    async def assign_agent_model(self, agent_id: str, *, llm_model_id: int | None) -> AgentProfile:
        agent = await self._agents.get_by_agent_id(agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Agent '{agent_id}' not found.")
        if llm_model_id is not None and await self._models.get_by_id(llm_model_id) is None:
            raise NotFoundError(f"LLMModel {llm_model_id} not found.", code="ai.model_not_found")
        agent.llm_model_id = llm_model_id
        await self._uow.commit()
        return agent

    async def test_llm_connection(
        self,
        *,
        saved_model_id: int | None = None,
        name: str = "",
        model_id: str = "",
        api_base: str = "",
        api_key: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._llm is None:
            return {
                "ok": False,
                "model_id": model_id,
                "provider": "",
                "latency_ms": 0,
                "reply": "",
                "error": "LLMGateway is not wired.",
            }

        resolved_params = dict(params or {})
        resolved_key = api_key.strip()
        resolved_base = api_base.strip()
        resolved_id = model_id.strip()

        try:
            if saved_model_id is not None:
                saved = await self._models.get_by_id(saved_model_id)
                if saved is None:
                    raise NotFoundError(
                        f"LLMModel {saved_model_id} not found.", code="ai.model_not_found"
                    )
                if not resolved_id:
                    resolved_id = saved.model_id
                if not resolved_base and not (params and params.get("_base_edited")):
                    resolved_base = saved.api_base
                if not resolved_params:
                    resolved_params = dict(saved.params_json)
                if not resolved_key and saved.api_key_encrypted:
                    resolved_key = self._cipher.decrypt(saved.api_key_encrypted)
            elif not resolved_key and name.strip():
                existing = await self._models.get_by_name(name.strip())
                if existing is not None and existing.api_key_encrypted:
                    resolved_key = self._cipher.decrypt(existing.api_key_encrypted)
        except ValidationError:
            return {
                "ok": False,
                "model_id": resolved_id,
                "provider": str(resolved_params.get("provider", "")).strip() or "openai-compatible",
                "latency_ms": 0,
                "reply": "",
                "error": (
                    "Stored API key was encrypted with a previous key and cannot be decrypted. "
                    "Re-enter your API key in Settings and save again."
                ),
            }

        provider = str(resolved_params.get("provider", "")).strip()
        if not provider and "/" in resolved_id:
            provider = resolved_id.split("/", 1)[0]
        provider = provider or "openai-compatible"

        cfg = LLMModelConfig(
            model_id=resolved_id,
            api_base=resolved_base,
            api_key=resolved_key,
            params={**resolved_params, "max_tokens": 32, "timeout": 12.0},
        )
        t0 = time.perf_counter()
        try:
            resp = await self._llm.complete(
                model=cfg,
                messages=[{"role": "user", "content": "Reply with OK"}],
                tools=None,
            )
            elapsed = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "model_id": resolved_id,
                "provider": provider,
                "latency_ms": elapsed,
                "reply": (resp.content or "OK").strip()[:120],
                "error": "",
            }
        except Exception as exc:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": False,
                "model_id": resolved_id,
                "provider": provider,
                "latency_ms": elapsed,
                "reply": "",
                "error": str(exc),
            }

    async def upsert_agent_profile(
        self,
        *,
        agent_id: str,
        name: str,
        role: str,
        description: str,
        system_prompt: str,
        allowed_tools: list[str],
        llm_model_id: int | None = None,
        voice: str = "",
        accent: str = "",
        in_meeting: bool = True,
        is_active: bool = True,
    ) -> AgentProfile:
        if llm_model_id is not None and await self._models.get_by_id(llm_model_id) is None:
            raise NotFoundError(f"LLMModel {llm_model_id} not found.", code="ai.model_not_found")
        existing = await self._agents.get_by_agent_id(agent_id)
        if existing is not None:
            existing.name = name
            existing.role = role
            existing.description = description
            existing.system_prompt = system_prompt
            existing.allowed_tools_json = allowed_tools
            existing.llm_model_id = llm_model_id
            existing.voice = voice
            existing.accent = accent
            existing.in_meeting = in_meeting
            existing.is_active = is_active
            await self._uow.commit()
            return existing

        profile = AgentProfile(
            agent_id=agent_id.strip(),
            name=name.strip(),
            role=role.strip(),
            description=description,
            system_prompt=system_prompt,
            allowed_tools_json=allowed_tools,
            llm_model_id=llm_model_id,
            voice=voice.strip(),
            accent=accent.strip(),
            in_meeting=in_meeting,
            is_active=is_active,
        )
        await self._agents.add(profile)
        await self._uow.commit()
        return profile

    async def update_agent_meeting_settings(
        self,
        agent_id: str,
        *,
        role: str | None = None,
        voice: str | None = None,
        accent: str | None = None,
        llm_model_id: int | None = None,
        update_llm: bool = False,
        in_meeting: bool | None = None,
    ) -> AgentProfile:
        """Update an agent's meeting role, TTS voice, accent color, LLM, and meeting toggle."""
        agent = await self._agents.get_by_agent_id(agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Agent '{agent_id}' not found.")
        if update_llm:
            if llm_model_id is not None and await self._models.get_by_id(llm_model_id) is None:
                raise NotFoundError(
                    f"LLMModel {llm_model_id} not found.", code="ai.model_not_found"
                )
            agent.llm_model_id = llm_model_id
        if role is not None:
            agent.role = role.strip()[:200]
        if voice is not None:
            agent.voice = voice.strip()[:64]
        if accent is not None:
            clean_accent = accent.strip()
            if clean_accent and len(clean_accent) == 7 and clean_accent.startswith("#"):
                agent.accent = clean_accent
        if in_meeting is not None:
            agent.in_meeting = in_meeting
        await self._uow.commit()
        return agent

    async def create_knowledge_base(
        self, *, slug: str, name: str, description: str = ""
    ) -> KnowledgeBase:
        existing = await self._knowledge.get_by_slug(slug)
        if existing is not None:
            return existing
        kb = KnowledgeBase(slug=slug.strip(), name=name.strip(), description=description)
        await self._knowledge.add(kb)
        await self._uow.commit()
        return kb

    async def ingest_document(self, *, kb_slug: str, title: str, content: str) -> Document:
        kb = await self._knowledge.get_by_slug(kb_slug)
        if kb is None:
            raise NotFoundError(f"KnowledgeBase '{kb_slug}' not found.", code="ai.kb_not_found")
        chunks = _chunk_text(content)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        doc = Document(
            knowledge_base_id=kb.id,
            title=title.strip()[:240],
            content=content,
            chunks_json=chunks,
            content_hash=digest,
        )
        await self._knowledge.add_document(doc)
        await self._uow.commit()
        return doc

    async def create_trigger(
        self,
        *,
        name: str,
        agent_id: str,
        prompt_template: str,
        event_type: str = "",
        condition_expr: str = "",
        cron_expr: str = "",
        enabled: bool = True,
    ) -> Trigger:
        if condition_expr:
            # Validate AST at registration time so disallowed syntax fails immediately.
            self._evaluator.validate(condition_expr)
        if cron_expr and not croniter.is_valid(cron_expr.strip()):
            raise SafeExpressionError(f"Invalid cron expression: {cron_expr!r}")
        seeded = any(bp.agent_id == agent_id for bp in DEFAULT_AGENT_BLUEPRINTS)
        if not seeded and await self._agents.get_by_agent_id(agent_id) is None:
            raise AgentNotFoundError(f"Agent '{agent_id}' does not exist.")
        if await self._triggers.get_by_name(name) is not None:
            raise ConflictError(f"Trigger '{name}' already exists.", code="ai.trigger_exists")

        trig = Trigger(
            name=name.strip(),
            agent_id=agent_id.strip(),
            event_type=event_type.strip(),
            condition_expr=condition_expr.strip(),
            prompt_template=prompt_template,
            cron_expr=cron_expr.strip(),
            enabled=enabled,
        )
        await self._triggers.add(trig)
        await self._uow.commit()
        return trig

    async def matching_triggers(self, *, event_type: str, context: dict[str, Any]) -> list[Trigger]:
        candidates = await self._triggers.list_enabled(event_type=event_type)
        matched: list[Trigger] = []
        for trig in candidates:
            if self._evaluator.evaluate(trig.condition_expr, context):
                trig.last_fired_at = datetime.now(UTC)
                matched.append(trig)
        if matched:
            await self._uow.commit()
        return matched

    async def list_triggers(self) -> list[Trigger]:
        return list(await self._triggers.list(limit=100))

    async def list_memories(self, *, agent_id: str) -> list[AgentMemory]:
        return list(await self._memories.list_for_agent(agent_id=agent_id, limit=50))

    async def get_settings(self) -> AIConfig:
        cfg = await self._ai_configs.get_singleton()
        await self._uow.commit()
        return cfg

    async def update_settings(
        self,
        *,
        ai_enabled: bool | None = None,
        default_system_prompt: str | None = None,
        daily_token_limit: int | None = None,
        tts_provider: str | None = None,
        tts_base_url: str | None = None,
        tts_model: str | None = None,
        tts_api_key: str | None = None,
        clear_tts_api_key: bool = False,
        tts_voice_en: str | None = None,
        tts_voice_hi: str | None = None,
        tts_voice_gu: str | None = None,
        stt_base_url: str | None = None,
        stt_model: str | None = None,
        stt_api_key: str | None = None,
        clear_stt_api_key: bool = False,
        research_topics: str | None = None,
        youtube_api_key: str | None = None,
        clear_youtube_api_key: bool = False,
    ) -> AIConfig:
        cfg = await self._ai_configs.get_singleton()
        if ai_enabled is not None:
            cfg.ai_enabled = bool(ai_enabled)
        if default_system_prompt is not None:
            cfg.default_system_prompt = default_system_prompt
        if daily_token_limit is not None:
            cfg.daily_token_limit_per_user = daily_token_limit
        if tts_provider is not None:
            cleaned_prov = tts_provider.strip().lower()
            if cleaned_prov in ("edge", "openai", "chatterbox"):
                cfg.tts_provider = cleaned_prov
        if tts_base_url is not None:
            cfg.tts_base_url = tts_base_url.strip()[:255]
        if tts_model is not None:
            cfg.tts_model = tts_model.strip()[:100]
        if clear_tts_api_key:
            cfg.tts_api_key_encrypted = ""
        elif tts_api_key is not None and tts_api_key.strip():
            cfg.tts_api_key_encrypted = self._cipher.encrypt(tts_api_key.strip())
        if tts_voice_en is not None:
            cfg.tts_voice_en = tts_voice_en.strip()[:64]
        if tts_voice_hi is not None:
            cfg.tts_voice_hi = tts_voice_hi.strip()[:64]
        if tts_voice_gu is not None:
            cfg.tts_voice_gu = tts_voice_gu.strip()[:64]
        if stt_base_url is not None:
            cfg.stt_base_url = stt_base_url.strip()[:255]
        if stt_model is not None:
            cfg.stt_model = stt_model.strip()[:100]
        if clear_stt_api_key:
            cfg.stt_api_key_encrypted = ""
        elif stt_api_key is not None and stt_api_key.strip():
            cfg.stt_api_key_encrypted = self._cipher.encrypt(stt_api_key.strip())
        if research_topics is not None:
            cfg.research_topics = research_topics.strip()[:2000]
        if clear_youtube_api_key:
            cfg.youtube_api_key_encrypted = ""
        elif youtube_api_key is not None and youtube_api_key.strip():
            cfg.youtube_api_key_encrypted = self._cipher.encrypt(youtube_api_key.strip())
        await self._uow.commit()
        return cfg

    async def get_analytics(self) -> dict[str, Any]:
        threads = int((await self._session.execute(select(func.count(Thread.id)))).scalar_one())
        runs = int((await self._session.execute(select(func.count(Run.id)))).scalar_one())
        prompt_tok = int(
            (
                await self._session.execute(select(func.coalesce(func.sum(Run.prompt_tokens), 0)))
            ).scalar_one()
        )
        comp_tok = int(
            (
                await self._session.execute(
                    select(func.coalesce(func.sum(Run.completion_tokens), 0))
                )
            ).scalar_one()
        )
        return {
            "total_threads": threads,
            "total_runs": runs,
            "prompt_tokens": prompt_tok,
            "completion_tokens": comp_tok,
            "total_tokens": prompt_tok + comp_tok,
        }

    async def list_live_runs(self) -> list[dict[str, Any]]:
        """Return currently queued, running, or paused agent executions."""
        stmt = (
            select(Run, Thread.agent_id, Thread.title, AgentProfile.name)
            .join(Thread, Run.thread_id == Thread.id)
            .outerjoin(AgentProfile, AgentProfile.agent_id == Thread.agent_id)
            .where(Run.status.in_(("queued", "running", "paused")))
            .order_by(Run.created_at.desc())
            .limit(20)
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            {
                "id": run.id,
                "thread_id": run.thread_id,
                "agent_id": agent_id,
                "assistant_name": agent_name or agent_id,
                "thread_title": thread_title or agent_id,
                "status": run.status,
                "total_tokens": (run.prompt_tokens or 0) + (run.completion_tokens or 0),
                "created_at": run.created_at.isoformat() if run.created_at else "",
            }
            for run, agent_id, thread_title, agent_name in rows
        ]

    async def get_dashboard_details(
        self,
        *,
        period: str = "30d",
        redis_client: Any = None,
        agent_id: str = "",
        status: str = "",
        q: str = "",
        page: int = 1,
        page_size: int = 15,
    ) -> dict[str, Any]:
        """Rich AI Analytics dashboard data with filtering and pagination."""
        days_map = {"7d": 7, "30d": 30, "90d": 90}
        cutoff = (
            datetime.now(UTC) - timedelta(days=days_map[period]) if period in days_map else None
        )
        base_filter = [Run.created_at >= cutoff] if cutoff is not None else []

        runs_filters: list[Any] = list(base_filter)
        clean_agent = agent_id.strip()
        clean_status = status.strip().lower()
        clean_q = q.strip()
        if clean_agent:
            runs_filters.append(Thread.agent_id == clean_agent)
        if clean_status:
            runs_filters.append(Run.status == clean_status)
        if clean_q:
            like_q = f"%{clean_q}%"
            runs_filters.append(
                or_(
                    Thread.title.ilike(like_q),
                    Thread.agent_id.ilike(like_q),
                    AgentProfile.name.ilike(like_q),
                    Run.error_message.ilike(like_q),
                )
            )

        count_stmt = (
            select(func.count(Run.id))
            .join(Thread, Run.thread_id == Thread.id)
            .outerjoin(AgentProfile, AgentProfile.agent_id == Thread.agent_id)
            .where(*runs_filters)
        )
        total_filtered = int((await self._session.execute(count_stmt)).scalar_one())
        safe_size = min(max(5, int(page_size)), 50)
        total_pages = max(1, (total_filtered + safe_size - 1) // safe_size)
        safe_page = min(max(1, int(page)), total_pages)
        offset = (safe_page - 1) * safe_size

        runs_stmt = (
            select(
                Run,
                Thread.agent_id,
                Thread.title,
                Thread.source,
                AgentProfile.name,
                AgentProfile.accent,
            )
            .join(Thread, Run.thread_id == Thread.id)
            .outerjoin(AgentProfile, AgentProfile.agent_id == Thread.agent_id)
            .where(*runs_filters)
            .order_by(Run.created_at.desc())
            .offset(offset)
            .limit(safe_size)
        )
        run_rows = (await self._session.execute(runs_stmt)).all()
        summaries = await MessageRepository(self._session).summarize_threads(
            list({run.thread_id for run, *_ in run_rows})
        )
        recent_runs = []
        for run, row_agent_id, thread_title, source, agent_name, agent_accent in run_rows:
            raw_title = (thread_title or "").strip()
            info = summaries.get(run.thread_id, {})
            is_generic = raw_title.startswith("Meeting ·") or raw_title.startswith("Chat with")
            display_title = (
                str(info.get("first_user") or "")
                if is_generic and info.get("first_user")
                else raw_title
            ) or (agent_name or row_agent_id)
            recent_runs.append(
                {
                    "id": run.id,
                    "thread_id": run.thread_id,
                    "agent_id": row_agent_id,
                    "assistant_name": agent_name or row_agent_id,
                    "accent": agent_accent or "#6366f1",
                    "thread_title": raw_title or row_agent_id,
                    "display_title": display_title,
                    "last_preview": str(info.get("last_preview") or ""),
                    "source": source or "chat",
                    "status": run.status,
                    "prompt_tokens": run.prompt_tokens,
                    "completion_tokens": run.completion_tokens,
                    "total_tokens": (run.prompt_tokens or 0) + (run.completion_tokens or 0),
                    "error_message": run.error_message,
                    "created_at": run.created_at,
                    "time_label": run.created_at.strftime("%b %d, %H:%M") if run.created_at else "",
                }
            )

        agg_stmt = (
            select(
                Thread.agent_id,
                func.count(Run.id),
                func.coalesce(func.sum(Run.prompt_tokens + Run.completion_tokens), 0),
            )
            .join(Thread, Run.thread_id == Thread.id)
            .where(*base_filter)
            .group_by(Thread.agent_id)
        )
        agent_totals: dict[str, dict[str, int]] = {
            aid: {"total": int(cnt), "tokens": int(tok)}
            for aid, cnt, tok in (await self._session.execute(agg_stmt)).all()
        }

        kb_count = int(
            (await self._session.execute(select(func.count(KnowledgeBase.id)))).scalar_one()
        )
        doc_count = int((await self._session.execute(select(func.count(Document.id)))).scalar_one())
        mem_count = int(
            (await self._session.execute(select(func.count(AgentMemory.id)))).scalar_one()
        )
        live_runs = await self.list_live_runs()
        default_model = await self._models.get_default_chat_model()

        redis_ok = False
        if redis_client is not None:
            try:
                await redis_client.ping()
                redis_ok = True
            except Exception:
                redis_ok = False

        base_totals = await self.get_analytics()
        return {
            **base_totals,
            "kb_count": kb_count,
            "doc_count": doc_count,
            "memory_count": mem_count,
            "live_runs": live_runs,
            "recent_runs": recent_runs,
            "runs_meta": {
                "page": safe_page,
                "page_size": safe_size,
                "total": total_filtered,
                "total_pages": total_pages,
                "has_prev": safe_page > 1,
                "has_next": safe_page < total_pages,
                "start_idx": offset + 1 if total_filtered else 0,
                "end_idx": min(offset + safe_size, total_filtered),
            },
            "agent_totals": agent_totals,
            "chat_model": default_model,
            "redis_ok": redis_ok,
        }
