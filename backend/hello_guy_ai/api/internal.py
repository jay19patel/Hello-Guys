"""Authenticated internal REST API endpoints (mounted under /api/ai/)."""

from uuid import UUID

from django.http import HttpResponse
from ninja import File, Form, Router, UploadedFile
from ninja.pagination import paginate
from ninja.responses import Status
from ninja.throttling import AuthRateThrottle

from hello_guy_ai.access import chat_auth
from hello_guy_ai.services import chat, meeting, voice
from hello_guy_ai.api.schemas import (
    AssistantOut,
    ErrorOut,
    FeedbackIn,
    FeedbackOut,
    LiveKitTokenIn,
    LiveKitTokenOut,
    MeetingAgentOut,
    MeetingAskIn,
    MeetingAskOut,
    MessageIn,
    MessageOut,
    ResumeIn,
    RunAccepted,
    SpeakIn,
    StopOut,
    ThreadDetailOut,
    ThreadIn,
    ThreadOut,
    ThreadRenameIn,
    TranscribeOut,
)
from hello_guy_ai.core.engine import public_questions
from hello_guy_ai.models import Run

router = Router(auth=chat_auth, tags=["internal"])
E404 = {404: ErrorOut}


# ---- assistants & threads ------------------------------------------------------


@router.get("/assistants", response=list[AssistantOut])
def list_assistants(request):
    return chat.list_assistants(request.user)


@router.get("/threads", response=list[ThreadOut])
@paginate
def list_threads(request, assistant_id: str | None = None, q: str = ""):
    return chat.threads_for(request.user, assistant_id, query=q[:100])


@router.post("/threads", response={201: ThreadOut, 403: ErrorOut, 404: ErrorOut})
def create_thread(request, payload: ThreadIn):
    thread = chat.create_thread(request.user, payload.assistant_id, payload.name)
    return Status(201, thread)


@router.get("/threads/{thread_id}", response={200: ThreadDetailOut, **E404})
def get_thread(request, thread_id: UUID):
    thread = chat.get_thread(request.user, thread_id)
    run = chat.active_run(thread)
    thread.active_run = run and {
        "id": run.pk,
        "status": run.status,
        "stream_url": chat.stream_url(run),
        "questions": public_questions(run.questions or []) if run.status == Run.Status.PAUSED else [],
    }
    return thread


@router.patch("/threads/{thread_id}", response={200: ThreadOut, 400: ErrorOut, **E404})
def rename_thread(request, thread_id: UUID, payload: ThreadRenameIn):
    return chat.rename_thread(chat.get_thread(request.user, thread_id), payload.name)


@router.delete("/threads/{thread_id}", response={204: None, 409: ErrorOut, **E404})
def delete_thread(request, thread_id: UUID):
    chat.delete_thread(chat.get_thread(request.user, thread_id))
    return Status(204, None)


# ---- messages & runs ----------------------------------------------------------------


@router.get("/threads/{thread_id}/messages", response=list[MessageOut])
@paginate
def list_messages(request, thread_id: UUID):
    return chat.chat_messages(chat.get_thread(request.user, thread_id))


@router.post(
    "/threads/{thread_id}/messages",
    response={202: RunAccepted, 400: ErrorOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut},
    throttle=[AuthRateThrottle("30/m")],
)
def send_message(request, thread_id: UUID, payload: MessageIn):
    thread = chat.get_thread(request.user, thread_id)
    message, run = chat.post_message(request.user, thread, payload.content, payload.timezone)
    return Status(202, {"run_id": run.pk, "message_id": message.pk, "stream_url": chat.stream_url(run)})


@router.post("/runs/{run_id}/resume", response={202: RunAccepted, 400: ErrorOut, 404: ErrorOut, 409: ErrorOut})
def resume_run(request, run_id: UUID, payload: ResumeIn):
    run = chat.resume_run(request.user, chat.get_run(request.user, run_id), payload.answers)
    return Status(202, {"run_id": run.pk, "stream_url": chat.stream_url(run)})


@router.post("/runs/{run_id}/stop", response={200: StopOut, **E404})
def stop_run(request, run_id: UUID):
    return {"status": chat.stop_run(request.user, chat.get_run(request.user, run_id))}


@router.post("/runs/{run_id}/feedback", response={200: FeedbackOut, 400: ErrorOut, 404: ErrorOut, 409: ErrorOut})
def feedback(request, run_id: UUID, payload: FeedbackIn):
    run = chat.get_run(request.user, run_id)
    return chat.submit_feedback(request.user, run, payload.rating, payload.comment)


# ---- voice (STT + TTS) --------------------------------------------------------------


@router.post(
    "/voice/transcribe",
    response={200: TranscribeOut, 400: ErrorOut, 502: ErrorOut},
    throttle=[AuthRateThrottle("30/m")],
)
def transcribe_voice(request, file: UploadedFile = File(...), language: str = Form("")):
    """Transcribe an uploaded browser audio clip using MLX Whisper."""
    audio_bytes = file.read()
    return voice.transcribe_audio(audio_bytes, filename=file.name or "recording.webm", language=language)


@router.post(
    "/voice/speak",
    response={400: ErrorOut, 502: ErrorOut},
    throttle=[AuthRateThrottle("60/m")],
)
def speak_voice(request, payload: SpeakIn):
    """Synthesize assistant text into MP3 audio."""
    audio_bytes = voice.synthesize_speech(payload.text, voice=payload.voice)
    return HttpResponse(audio_bytes, content_type="audio/mpeg")


# ---- AI Meeting Room (multi-agent routing + voice) -----------------------------------


@router.get("/meeting/agents", response=list[MeetingAgentOut])
def list_meeting_agents(request):
    """Return specialist agents available in the AI Meeting Room."""
    return meeting.list_meeting_agents(request.user)


@router.post(
    "/meeting/ask",
    response={200: MeetingAskOut, 400: ErrorOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut},
    throttle=[AuthRateThrottle("30/m")],
)
def meeting_ask(request, payload: MeetingAskIn):
    """Route a meeting question to the optimal specialist(s) and start their runs."""
    return meeting.dispatch_meeting_turn(
        request.user,
        payload.message,
        mode=payload.mode,
        agent_ids=payload.agent_ids,
        thread_map=payload.thread_map,
        last_agent_id=payload.last_agent_id,
        timezone=payload.timezone,
    )


@router.post("/meeting/token", response={200: LiveKitTokenOut, 403: ErrorOut, 502: ErrorOut})
def meeting_livekit_token(request, room: str = ""):
    """Issue a LiveKit WebRTC room token for an authenticated staff user."""
    import base64
    import hashlib
    import hmac
    import json
    import os
    import time
    from uuid import uuid4

    from django.conf import settings
    from hello_guy_ai.exceptions import NotAllowed, VoiceProcessingError

    if not (request.user.is_staff or request.user.is_superuser):
        raise NotAllowed("Live AI voice meetings are restricted to staff members.")

    api_key = (os.environ.get("LIVEKIT_API_KEY") or getattr(settings, "LIVEKIT_API_KEY", "") or "").strip()
    api_secret = (os.environ.get("LIVEKIT_API_SECRET") or getattr(settings, "LIVEKIT_API_SECRET", "") or "").strip()
    if settings.DEBUG:
        api_key = api_key or "devkey"
        api_secret = api_secret or "secret"
    elif not api_key or not api_secret or (api_key, api_secret) == ("devkey", "secret"):
        raise VoiceProcessingError("LiveKit server credentials are not configured.")

    public_url = os.environ.get("LIVEKIT_PUBLIC_URL", "ws://127.0.0.1:7880")
    requested = room.strip()
    prefix = f"meeting-{request.user.pk}-"
    room_name = requested if requested.startswith(prefix) and len(requested) <= 96 else f"{prefix}{uuid4().hex[:8]}"
    identity = f"user-{request.user.pk}"
    display_name = request.user.get_full_name() or request.user.get_username()

    try:
        from livekit.api import AccessToken, VideoGrants

        token = (
            AccessToken(api_key, api_secret)
            .with_identity(identity)
            .with_name(display_name)
            .with_grants(VideoGrants(room_join=True, room=room_name, can_publish=True, can_subscribe=True))
            .to_jwt()
        )
    except ImportError:
        # Generate a spec-compliant HS256 LiveKit JWT when the optional livekit-api package is absent locally.
        now = int(time.time())
        header = {"alg": "HS256", "typ": "JWT"}
        claims = {
            "iss": api_key,
            "sub": identity,
            "name": display_name,
            "nbf": now,
            "exp": now + 3600,
            "video": {"roomJoin": True, "room": room_name, "canPublish": True, "canSubscribe": True},
        }
        b64 = lambda data: base64.urlsafe_b64encode(
            json.dumps(data, separators=(",", ":")).encode("utf-8")
        ).rstrip(b"=").decode("ascii")
        signing_input = f"{b64(header)}.{b64(claims)}"
        sig = hmac.new(api_secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
        token = f"{signing_input}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode('ascii')}"

    return {"url": public_url, "token": token, "room": room_name}
