"""AI Admin Console router for LLM models, agents, knowledge bases, triggers & analytics."""

from typing import Any

from fastapi import APIRouter, Depends, Request, status

from app.core.dependencies import CipherDep, SettingsDep, UnitOfWorkDep
from app.modules.auth_identity.dependencies import AdminPrincipalDep, StaffPrincipalDep
from app.modules.hello_guy_ai.api.schemas import (
    AgentModelAssignRequest,
    AgentProfileRead,
    AgentProfileUpsert,
    AIConfigRead,
    AIConfigUpdate,
    DocumentIngestRequest,
    DocumentRead,
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    LLMModelCreate,
    LLMModelRead,
    LLMModelTestRead,
    LLMModelTestRequest,
    LLMModelUpdate,
    LocalDiscoveryRead,
    TriggerCreate,
    TriggerRead,
)
from app.modules.hello_guy_ai.dependencies import (
    AIConsoleDep,
    ChatServiceDep,
    require_ai_enabled,
)
from app.modules.hello_guy_ai.services.ai_mode import build_hub_ai_status
from app.modules.hello_guy_ai.services.local_discovery import discover_local_services

router = APIRouter(prefix="/ai/console", tags=["AI Console"])
_ai_active_router = APIRouter(dependencies=[Depends(require_ai_enabled)])


@router.get("/settings", response_model=AIConfigRead, summary="Get global AI config")
async def get_settings(_admin: AdminPrincipalDep, console: AIConsoleDep) -> AIConfigRead:
    return AIConfigRead.model_validate(await console.get_settings())


@router.patch("/settings", response_model=AIConfigRead, summary="Update global AI config")
async def update_settings(
    payload: AIConfigUpdate, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> AIConfigRead:
    cfg = await console.update_settings(
        ai_enabled=payload.ai_enabled,
        default_system_prompt=payload.default_system_prompt,
        daily_token_limit=payload.daily_token_limit_per_user,
        tts_voice_en=payload.tts_voice_en,
        tts_voice_hi=payload.tts_voice_hi,
        tts_voice_gu=payload.tts_voice_gu,
        stt_base_url=payload.stt_base_url,
        stt_model=payload.stt_model,
        stt_api_key=payload.stt_api_key,
        clear_stt_api_key=payload.clear_stt_api_key,
        livekit_url=payload.livekit_url,
        livekit_public_url=payload.livekit_public_url,
        livekit_api_key=payload.livekit_api_key,
        livekit_api_secret=payload.livekit_api_secret,
        clear_livekit_api_secret=payload.clear_livekit_api_secret,
        research_topics=payload.research_topics,
        youtube_api_key=payload.youtube_api_key,
        clear_youtube_api_key=payload.clear_youtube_api_key,
    )
    return AIConfigRead.model_validate(cfg)


@router.get("/system-status", summary="Live Hub status for AI, Voice/LiveKit, TTS/STT, and Agents")
async def system_status(
    request: Request,
    _staff: StaffPrincipalDep,
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    settings: SettingsDep,
    probe: bool = True,
) -> dict[str, Any]:
    return await build_hub_ai_status(
        uow.session,
        cipher=cipher,
        redis_client=getattr(request.app.state, "redis", None),
        settings=settings,
        probe_services=probe,
    )


@_ai_active_router.post(
    "/seed-agents",
    response_model=list[AgentProfileRead],
    summary="Idempotently seed and sync default AI specialist agents",
)
async def seed_default_agents(
    _admin: AdminPrincipalDep, chat: ChatServiceDep
) -> list[AgentProfileRead]:
    return [AgentProfileRead.model_validate(a) for a in await chat.ensure_default_agents()]


@_ai_active_router.put(
    "/agents", response_model=AgentProfileRead, summary="Create or update AI agent (Admin)"
)
async def upsert_agent(
    payload: AgentProfileUpsert, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> AgentProfileRead:
    profile = await console.upsert_agent_profile(
        agent_id=payload.agent_id,
        name=payload.name,
        role=payload.role,
        description=payload.description,
        system_prompt=payload.system_prompt,
        allowed_tools=payload.allowed_tools,
        llm_model_id=payload.llm_model_id,
        voice=payload.voice,
        accent=payload.accent,
        in_meeting=payload.in_meeting,
        is_active=payload.is_active,
    )
    return AgentProfileRead.model_validate(profile)


@_ai_active_router.get(
    "/models", response_model=list[LLMModelRead], summary="List configured LLM models"
)
async def list_models(_admin: AdminPrincipalDep, console: AIConsoleDep) -> list[LLMModelRead]:
    return [LLMModelRead.model_validate(m) for m in await console.list_llm_models()]


@_ai_active_router.post(
    "/models",
    response_model=LLMModelRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register or update an LLM model (Admin)",
)
async def register_model(
    payload: LLMModelCreate, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> LLMModelRead:
    model = await console.register_llm_model(
        name=payload.name,
        model_id=payload.model_id,
        api_base=payload.api_base,
        api_key=payload.api_key,
        kind=payload.kind,
        is_default=payload.is_default,
        is_active=payload.is_active,
        params=payload.params,
    )
    return LLMModelRead.model_validate(model)


@_ai_active_router.patch(
    "/models/{model_id}", response_model=LLMModelRead, summary="Update LLM model (Admin)"
)
async def update_model(
    model_id: int, payload: LLMModelUpdate, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> LLMModelRead:
    model = await console.update_llm_model(
        model_id,
        name=payload.name,
        kind=payload.kind,
        model_id=payload.model_id,
        api_base=payload.api_base,
        api_key=payload.api_key,
        clear_api_key=payload.clear_api_key,
        is_default=payload.is_default,
        is_active=payload.is_active,
        params=payload.params,
    )
    return LLMModelRead.model_validate(model)


@_ai_active_router.post(
    "/models/{model_id}/default",
    response_model=LLMModelRead,
    summary="Set default LLM model (Admin)",
)
async def set_default_model(
    model_id: int, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> LLMModelRead:
    return LLMModelRead.model_validate(await console.set_default_llm_model(model_id))


@_ai_active_router.delete(
    "/models/{model_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete LLM model (Admin)",
)
async def delete_model(model_id: int, _admin: AdminPrincipalDep, console: AIConsoleDep) -> None:
    await console.delete_llm_model(model_id)


@_ai_active_router.post(
    "/models/test",
    response_model=LLMModelTestRead,
    summary="Test unsaved/inline LLM connection via LiteLLM (Admin)",
)
async def test_inline_model(
    payload: LLMModelTestRequest, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> LLMModelTestRead:
    res = await console.test_llm_connection(
        saved_model_id=payload.saved_model_id,
        name=payload.name,
        model_id=payload.model_id,
        api_base=payload.api_base,
        api_key=payload.api_key,
        params=payload.params,
    )
    return LLMModelTestRead(**res)


@_ai_active_router.post(
    "/models/{model_id}/test",
    response_model=LLMModelTestRead,
    summary="Test saved LLM model connection via LiteLLM (Admin)",
)
async def test_saved_model(
    model_id: int, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> LLMModelTestRead:
    res = await console.test_llm_connection(saved_model_id=model_id)
    return LLMModelTestRead(**res)


@_ai_active_router.patch(
    "/agents/{agent_id}/model",
    response_model=AgentProfileRead,
    summary="Assign LLM model to a specific agent (Admin)",
)
async def assign_agent_model(
    agent_id: str,
    payload: AgentModelAssignRequest,
    _admin: AdminPrincipalDep,
    console: AIConsoleDep,
) -> AgentProfileRead:
    profile = await console.assign_agent_model(agent_id, llm_model_id=payload.llm_model_id)
    return AgentProfileRead.model_validate(profile)


@_ai_active_router.post(
    "/knowledge",
    response_model=KnowledgeBaseRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create knowledge base (Admin)",
)
async def create_kb(
    payload: KnowledgeBaseCreate, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> KnowledgeBaseRead:
    kb = await console.create_knowledge_base(
        slug=payload.slug, name=payload.name, description=payload.description
    )
    return KnowledgeBaseRead.model_validate(kb)


@_ai_active_router.post(
    "/knowledge/{kb_slug}/documents",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest document into SQLite knowledge base (Admin)",
)
async def ingest_document(
    kb_slug: str,
    payload: DocumentIngestRequest,
    _admin: AdminPrincipalDep,
    console: AIConsoleDep,
) -> DocumentRead:
    doc = await console.ingest_document(
        kb_slug=kb_slug, title=payload.title, content=payload.content
    )
    return DocumentRead.model_validate(doc)


@_ai_active_router.get(
    "/triggers", response_model=list[TriggerRead], summary="List automation triggers"
)
async def list_triggers(_admin: AdminPrincipalDep, console: AIConsoleDep) -> list[TriggerRead]:
    return [TriggerRead.model_validate(t) for t in await console.list_triggers()]


@_ai_active_router.post(
    "/triggers",
    response_model=TriggerRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create safe-expression trigger (Admin)",
)
async def create_trigger(
    payload: TriggerCreate, _admin: AdminPrincipalDep, console: AIConsoleDep
) -> TriggerRead:
    trig = await console.create_trigger(
        name=payload.name,
        agent_id=payload.agent_id,
        prompt_template=payload.prompt_template,
        event_type=payload.event_type,
        condition_expr=payload.condition_expr,
        cron_expr=payload.cron_expr,
        enabled=payload.enabled,
    )
    return TriggerRead.model_validate(trig)


@_ai_active_router.get("/analytics", summary="Token & conversation analytics")
async def ai_analytics(_staff: StaffPrincipalDep, console: AIConsoleDep) -> dict[str, Any]:
    return await console.get_analytics()


@_ai_active_router.get("/live-runs", summary="Live queued/running/paused AI executions")
async def live_runs(_staff: StaffPrincipalDep, console: AIConsoleDep) -> dict[str, Any]:
    runs = await console.list_live_runs()
    return {"runs": runs}


@_ai_active_router.get(
    "/local-detect",
    response_model=LocalDiscoveryRead,
    summary="Auto-detect local Ollama, MLX STT, LiveKit, and Chatterbox services (Admin)",
)
async def detect_local_services(_admin: AdminPrincipalDep) -> LocalDiscoveryRead:
    """Scan local runtime endpoints and return selectable models and service URLs."""
    return await discover_local_services()


@_ai_active_router.get("/dashboard", summary="Full AI analytics dashboard payload")
async def ai_dashboard(
    request: Request,
    _staff: StaffPrincipalDep,
    console: AIConsoleDep,
    period: str = "30d",
) -> dict[str, Any]:
    return await console.get_dashboard_details(
        period=period, redis_client=getattr(request.app.state, "redis", None)
    )


router.include_router(_ai_active_router)
