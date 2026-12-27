"""FastAPI Depends() wiring for hello_guy_ai connecting CRM, Google Workspace, and Ops tools."""

from typing import Annotated

from fastapi import Depends

from app.core.cache import CachePort
from app.core.dependencies import (
    CacheDep,
    CipherDep,
    HttpClientDep,
    RealtimeHubDep,
    SettingsDep,
    UnitOfWorkDep,
)
from app.core.events import EventBus
from app.core.http_client import ExternalHttpClient
from app.core.realtime import RealtimeHub
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.channels.dependencies import ChannelServiceDep, get_channel_service
from app.modules.channels.services.channel_service import ChannelService
from app.modules.crm.dependencies import (
    BillingServiceDep,
    CustomerServiceDep,
    OpportunityServiceDep,
    get_billing_service,
)
from app.modules.crm.dependencies import (
    MeetingServiceDep as CrmMeetingServiceDep,
)
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    CustomerFactRepository,
    CustomerRepository,
    MeetingRepository,
    MeetingTranscriptRepository,
    OpportunityRepository,
    ServiceRepository,
)
from app.modules.crm.services.billing_analytics_service import BillingService
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.meeting_service import MeetingService as CrmMeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.google_workspace.dependencies import (
    GmailDep,
    GoogleCalendarDep,
    GoogleDriveDep,
    GoogleSheetsDep,
)
from app.modules.google_workspace.repositories.google_repository import (
    GoogleAccountRepository,
    GoogleFileRepository,
)
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.gmail_service import GmailService
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService
from app.modules.hello_guy_ai.engine.domain_tools import build_default_tool_registry
from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway, LLMGateway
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
    TriggerRepository,
)
from app.modules.hello_guy_ai.services.ai_mode import ensure_ai_enabled
from app.modules.hello_guy_ai.services.chat_service import ChatService
from app.modules.hello_guy_ai.services.console_service import AIConsoleService
from app.modules.hello_guy_ai.services.meeting_service import (
    MeetingService,
    resolve_effective_stt,
    resolve_effective_tts,
)
from app.modules.hello_guy_ai.services.voice_service import (
    EdgeWhisperSpeechAdapter,
    language_voices,
)
from app.modules.pms.dependencies import ProjectServiceDep
from app.modules.pms.repositories.pms_repository import (
    MilestoneRepository,
    ProjectRepository,
    TaskRepository,
)
from app.modules.pms.services.pms_service import ProjectService
from app.modules.workspace_ops.dependencies import FollowUpServiceDep
from app.modules.workspace_ops.repositories.followup_repository import (
    FollowUpChannelRepository,
    FollowUpRepository,
)
from app.modules.workspace_ops.repositories.notification_repository import NotificationRepository
from app.modules.workspace_ops.services.followup_service import FollowUpService
from app.modules.workspace_ops.services.notification_service import NotificationService


def get_llm_gateway(http: HttpClientDep) -> LLMGateway:
    return LiteLLMGateway(http)


def build_chat_service_core(
    *,
    uow: SQLAlchemyUnitOfWork,
    cipher: CipherService,
    cache: CachePort,
    realtime: RealtimeHub,
    llm: LLMGateway,
    customers: CustomerService,
    opportunities: OpportunityService,
    meetings: CrmMeetingService,
    followups: FollowUpService,
    calendar: GoogleCalendarService,
    sheets: GoogleSheetsService,
    drive: GoogleDriveService,
    pms: ProjectService,
    billing: BillingService,
    channels: ChannelService,
    gmail: GmailService,
) -> ChatService:
    """Build ChatService with complete tool registry and delegation support."""
    # Mutable holder enables recursive multi-agent delegation cleanly through the same runner.
    chat_holder: dict[str, ChatService] = {}

    async def _delegate_handler(target_agent_id: str, instruction: str, ctx: ToolContext) -> str:
        return await chat_holder["svc"].delegate(
            target_agent_id=target_agent_id,
            instruction=instruction,
            parent_ctx=ctx,
        )

    tool_registry = build_default_tool_registry(
        customers=customers,
        opportunities=opportunities,
        meetings=meetings,
        followups=followups,
        calendar=calendar,
        sheets=sheets,
        drive=drive,
        pms=pms,
        billing=billing,
        channels=channels,
        gmail=gmail,
        notifier=NotificationService(
            uow=uow, repo=NotificationRepository(uow.session), realtime=realtime
        ),
        cache=cache,
        session=uow.session,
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
        tools=tool_registry,
        llm=llm,
        cipher=cipher,
        cache=cache,
        realtime=realtime,
    )

    chat_service = ChatService(
        uow=uow,
        threads=ThreadRepository(uow.session),
        runs=RunRepository(uow.session),
        messages=MessageRepository(uow.session),
        agents=AgentProfileRepository(uow.session),
        runner=runner,
        ai_configs=AIConfigRepository(uow.session),
    )
    chat_holder["svc"] = chat_service
    return chat_service


async def build_call_services(
    uow: SQLAlchemyUnitOfWork,
    *,
    cipher: CipherService,
    cache: CachePort,
    realtime: RealtimeHub,
    http: ExternalHttpClient,
    event_bus: EventBus,
    user_id: int,
) -> tuple[MeetingService, EdgeWhisperSpeechAdapter]:
    """Construct scoped MeetingService and SpeechAdapter for WebSocket call turns."""
    llm = LiteLLMGateway(http)
    google_oauth = GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        cipher=cipher,
        cache=cache,
        http=http,
        current_user_id=lambda: user_id,
    )
    calendar = GoogleCalendarService(oauth=google_oauth, http=http)
    sheets = GoogleSheetsService(
        uow=uow, files=GoogleFileRepository(uow.session), oauth=google_oauth, http=http
    )
    drive = GoogleDriveService(
        uow=uow, files=GoogleFileRepository(uow.session), oauth=google_oauth, http=http
    )
    gmail = GmailService(oauth=google_oauth, http=http)
    customers = CustomerService(
        uow=uow,
        customers=CustomerRepository(uow.session),
        facts=CustomerFactRepository(uow.session),
        activities=ActivityRepository(uow.session),
        event_bus=event_bus,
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
    followups = FollowUpService(
        uow=uow,
        followups=FollowUpRepository(uow.session),
        channels=FollowUpChannelRepository(uow.session),
        notifier=NotificationService(
            uow=uow, repo=NotificationRepository(uow.session), realtime=realtime
        ),
    )
    pms = ProjectService(
        uow=uow,
        projects=ProjectRepository(uow.session),
        tasks=TaskRepository(uow.session),
        milestones=MilestoneRepository(uow.session),
    )
    chat_service = build_chat_service_core(
        uow=uow,
        cipher=cipher,
        cache=cache,
        realtime=realtime,
        llm=llm,
        customers=customers,
        opportunities=opportunities,
        meetings=crm_meetings,
        followups=followups,
        calendar=calendar,
        sheets=sheets,
        drive=drive,
        pms=pms,
        billing=get_billing_service(uow),
        channels=get_channel_service(uow, http, cipher, realtime),
        gmail=gmail,
    )
    ai_configs = AIConfigRepository(uow.session)
    cfg = await ai_configs.get_singleton()
    stt = resolve_effective_stt(cfg, cipher)
    tts = resolve_effective_tts(cfg, cipher)
    speech = EdgeWhisperSpeechAdapter(
        stt_base_url=stt["base_url"],
        stt_api_key=stt["api_key"],
        stt_model=stt["model"],
        voices=language_voices(cfg),
        tts_provider=tts["provider"],
        tts_base_url=tts["base_url"],
        tts_model=tts["model"],
        tts_api_key=tts["api_key"],
    )
    meeting_service = MeetingService(
        chat=chat_service,
        ai_configs=ai_configs,
        models=LLMModelRepository(uow.session),
        cipher=cipher,
        llm=llm,
    )
    return meeting_service, speech


def get_chat_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    realtime: RealtimeHubDep,
    llm: Annotated[LLMGateway, Depends(get_llm_gateway)],
    customers: CustomerServiceDep,
    opportunities: OpportunityServiceDep,
    meetings: CrmMeetingServiceDep,
    followups: FollowUpServiceDep,
    calendar: GoogleCalendarDep,
    sheets: GoogleSheetsDep,
    drive: GoogleDriveDep,
    pms: ProjectServiceDep,
    billing: BillingServiceDep,
    channels: ChannelServiceDep,
    gmail: GmailDep,
) -> ChatService:
    return build_chat_service_core(
        uow=uow,
        cipher=cipher,
        cache=cache,
        realtime=realtime,
        llm=llm,
        customers=customers,
        opportunities=opportunities,
        meetings=meetings,
        followups=followups,
        calendar=calendar,
        sheets=sheets,
        drive=drive,
        pms=pms,
        billing=billing,
        channels=channels,
        gmail=gmail,
    )


def get_ai_console_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    llm: Annotated[LLMGateway, Depends(get_llm_gateway)],
) -> AIConsoleService:
    return AIConsoleService(
        uow=uow,
        session=uow.session,
        ai_configs=AIConfigRepository(uow.session),
        models=LLMModelRepository(uow.session),
        agents=AgentProfileRepository(uow.session),
        knowledge=KnowledgeRepository(uow.session),
        memories=AgentMemoryRepository(uow.session),
        triggers=TriggerRepository(uow.session),
        cipher=cipher,
        llm=llm,
    )


async def get_speech_adapter(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
) -> EdgeWhisperSpeechAdapter:
    """Build SpeechPort configured from AIConfig DB settings + env fallbacks."""
    cfg = await AIConfigRepository(uow.session).get_singleton()
    stt = resolve_effective_stt(cfg, cipher)
    tts = resolve_effective_tts(cfg, cipher)
    return EdgeWhisperSpeechAdapter(
        stt_base_url=stt["base_url"],
        stt_api_key=stt["api_key"],
        stt_model=stt["model"],
        voices=language_voices(cfg),
        tts_provider=tts["provider"],
        tts_base_url=tts["base_url"],
        tts_model=tts["model"],
        tts_api_key=tts["api_key"],
    )


def get_meeting_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    llm: Annotated[LLMGateway, Depends(get_llm_gateway)],
    chat: Annotated[ChatService, Depends(get_chat_service)],
) -> MeetingService:
    """Build MeetingService for AI Meeting Room routing and realtime voice calls."""
    return MeetingService(
        chat=chat,
        ai_configs=AIConfigRepository(uow.session),
        models=LLMModelRepository(uow.session),
        cipher=cipher,
        llm=llm,
    )


async def require_ai_enabled(uow: UnitOfWorkDep, settings: SettingsDep) -> None:
    """FastAPI dependency blocking AI routes when AI master switch is OFF."""
    await ensure_ai_enabled(uow.session, settings=settings)


AIEnabledDep = Annotated[None, Depends(require_ai_enabled)]
ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
AIConsoleDep = Annotated[AIConsoleService, Depends(get_ai_console_service)]
MeetingServiceDep = Annotated[MeetingService, Depends(get_meeting_service)]
SpeechAdapterDep = Annotated[EdgeWhisperSpeechAdapter, Depends(get_speech_adapter)]
