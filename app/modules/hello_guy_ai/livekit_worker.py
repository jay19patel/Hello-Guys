"""LiveKit real-time AI Meeting worker (Silero VAD -> MLX/Groq STT -> Smart Router -> EdgeTTS).

Runs via `uv run python -m app.modules.hello_guy_ai.livekit_worker dev` and joins `meeting-*` rooms.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from typing import Any

import httpx
import structlog
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    cli,
    llm,
    tokenize,
    tts,
)
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions
from livekit.plugins import openai as lk_openai
from livekit.plugins import silero
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import RedisCacheAdapter
from app.core.config import AppSettings, get_settings
from app.core.database import create_session_factory, create_sqlite_engine
from app.core.events import InProcessEventBus
from app.core.http_client import ExternalHttpClient
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.realtime import RealtimeHub
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    CustomerFactRepository,
    CustomerRepository,
    MeetingRepository,
    MeetingTranscriptRepository,
    OpportunityRepository,
    ServiceRepository,
)
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.meeting_service import MeetingService as CrmMeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.google_workspace.repositories.google_repository import (
    GoogleAccountRepository,
    GoogleFileRepository,
)
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService
from app.modules.hello_guy_ai.engine.domain_tools import build_default_tool_registry
from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway
from app.modules.hello_guy_ai.engine.runner import AgentRunner
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AgentMemoryRepository,
    AgentProfileRepository,
    AIConfigRepository,
    KnowledgeRepository,
    LLMModelRepository,
    MessageRepository,
    RunRepository,
    ThreadRepository,
)
from app.modules.hello_guy_ai.services.ai_mode import resolve_ai_enabled
from app.modules.hello_guy_ai.services.chat_service import ChatService
from app.modules.hello_guy_ai.services.meeting_service import (
    MeetingService,
    resolve_effective_livekit,
    resolve_effective_stt,
)
from app.modules.hello_guy_ai.services.voice_service import (
    clean_text_for_speech,
    detect_voice,
    language_voices,
    synthesize_edge_tts,
)
from app.modules.pms.repositories.pms_repository import (
    MilestoneRepository,
    ProjectRepository,
    TaskRepository,
)
from app.modules.pms.services.pms_service import ProjectService
from app.modules.workspace_ops.repositories.followup_repository import (
    FollowUpChannelRepository,
    FollowUpRepository,
)
from app.modules.workspace_ops.repositories.notification_repository import (
    NotificationRepository,
)
from app.modules.workspace_ops.services.followup_service import FollowUpService
from app.modules.workspace_ops.services.notification_service import NotificationService

logger = structlog.get_logger(__name__)


async def _bootstrap_livekit_env() -> None:
    """Load LiveKit URL/keys from AIConfig DB into os.environ before CLI starts."""
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    cipher = CipherService(settings.field_encryption_key)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            cfg = await AIConfigRepository(session).get_singleton()
            lk = resolve_effective_livekit(cfg, cipher, settings)
            for key, env_var in (
                ("url", "LIVEKIT_URL"),
                ("api_key", "LIVEKIT_API_KEY"),
                ("api_secret", "LIVEKIT_API_SECRET"),
            ):
                if lk.get(key):
                    os.environ[env_var] = lk[key]
    except Exception:
        logger.warning("livekit_env_bootstrap_fallback", exc_info=True)
    finally:
        await engine.dispose()


class EdgeTTSPlugin(tts.TTS):
    """LiveKit TTS adapter backed by Edge TTS (auto-detects Gujarati / Hindi / English)."""

    def __init__(self, default_voice: str = "en-GB-SoniaNeural") -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=24000,
            num_channels=1,
        )
        self.current_voice = default_voice
        self.voices: dict[str, str] | None = None

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> tts.ChunkedStream:
        return _EdgeChunkedStream(tts=self, input_text=text, conn_options=conn_options)


class _EdgeChunkedStream(tts.ChunkedStream):
    """Synthesize a text chunk into MP3 frames for LiveKit's AudioEmitter."""

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        cleaned = clean_text_for_speech(self.input_text)
        if not cleaned:
            return
        tts_owner: EdgeTTSPlugin = self._tts  # type: ignore[assignment]
        chosen_voice = detect_voice(
            cleaned, requested_voice=tts_owner.current_voice, voices=tts_owner.voices
        )
        audio_bytes = await synthesize_edge_tts(cleaned, chosen_voice)
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=24000,
            num_channels=1,
            mime_type="audio/mpeg",
        )
        output_emitter.push(audio_bytes)
        output_emitter.flush()


class MeetingRouterLLM(llm.LLM):
    """Smart multi-agent router LLM dispatching spoken queries to Hello-Guys specialists."""

    def __init__(
        self,
        *,
        actor: AuthenticatedPrincipal,
        tts_plugin: EdgeTTSPlugin,
        room: Any,
        session_factory: Any,
        settings: AppSettings,
        redis_client: Redis,
        http_client: httpx.AsyncClient,
    ) -> None:
        super().__init__()
        self.actor = actor
        self.tts_plugin = tts_plugin
        self.room = room
        self.session_factory = session_factory
        self.settings = settings
        self.redis_client = redis_client
        self.http_client = http_client
        self.thread_map: dict[str, str] = {}
        self.last_agent_id: str = ""

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[Any] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: Any = None,
        tool_choice: Any = None,
        extra_kwargs: Any = None,
    ) -> llm.LLMStream:
        _ = (parallel_tool_calls, tool_choice, extra_kwargs)
        return _MeetingRouterStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )


def _build_meeting_services(
    *,
    uow: SQLAlchemyUnitOfWork,
    settings: AppSettings,
    redis_client: Redis,
    http_client: httpx.AsyncClient,
) -> tuple[ChatService, MeetingService]:
    """Assemble ChatService and MeetingService bound to one UnitOfWork."""
    cipher = CipherService(settings.field_encryption_key)
    cache = RedisCacheAdapter(redis_client)
    realtime = RealtimeHub(redis_client)
    ext_http = ExternalHttpClient(http_client)
    llm_gateway = LiteLLMGateway(ext_http)

    oauth = GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        http=ext_http,
        cipher=cipher,
        cache=cache,
    )
    calendar = GoogleCalendarService(oauth=oauth, http=ext_http)
    sheets = GoogleSheetsService(
        uow=uow, files=GoogleFileRepository(uow.session), oauth=oauth, http=ext_http
    )
    drive = GoogleDriveService(
        uow=uow, files=GoogleFileRepository(uow.session), oauth=oauth, http=ext_http
    )

    customers = CustomerService(
        uow=uow,
        customers=CustomerRepository(uow.session),
        facts=CustomerFactRepository(uow.session),
        activities=ActivityRepository(uow.session),
        event_bus=InProcessEventBus(),
    )
    opportunities = OpportunityService(
        uow=uow,
        opportunities=OpportunityRepository(uow.session),
        services=ServiceRepository(uow.session),
        activities=ActivityRepository(uow.session),
        customer_service=customers,
    )
    crm_meetings = CrmMeetingService(
        uow=uow,
        meetings=MeetingRepository(uow.session),
        transcripts=MeetingTranscriptRepository(uow.session),
        activities=ActivityRepository(uow.session),
        customers=CustomerRepository(uow.session),
        opportunities=OpportunityRepository(uow.session),
        calendar_port=calendar,
    )
    notifier = NotificationService(
        uow=uow,
        repo=NotificationRepository(uow.session),
        realtime=realtime,
    )
    followups = FollowUpService(
        uow=uow,
        followups=FollowUpRepository(uow.session),
        channels=FollowUpChannelRepository(uow.session),
        notifier=notifier,
    )
    pms = ProjectService(
        uow=uow,
        projects=ProjectRepository(uow.session),
        tasks=TaskRepository(uow.session),
        milestones=MilestoneRepository(uow.session),
    )

    holder: dict[str, ChatService] = {}

    async def _delegate_handler(target_agent_id: str, instruction: str, ctx: ToolContext) -> str:
        return await holder["chat"].delegate(
            target_agent_id=target_agent_id,
            instruction=instruction,
            parent_ctx=ctx,
        )

    registry = build_default_tool_registry(
        customers=customers,
        opportunities=opportunities,
        meetings=crm_meetings,
        followups=followups,
        calendar=calendar,
        sheets=sheets,
        drive=drive,
        pms=pms,
        knowledge_repo=KnowledgeRepository(uow.session),
        memory_repo=AgentMemoryRepository(uow.session),
        delegate_fn=_delegate_handler,
    )
    runner = AgentRunner(
        uow=uow,
        ai_configs=AIConfigRepository(uow.session),
        models=LLMModelRepository(uow.session),
        agents=AgentProfileRepository(uow.session),
        runs=RunRepository(uow.session),
        messages=MessageRepository(uow.session),
        memories=AgentMemoryRepository(uow.session),
        tools=registry,
        llm=llm_gateway,
        cipher=cipher,
        cache=cache,
        realtime=realtime,
    )
    chat_svc = ChatService(
        uow=uow,
        threads=ThreadRepository(uow.session),
        runs=RunRepository(uow.session),
        messages=MessageRepository(uow.session),
        agents=AgentProfileRepository(uow.session),
        runner=runner,
        ai_configs=AIConfigRepository(uow.session),
    )
    holder["chat"] = chat_svc
    meeting_svc = MeetingService(
        chat=chat_svc,
        ai_configs=AIConfigRepository(uow.session),
        models=LLMModelRepository(uow.session),
        cipher=cipher,
        llm=llm_gateway,
        settings=settings,
    )
    return chat_svc, meeting_svc


class _MeetingRouterStream(llm.LLMStream):
    """Routes the latest user utterance, runs specialist agent(s), and emits spoken replies."""

    def __init__(
        self,
        llm_obj: MeetingRouterLLM,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[Any],
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(llm_obj, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options)
        self._router_llm = llm_obj

    async def _run(self) -> None:
        user_text = _extract_last_user_text(self.chat_ctx)
        if not user_text:
            # Handle generate_reply(instructions=...) initial greeting cleanly without crashing.
            greeting = (
                "Namaste! The Hello-Guys AI team is ready. Ask anything in English or Hindi."
            )
            self._event_ch.send_nowait(
                llm.ChatChunk(
                    id=uuid.uuid4().hex,
                    delta=llm.ChoiceDelta(role="assistant", content=greeting),
                )
            )
            return

        await _publish_room_event(
            self._router_llm.room,
            {"type": "user_transcript", "text": user_text},
        )
        router_id = self._router_llm.last_agent_id or "general_assistant"
        await _publish_room_event(
            self._router_llm.room,
            {
                "type": "agent_status",
                "agent_id": router_id,
                "agent_name": "Smart Router",
                "role": "Routing",
                "status": "thinking",
            },
        )

        try:
            async with SQLAlchemyUnitOfWork(self._router_llm.session_factory) as uow:
                _, meeting_svc = _build_meeting_services(
                    uow=uow,
                    settings=self._router_llm.settings,
                    redis_client=self._router_llm.redis_client,
                    http_client=self._router_llm.http_client,
                )
                targets, reason = await meeting_svc.route_query(
                    message=user_text,
                    last_agent_id=self._router_llm.last_agent_id,
                )
                if len(targets) == 1:
                    self._router_llm.last_agent_id = targets[0]["id"]

                await _publish_room_event(
                    self._router_llm.room,
                    {
                        "type": "route_info",
                        "reason": reason,
                        "agents": ", ".join(t["name"] for t in targets),
                    },
                )

                for idx, agent_meta in enumerate(targets):
                    aid = agent_meta["id"]
                    self._router_llm.tts_plugin.current_voice = agent_meta.get(
                        "voice", "en-GB-SoniaNeural"
                    )
                    await _publish_room_event(
                        self._router_llm.room,
                        {
                            "type": "agent_status",
                            "agent_id": aid,
                            "agent_name": agent_meta["name"],
                            "role": agent_meta["role"],
                            "status": "thinking",
                        },
                    )
                    prompt = (
                        f"{user_text}\n(Give only {agent_meta['name']}'s concise report.)"
                        if len(targets) > 1
                        else user_text
                    )
                    result = await meeting_svc.dispatch_meeting_turn(
                        actor=self._router_llm.actor,
                        message=prompt,
                        mode=aid,
                        thread_map=self._router_llm.thread_map,
                        last_agent_id=aid,
                        voice_call=True,
                    )
                    dispatch = result["dispatches"][0]
                    self._router_llm.thread_map[aid] = dispatch["thread_id"]
                    reply_text = (
                        dispatch["reply"] or "I could not find any information for that."
                    )
                    prefix = (
                        f"{agent_meta['name']} here. " if len(targets) > 1 and idx > 0 else ""
                    )
                    full_spoken = f"{prefix}{reply_text}".strip()

                    self._router_llm.last_agent_id = aid
                    await _publish_room_event(
                        self._router_llm.room,
                        {
                            "type": "agent_status",
                            "agent_id": aid,
                            "agent_name": agent_meta["name"],
                            "role": agent_meta["role"],
                            "status": "writing",
                        },
                    )
                    await _publish_room_event(
                        self._router_llm.room,
                        {
                            "type": "agent_reply",
                            "agent_id": aid,
                            "agent_name": agent_meta["name"],
                            "role": agent_meta["role"],
                            "accent": agent_meta.get("accent", "#4f46e5"),
                            "text": reply_text,
                        },
                    )
                    self._event_ch.send_nowait(
                        llm.ChatChunk(
                            id=uuid.uuid4().hex,
                            delta=llm.ChoiceDelta(role="assistant", content=full_spoken + " "),
                        )
                    )
        except Exception as exc:
            logger.exception("livekit_meeting_turn_failed")
            err_msg = f"Sorry, I could not complete that request: {exc}"
            await _publish_room_event(
                self._router_llm.room,
                {
                    "type": "agent_reply",
                    "agent_id": "system",
                    "agent_name": "System",
                    "role": "Notice",
                    "accent": "#ef4444",
                    "text": err_msg,
                },
            )
            self._event_ch.send_nowait(
                llm.ChatChunk(
                    id=uuid.uuid4().hex,
                    delta=llm.ChoiceDelta(role="assistant", content=err_msg),
                )
            )


def _extract_last_user_text(chat_ctx: llm.ChatContext) -> str:
    for item in reversed(chat_ctx.items):
        if getattr(item, "role", None) == "user":
            content = getattr(item, "text_content", None) or getattr(item, "content", "")
            if isinstance(content, list):
                content = " ".join(str(c) for c in content)
            return str(content).strip()
    return ""


async def _publish_room_event(room: Any, payload: dict[str, Any]) -> None:
    try:
        data = json.dumps(payload).encode("utf-8")
        await room.local_participant.publish_data(data, reliable=True)
    except Exception:
        logger.debug("livekit_publish_event_failed", exc_info=True)


async def _resolve_meeting_principal(
    session_factory: Any, room_name: str
) -> AuthenticatedPrincipal | None:
    parts = (room_name or "").split("-", 2)
    if len(parts) != 3 or parts[0] != "meeting" or not parts[1].isascii() or not parts[1].isdigit():
        return None
    user_id = int(parts[1])
    async with AsyncSession(session_factory.kw["bind"], expire_on_commit=False) as session:
        stmt = select(User).where(User.id == user_id, User.is_active.is_(True))
        user = (await session.execute(stmt)).scalar_one_or_none()
        if user is None or user.role not in (UserRole.ADMIN.value, UserRole.AGENT.value):
            return None
        return AuthenticatedPrincipal(
            user_id=user.id,
            username=user.username,
            role=UserRole(user.role),
        )


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    """Join LiveKit room and run real-time VAD + STT + Smart Router + TTS."""
    await ctx.connect()
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    session_factory = create_session_factory(engine)
    cipher = CipherService(settings.field_encryption_key)
    redis_client = Redis.from_url(settings.redis_url, decode_responses=False)
    http_client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))

    try:
        actor = await _resolve_meeting_principal(session_factory, ctx.room.name)
        if actor is None:
            logger.error("livekit_unauthorized_room", room=ctx.room.name)
            return

        async with AsyncSession(engine, expire_on_commit=False) as db_session:
            cfg = await AIConfigRepository(db_session).get_singleton()
            if not resolve_ai_enabled(cfg, settings):
                logger.info("livekit_ai_disabled", room=ctx.room.name)
                return
            stt_cfg = resolve_effective_stt(cfg, cipher, settings)
            voices = language_voices(cfg, settings)

        tts_plugin = EdgeTTSPlugin()
        tts_plugin.voices = voices
        streaming_tts = tts.StreamAdapter(
            tts=tts_plugin,
            sentence_tokenizer=tokenize.basic.SentenceTokenizer(),
        )
        router_llm = MeetingRouterLLM(
            actor=actor,
            tts_plugin=tts_plugin,
            room=ctx.room,
            session_factory=session_factory,
            settings=settings,
            redis_client=redis_client,
            http_client=http_client,
        )

        agent_session: AgentSession[Any] = AgentSession(
            vad=silero.VAD.load(),
            stt=lk_openai.STT(
                detect_language=True,
                model=stt_cfg["model"],
                base_url=stt_cfg["base_url"],
                api_key=stt_cfg["api_key"],
                prompt=(
                    "नमस्ते, Hello, Creative Studio, CRM, LiveKit — "
                    "Hindi, Gujarati and English conversation."
                ),
            ),
            llm=router_llm,
            tts=streaming_tts,
            min_endpointing_delay=0.35,
            max_endpointing_delay=2.0,
            min_interruption_duration=0.65,
            false_interruption_timeout=1.5,
            resume_false_interruption=True,
        )
        agent = Agent(
            instructions="You are a team of specialist AI assistants in a live voice meeting.",
        )

        state_tasks: set[asyncio.Task[None]] = set()

        def _on_agent_state(ev: Any) -> None:
            new_state = str(getattr(ev, "new_state", "") or "")
            if new_state not in ("thinking", "speaking", "listening"):
                return
            aid = router_llm.last_agent_id or "general_assistant"
            task = asyncio.create_task(
                _publish_room_event(
                    ctx.room,
                    {
                        "type": "agent_status",
                        "agent_id": aid,
                        "agent_name": "",
                        "role": "",
                        "status": new_state,
                    },
                )
            )
            state_tasks.add(task)
            task.add_done_callback(state_tasks.discard)

        agent_session.on("agent_state_changed", _on_agent_state)
        await agent_session.start(agent=agent, room=ctx.room)
        await agent_session.generate_reply(
            instructions=(
                "Greet the user in 1 very short friendly sentence in Hindi/English "
                "and say the AI team is ready."
            )
        )
        # Keep task alive until room disconnects.
        closed = asyncio.Event()
        ctx.room.on("disconnected", lambda *_args: closed.set())
        await closed.wait()
    finally:
        await http_client.aclose()
        await redis_client.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_bootstrap_livekit_env())
    cli.run_app(server)
