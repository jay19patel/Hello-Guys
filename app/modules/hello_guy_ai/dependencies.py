"""FastAPI Depends() wiring for hello_guy_ai connecting CRM, Google Workspace, and Ops tools."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import (
    CacheDep,
    CipherDep,
    HttpClientDep,
    RealtimeHubDep,
    UnitOfWorkDep,
)
from app.modules.crm.dependencies import (
    CustomerServiceDep,
    MeetingServiceDep,
    OpportunityServiceDep,
)
from app.modules.google_workspace.dependencies import (
    GoogleCalendarDep,
    GoogleDriveDep,
    GoogleSheetsDep,
)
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
from app.modules.hello_guy_ai.services.chat_service import ChatService
from app.modules.hello_guy_ai.services.console_service import AIConsoleService
from app.modules.pms.dependencies import ProjectServiceDep
from app.modules.workspace_ops.dependencies import FollowUpServiceDep


def get_llm_gateway(http: HttpClientDep) -> LLMGateway:
    return LiteLLMGateway(http)


def get_chat_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    realtime: RealtimeHubDep,
    llm: Annotated[LLMGateway, Depends(get_llm_gateway)],
    customers: CustomerServiceDep,
    opportunities: OpportunityServiceDep,
    meetings: MeetingServiceDep,
    followups: FollowUpServiceDep,
    calendar: GoogleCalendarDep,
    sheets: GoogleSheetsDep,
    drive: GoogleDriveDep,
    pms: ProjectServiceDep,
) -> ChatService:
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


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
AIConsoleDep = Annotated[AIConsoleService, Depends(get_ai_console_service)]
