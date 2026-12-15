"""Multi-agent chat, threads, runs, and SSE streaming router."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sse_starlette.sse import EventSourceResponse

from app.core.dependencies import RealtimeHubDep, UnitOfWorkDep
from app.core.exceptions import ValidationError
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.hello_guy_ai.api.schemas import (
    AgentProfileRead,
    LiveKitTokenRead,
    MeetingAgentRead,
    MeetingAskRead,
    MeetingAskRequest,
    MessageCreate,
    MessageRead,
    RunRead,
    RunResumeRequest,
    SendMessageResponse,
    SpeakRequest,
    ThreadCreate,
    ThreadRead,
    TranscribeRead,
)
from app.modules.hello_guy_ai.dependencies import (
    ChatServiceDep,
    MeetingServiceDep,
    SpeechAdapterDep,
    require_ai_enabled,
)
from app.shared.schemas import AckResponse, Page, PageParams

router = APIRouter(
    prefix="/ai",
    tags=["AI Chat & Agents"],
    dependencies=[Depends(require_ai_enabled)],
)


@router.get("/agents", response_model=list[AgentProfileRead], summary="List active AI agents")
async def list_agents(
    _principal: CurrentPrincipalDep, chat: ChatServiceDep
) -> list[AgentProfileRead]:
    agents = await chat.list_available_agents()
    return [AgentProfileRead.model_validate(a) for a in agents]


@router.get("/threads", response_model=Page[ThreadRead], summary="List conversation threads")
async def list_threads(
    principal: CurrentPrincipalDep,
    chat: ChatServiceDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[ThreadRead]:
    res = await chat.list_threads(
        actor=principal, params=PageParams(page=page, page_size=page_size)
    )
    return Page(
        items=[ThreadRead.model_validate(t) for t in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post(
    "/threads",
    response_model=ThreadRead,
    status_code=status.HTTP_201_CREATED,
    summary="Start a thread with an AI agent (defaults to 'general_assistant')",
)
async def create_thread(
    payload: ThreadCreate, principal: CurrentPrincipalDep, chat: ChatServiceDep
) -> ThreadRead:
    thread = await chat.create_thread(
        agent_id=payload.agent_id,
        title=payload.title,
        actor=principal,
        timezone_name=payload.timezone,
    )
    return ThreadRead.model_validate(thread)


@router.get(
    "/threads/{thread_id}/messages",
    response_model=list[MessageRead],
    summary="List all messages and tool trace in thread",
)
async def list_thread_messages(
    thread_id: str, principal: CurrentPrincipalDep, chat: ChatServiceDep
) -> list[MessageRead]:
    msgs = await chat.list_messages(thread_id, principal)
    return [MessageRead.model_validate(m) for m in msgs]


@router.post(
    "/threads/{thread_id}/messages",
    response_model=SendMessageResponse,
    summary="Send message and run AI agent multi-turn tool loop",
)
async def send_message(
    thread_id: str,
    payload: MessageCreate,
    principal: CurrentPrincipalDep,
    chat: ChatServiceDep,
) -> SendMessageResponse:
    run, reply = await chat.send_message(
        thread_id=thread_id, content=payload.content, actor=principal
    )
    return SendMessageResponse(
        run=RunRead.model_validate(run),
        reply=MessageRead.model_validate(reply) if reply is not None else None,
    )


@router.post("/runs/{run_id}/resume", response_model=RunRead, summary="Resume paused tool run")
async def resume_run(
    run_id: str,
    payload: RunResumeRequest,
    principal: CurrentPrincipalDep,
    chat: ChatServiceDep,
) -> RunRead:
    resumed = await chat.resume_run(run_id=run_id, answers=payload.answers, actor=principal)
    return RunRead.model_validate(resumed)


@router.post("/runs/{run_id}/stop", response_model=AckResponse, summary="Stop running AI execution")
async def stop_run(
    run_id: str, principal: CurrentPrincipalDep, chat: ChatServiceDep
) -> AckResponse:
    await chat.stop_run(run_id=run_id, actor=principal)
    return AckResponse(message="Stop signal requested.")


@router.post(
    "/threads/{thread_id}/reset",
    response_model=AckResponse,
    summary="Clear stuck or paused active runs on a thread",
)
async def reset_thread_runs(
    thread_id: str, principal: CurrentPrincipalDep, chat: ChatServiceDep
) -> AckResponse:
    cleared = await chat.reset_thread_runs(thread_id=thread_id, actor=principal)
    return AckResponse(message=f"Cleared {cleared} active run(s).")


@router.get("/runs/{run_id}/stream", summary="SSE live stream of AI run and tool events")
async def stream_run(
    run_id: str,
    principal: CurrentPrincipalDep,
    chat: ChatServiceDep,
    hub: RealtimeHubDep,
    uow: UnitOfWorkDep,
) -> EventSourceResponse:
    await chat.get_run(run_id, principal)  # ownership check before subscribing
    await uow.__aexit__(None, None, None)

    async def _gen() -> AsyncIterator[dict[str, str]]:
        async for ev in hub.subscribe(f"ai_run:{run_id}"):
            yield {"event": ev.event_type, "data": ev.to_json()}

    return EventSourceResponse(_gen())


@router.post("/voice/transcribe", response_model=TranscribeRead, summary="Transcribe audio to text")
async def transcribe_voice(
    _principal: StaffPrincipalDep,
    speech: SpeechAdapterDep,
    file: Annotated[UploadFile, File(...)],
    language: Annotated[str, Form()] = "",
) -> TranscribeRead:
    """Transcribe an uploaded browser audio clip using MLX Whisper or remote STT."""
    audio_bytes = await file.read()
    try:
        res = await speech.transcribe_with_language(
            audio_bytes,
            filename=file.filename or "recording.webm",
            language=language,
        )
    except ValueError as exc:
        raise ValidationError(str(exc), code="ai.invalid_audio") from exc
    return TranscribeRead(**res)


@router.post("/voice/speak", summary="Synthesize assistant text to MP3 audio")
async def speak_voice(
    payload: SpeakRequest,
    _principal: StaffPrincipalDep,
    speech: SpeechAdapterDep,
) -> Response:
    """Synthesize assistant text into MP3 audio via Edge TTS."""
    try:
        audio_bytes = await speech.synthesize(payload.text, voice=payload.voice)
    except ValueError as exc:
        raise ValidationError(str(exc), code="ai.invalid_tts_text") from exc
    return Response(content=audio_bytes, media_type="audio/mpeg")


@router.get("/meeting/agents", response_model=list[MeetingAgentRead], summary="List meeting agents")
async def list_meeting_agents(
    _principal: StaffPrincipalDep,
    meeting: MeetingServiceDep,
) -> list[MeetingAgentRead]:
    """Return specialist agents available in the AI Meeting Room."""
    return [MeetingAgentRead(**item) for item in await meeting.list_meeting_agents()]


@router.post("/meeting/ask", response_model=MeetingAskRead, summary="Route meeting question to AI")
async def meeting_ask(
    payload: MeetingAskRequest,
    principal: StaffPrincipalDep,
    meeting: MeetingServiceDep,
) -> MeetingAskRead:
    """Route a meeting question to the optimal specialist(s) and return replies."""
    res = await meeting.dispatch_meeting_turn(
        actor=principal,
        message=payload.message,
        mode=payload.mode,
        agent_ids=payload.agent_ids,
        thread_map=payload.thread_map,
        last_agent_id=payload.last_agent_id,
        timezone_name=payload.timezone,
    )
    return MeetingAskRead(**res)


@router.post("/meeting/token", response_model=LiveKitTokenRead, summary="Issue LiveKit room JWT")
async def meeting_livekit_token(
    principal: StaffPrincipalDep,
    meeting: MeetingServiceDep,
    room: str = "",
) -> LiveKitTokenRead:
    """Issue a LiveKit WebRTC room token for an authenticated staff user."""
    res = await meeting.issue_livekit_token(actor=principal, room=room)
    return LiveKitTokenRead(**res)
