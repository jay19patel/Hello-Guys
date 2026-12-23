"""Realtime WebSocket voice call session with barge-in and pipelined TTS streaming."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import re
from typing import Any
from uuid import uuid4

import structlog
from fastapi import WebSocket, WebSocketDisconnect

from app.core.exceptions import UnauthorizedError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.repositories.user_repository import UserRepository
from app.modules.hello_guy_ai.dependencies import build_call_services
from app.modules.hello_guy_ai.exceptions import AIDisabledError, VoiceProcessingError
from app.modules.hello_guy_ai.repositories.ai_repository import AIConfigRepository
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.modules.hello_guy_ai.services.meeting_service import split_speech_chunks
from app.modules.hello_guy_ai.services.voice_service import (
    clean_text_for_speech,
    detect_voice,
    language_voices,
)

logger = structlog.get_logger(__name__)

_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_MAX_AUDIO_FRAME_BYTES = 10 * 1024 * 1024
_GREETING_EN = "Hello! I'm live with the team — go ahead, how can I help?"
_GREETING_HI = "Namaste! Main aur aapki AI team live hain — boliye, kya help karein?"


def _extract_ws_token(websocket: WebSocket) -> str:
    """Resolve JWT token from Bearer header, query param, or session cookie."""
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    query_token = (websocket.query_params.get("token") or "").strip()
    if query_token:
        return query_token
    return (websocket.cookies.get("hg_access_token") or "").strip()


async def authenticate_call_websocket(websocket: WebSocket) -> AuthenticatedPrincipal:
    """Authenticate WebSocket caller, enforce staff RBAC, and verify AI mode is ON."""
    token = _extract_ws_token(websocket)
    if not token:
        await websocket.close(code=4401, reason="Authentication required")
        raise UnauthorizedError("Missing authentication token.")

    try:
        claims = websocket.app.state.jwt_provider.decode_access_token(token)
        user_id = int(claims["sub"])
    except Exception as exc:
        await websocket.close(code=4401, reason="Invalid or expired token")
        raise UnauthorizedError("Invalid authentication token.") from exc

    async with SQLAlchemyUnitOfWork(websocket.app.state.session_factory) as uow:
        user = await UserRepository(uow.session).get_by_id(user_id)
        if user is None or not user.is_active:
            await websocket.close(code=4401, reason="User account unavailable")
            raise UnauthorizedError("Authenticated user unavailable.")
        role = UserRole(user.role)
        if role not in (UserRole.ADMIN, UserRole.AGENT):
            await websocket.close(code=4403, reason="Staff access required")
            raise UnauthorizedError("Live AI voice calls are restricted to staff members.")
        if not await is_ai_enabled(uow.session, settings=websocket.app.state.settings):
            await websocket.close(code=4503, reason="AI mode is disabled (Manual Mode)")
            raise AIDisabledError("AI mode is turned off.")

        return AuthenticatedPrincipal(
            user_id=user.id,
            username=user.username,
            role=role,
            is_active=user.is_active,
            is_system_bot=user.is_system_bot,
        )


def _is_meaningful_transcript(text: str) -> bool:
    """Reject empty or pure-punctuation Whisper noise outputs."""
    cleaned = text.strip()
    if len(cleaned) < 2:
        return False
    return not _PUNCT_ONLY_RE.match(cleaned)


class VoiceCallSession:
    """Manages one bidirectional WebSocket voice call with instant barge-in cancellation."""

    def __init__(self, websocket: WebSocket, actor: AuthenticatedPrincipal) -> None:
        self._ws = websocket
        self._actor = actor
        self._call_id = uuid4().hex[:12]
        self._send_lock = asyncio.Lock()
        self._turn_id = 0
        self._active_task: asyncio.Task[None] | None = None
        self._mode = (websocket.query_params.get("mode") or "auto").strip() or "auto"
        self._timezone = (websocket.query_params.get("tz") or "Asia/Kolkata").strip()
        self._session_thread_id = (websocket.query_params.get("thread_id") or "").strip()
        self._thread_map: dict[str, str] = {}
        self._last_agent_id = ""
        self._closed = False

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        async with self._send_lock:
            if self._closed:
                return
            try:
                await self._ws.send_json(payload)
            except (WebSocketDisconnect, RuntimeError):
                self._closed = True

    async def _cancel_active_turn(self, *, notify: bool) -> None:
        task = self._active_task
        if task is None or task.done():
            self._active_task = None
            return
        interrupted_turn = self._turn_id
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        self._active_task = None
        if notify:
            await self._send_json({"type": "interrupted", "turn_id": interrupted_turn})

    async def _spawn_turn(self, coro_fn: Any) -> None:
        await self._cancel_active_turn(notify=True)
        self._turn_id += 1
        turn_id = self._turn_id
        self._active_task = asyncio.create_task(coro_fn(turn_id))

    async def _build_scoped_services(self, uow: SQLAlchemyUnitOfWork) -> tuple[Any, Any]:
        state = self._ws.app.state
        return await build_call_services(
            uow,
            cipher=state.cipher,
            cache=state.cache,
            realtime=state.realtime_hub,
            http=state.external_http,
            event_bus=state.event_bus,
            user_id=self._actor.user_id,
        )

    async def _emit_greeting(self, turn_id: int) -> None:
        try:
            async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
                meeting_svc, speech = await self._build_scoped_services(uow)
                agents = await meeting_svc.list_meeting_agents()
                cfg = await AIConfigRepository(uow.session).get_singleton()
                voices = language_voices(cfg)

            host = next((a for a in agents if a["id"] == "general_assistant"), None) or (
                agents[0] if agents else None
            )
            host_id = host["id"] if host else "general_assistant"
            host_name = host["name"] if host else "General Assistant"
            host_role = host["role"] if host else "Host & Smart Router"
            host_accent = host.get("accent", "#3B3F9E") if host else "#3B3F9E"
            requested_voice = host.get("voice", "") if host else ""
            prefer_hindi = str(voices.get("hi", "")).startswith("hi-") and str(
                voices.get("en", "")
            ).startswith("en-IN")
            greeting = _GREETING_HI if prefer_hindi else _GREETING_EN
            voice_code = detect_voice(greeting, requested_voice=requested_voice, voices=voices)

            if self._closed:
                return
            mp3 = await speech.synthesize(greeting, voice=voice_code)
            if self._closed:
                return
            await self._send_json(
                {
                    "type": "status",
                    "turn_id": turn_id,
                    "status": "speaking",
                    "agent_id": host_id,
                    "agent_name": host_name,
                    "role": host_role,
                    "text": f"{host_name} speaking…",
                }
            )
            await self._send_json(
                {
                    "type": "transcript",
                    "turn_id": turn_id,
                    "role": "assistant",
                    "agent_id": host_id,
                    "agent_name": host_name,
                    "role_label": host_role,
                    "accent": host_accent,
                    "text": greeting,
                }
            )
            await self._send_json(
                {
                    "type": "audio",
                    "turn_id": turn_id,
                    "seq": 1,
                    "agent_id": host_id,
                    "agent_name": host_name,
                    "text": greeting,
                    "mime": "audio/mpeg",
                    "b64": base64.b64encode(mp3).decode("ascii"),
                }
            )
            await self._send_json({"type": "audio_end", "turn_id": turn_id})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("voice_call_greeting_skipped", call_id=self._call_id, error=str(exc))
            await self._send_json(
                {
                    "type": "status",
                    "turn_id": turn_id,
                    "status": "listening",
                    "text": "Live · Speak anytime",
                }
            )

    async def _run_audio_turn(
        self,
        turn_id: int,
        audio_bytes: bytes,
        *,
        filename: str = "utterance.wav",
        language: str = "",
        mode_override: str = "",
    ) -> None:
        if len(audio_bytes) < 120 or len(audio_bytes) > _MAX_AUDIO_FRAME_BYTES:
            await self._send_json(
                {"type": "status", "turn_id": turn_id, "status": "listening", "text": "Listening…"}
            )
            return

        try:
            await self._send_json(
                {
                    "type": "status",
                    "turn_id": turn_id,
                    "status": "transcribing",
                    "text": "Understanding speech…",
                }
            )
            async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
                _, speech = await self._build_scoped_services(uow)
                stt_res = await speech.transcribe_with_language(
                    audio_bytes, filename=filename, language=language
                )
            logger.info(
                "voice_call_stt_completed",
                call_id=self._call_id,
                turn_id=turn_id,
                chars=len(str(stt_res.get("text") or "")),
                language=stt_res.get("language", ""),
            )
        except asyncio.CancelledError:
            raise
        except VoiceProcessingError as exc:
            await self._send_json(
                {"type": "stt_unavailable", "turn_id": turn_id, "message": str(exc)}
            )
            return
        except Exception as exc:
            logger.warning("voice_call_stt_failed", call_id=self._call_id, error=str(exc))
            await self._send_json({"type": "error", "turn_id": turn_id, "message": str(exc)})
            return

        user_text = str(stt_res.get("text") or "").strip()
        if not _is_meaningful_transcript(user_text):
            await self._send_json(
                {"type": "status", "turn_id": turn_id, "status": "listening", "text": "Listening…"}
            )
            return

        await self._process_user_text(turn_id, user_text, mode_override=mode_override)

    async def _dispatch_agent_turn(
        self,
        turn_id: int,
        agent_meta: dict[str, str],
        clean_text: str,
        *,
        multi_target: bool,
        announce_name: bool,
        save_user_message: bool = True,
        seq: int,
    ) -> int:
        aid = agent_meta["id"]
        await self._send_json(
            {
                "type": "status",
                "turn_id": turn_id,
                "status": "thinking",
                "agent_id": aid,
                "agent_name": agent_meta["name"],
                "role": agent_meta["role"],
                "text": f"{agent_meta['name']} thinking…",
            }
        )
        prompt = (
            f"{clean_text}\n(Give only {agent_meta['name']}'s concise spoken summary.)"
            if multi_target
            else clean_text
        )
        async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
            meeting_svc, _ = await self._build_scoped_services(uow)
            result = await meeting_svc.dispatch_meeting_turn(
                actor=self._actor,
                message=prompt,
                mode=aid,
                thread_map=self._thread_map,
                session_thread_id=self._session_thread_id,
                last_agent_id=aid,
                timezone_name=self._timezone,
                voice_call=True,
                save_user_message=save_user_message,
            )

        dispatch = result["dispatches"][0]
        self._session_thread_id = dispatch["thread_id"]
        self._thread_map[aid] = dispatch["thread_id"]
        self._last_agent_id = aid
        reply_text = (
            dispatch.get("reply") or "I could not find any information for that."
        ).strip()
        await self._send_json(
            {
                "type": "transcript",
                "turn_id": turn_id,
                "role": "assistant",
                "agent_id": aid,
                "agent_name": agent_meta["name"],
                "role_label": agent_meta["role"],
                "accent": agent_meta.get("accent", "#3B3F9E"),
                "text": reply_text,
                "thread_id": dispatch["thread_id"],
            }
        )
        prefix = f"{agent_meta['name']} here. " if announce_name else ""
        spoken = clean_text_for_speech(f"{prefix}{reply_text}")
        return await self._speak_reply_chunks(turn_id, agent_meta, spoken, seq)

    async def _speak_reply_chunks(
        self, turn_id: int, agent_meta: dict[str, str], spoken: str, seq: int
    ) -> int:
        chunks = split_speech_chunks(spoken)
        if not chunks or self._closed:
            return seq
        aid = agent_meta["id"]
        await self._send_json(
            {
                "type": "status",
                "turn_id": turn_id,
                "status": "speaking",
                "agent_id": aid,
                "agent_name": agent_meta["name"],
                "role": agent_meta["role"],
                "text": f"{agent_meta['name']} speaking…",
            }
        )
        async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
            _, speech = await self._build_scoped_services(uow)
        agent_voice = agent_meta.get("voice", "")
        for chunk in chunks:
            if self._closed:
                return seq
            mp3 = await speech.synthesize(chunk, voice=agent_voice)
            if self._closed:
                return seq
            seq += 1
            await self._send_json(
                {
                    "type": "audio",
                    "turn_id": turn_id,
                    "seq": seq,
                    "agent_id": aid,
                    "agent_name": agent_meta["name"],
                    "text": chunk,
                    "mime": "audio/mpeg",
                    "b64": base64.b64encode(mp3).decode("ascii"),
                }
            )
        return seq

    async def _process_user_text(
        self, turn_id: int, user_text: str, *, mode_override: str = ""
    ) -> None:
        clean_text = user_text.strip()
        if not clean_text:
            return
        active_mode = (mode_override or self._mode or "auto").strip() or "auto"
        await self._send_json(
            {
                "type": "transcript",
                "turn_id": turn_id,
                "role": "user",
                "agent_id": "user",
                "agent_name": "You (Voice)",
                "role_label": "",
                "text": clean_text,
            }
        )
        try:
            async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
                meeting_svc, _ = await self._build_scoped_services(uow)
                targets, reason = await meeting_svc.route_query(
                    message=clean_text,
                    mode=active_mode,
                    last_agent_id=self._last_agent_id,
                )
            if len(targets) == 1:
                self._last_agent_id = targets[0]["id"]
            await self._send_json(
                {
                    "type": "route_info",
                    "turn_id": turn_id,
                    "reason": reason,
                    "agents": ", ".join(t["name"] for t in targets),
                }
            )
            seq = 0
            multi = len(targets) > 1
            for idx, agent_meta in enumerate(targets):
                seq = await self._dispatch_agent_turn(
                    turn_id,
                    agent_meta,
                    clean_text,
                    multi_target=multi,
                    announce_name=multi and idx > 0,
                    save_user_message=idx == 0,
                    seq=seq,
                )
            await self._send_json({"type": "audio_end", "turn_id": turn_id})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("voice_call_turn_failed", call_id=self._call_id)
            await self._send_json({"type": "error", "turn_id": turn_id, "message": str(exc)})

    async def _handle_control_message(self, payload: dict[str, Any]) -> None:
        msg_type = str(payload.get("type") or "").strip().lower()
        if msg_type == "ping":
            await self._send_json({"type": "pong"})
            return
        if msg_type == "interrupt":
            await self._cancel_active_turn(notify=True)
            return
        if msg_type == "set_mode":
            next_mode = str(payload.get("mode") or "auto").strip() or "auto"
            self._mode = next_mode
            await self._send_json({"type": "mode_updated", "mode": next_mode})
            return
        if msg_type == "text":
            text = str(payload.get("message") or "").strip()
            mode_override = str(payload.get("mode") or "").strip()
            if text:
                await self._spawn_turn(
                    lambda tid: self._process_user_text(tid, text, mode_override=mode_override)
                )
            return
        if msg_type == "audio":
            raw_b64 = str(payload.get("b64") or "")
            filename = str(payload.get("filename") or "utterance.wav")
            language = str(payload.get("language") or "")
            mode_override = str(payload.get("mode") or "")
            try:
                audio_bytes = base64.b64decode(raw_b64)
            except Exception:
                await self._send_json(
                    {"type": "error", "turn_id": self._turn_id, "message": "Invalid audio payload."}
                )
                return
            await self._spawn_turn(
                lambda tid: self._run_audio_turn(
                    tid,
                    audio_bytes,
                    filename=filename,
                    language=language,
                    mode_override=mode_override,
                )
            )

    async def run(self) -> None:
        """Accept call socket, emit initial greeting, and process live turns until hangup."""
        await self._ws.accept()
        async with SQLAlchemyUnitOfWork(self._ws.app.state.session_factory) as uow:
            meeting_svc, _ = await self._build_scoped_services(uow)
            agents = await meeting_svc.list_meeting_agents()

        await self._send_json(
            {
                "type": "ready",
                "call_id": self._call_id,
                "mode": self._mode,
                "agents": agents,
            }
        )
        should_greet = (self._ws.query_params.get("greet") or "1").strip() != "0"
        if should_greet:
            await self._spawn_turn(self._emit_greeting)

        try:
            while True:
                frame = await self._ws.receive()
                if frame.get("type") == "websocket.disconnect":
                    break
                if frame.get("bytes") is not None:
                    audio_bytes = frame["bytes"]
                    await self._spawn_turn(lambda tid, b=audio_bytes: self._run_audio_turn(tid, b))
                    continue
                if frame.get("text") is not None:
                    try:
                        payload = json.loads(frame["text"])
                    except ValueError:
                        continue
                    if isinstance(payload, dict):
                        await self._handle_control_message(payload)
        except WebSocketDisconnect:
            logger.debug("voice_call_disconnected", call_id=self._call_id)
        finally:
            self._closed = True
            await self._cancel_active_turn(notify=False)
