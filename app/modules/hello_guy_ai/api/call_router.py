"""WebSocket router for realtime hands-free AI voice calls with barge-in."""

from fastapi import APIRouter, WebSocket

from app.core.exceptions import UnauthorizedError
from app.modules.hello_guy_ai.exceptions import AIDisabledError
from app.modules.hello_guy_ai.services.voice_call_service import (
    VoiceCallSession,
    authenticate_call_websocket,
)

router = APIRouter(prefix="/ai", tags=["AI Realtime Call"])


@router.websocket("/meeting/call")
async def meeting_voice_call(websocket: WebSocket) -> None:
    """Bidirectional WebSocket voice call with VAD audio turns, barge-in, and streamed TTS."""
    try:
        actor = await authenticate_call_websocket(websocket)
    except (UnauthorizedError, AIDisabledError):
        return
    session = VoiceCallSession(websocket, actor)
    await session.run()
