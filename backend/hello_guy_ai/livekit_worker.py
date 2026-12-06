"""LiveKit real-time AI Meeting worker (Silero VAD -> MLX/Groq STT -> Smart Router -> EdgeTTS).

Runs inside Docker (`livekit-agent` service) and joins LiveKit rooms named `meeting-*`.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from asgiref.sync import sync_to_async  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from livekit.agents import (  # noqa: E402
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    cli,
    llm,
    tokenize,
    tts,
)
from livekit.agents.types import APIConnectOptions, DEFAULT_API_CONNECT_OPTIONS  # noqa: E402
from livekit.plugins import openai, silero  # noqa: E402

from hello_guy_ai.core.engine import AgentRunner  # noqa: E402
from hello_guy_ai.models import AIConfig, Message, Run, Thread  # noqa: E402
from hello_guy_ai.services import meeting, voice  # noqa: E402

logger = logging.getLogger(__name__)
User = get_user_model()

try:  # AI → Settings → Calling wins over the environment; the LiveKit CLI reads these variables at start.
    for _key, _env in (("url", "LIVEKIT_URL"), ("api_key", "LIVEKIT_API_KEY"), ("api_secret", "LIVEKIT_API_SECRET")):
        if _value := AIConfig.get_solo().effective_livekit()[_key]:
            os.environ[_env] = _value
except Exception:  # database not migrated yet: keep the environment as it is
    logger.warning("Could not read LiveKit settings from the database; using the environment", exc_info=True)


class EdgeTTSPlugin(tts.TTS):
    """LiveKit TTS adapter backed by Edge TTS (auto-detects Gujarati / Hindi / English)."""

    def __init__(self, default_voice: str = "en-GB-SoniaNeural") -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=24000,
            num_channels=1,
        )
        self.current_voice = default_voice
        self.voices: dict[str, str] | None = None  # language defaults, loaded once per call (no DB in async code)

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
        cleaned = voice.clean_text_for_speech(self.input_text)
        if not cleaned:
            return
        chosen_voice = voice.detect_voice(cleaned, requested_voice=self._tts.current_voice, voices=self._tts.voices)
        audio_bytes = await voice._synthesize_edge_tts(cleaned, chosen_voice)
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=24000,
            num_channels=1,
            mime_type="audio/mpeg",
        )
        output_emitter.push(audio_bytes)
        output_emitter.flush()


class MeetingRouterLLM(llm.LLM):
    """Smart multi-agent router LLM that dispatches spoken queries to Hello Guy specialists."""

    def __init__(self, user: Any, tts_plugin: EdgeTTSPlugin, room: Any) -> None:
        super().__init__()
        self.user = user
        self.tts_plugin = tts_plugin
        self.room = room
        self.threads: dict[str, Thread] = {}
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
        return _MeetingRouterStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )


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
            return

        await _publish_room_event(
            self._router_llm.room,
            {"type": "user_transcript", "text": user_text},
        )

        targets, reason = await sync_to_async(meeting.route_query)(
            self._router_llm.user,
            user_text,
            last_agent_id=self._router_llm.last_agent_id,
        )
        if len(targets) == 1:
            self._router_llm.last_agent_id = targets[0]["id"]
        target_names = ", ".join(t["name"] for t in targets)
        await _publish_room_event(
            self._router_llm.room,
            {"type": "route_info", "reason": reason, "agents": target_names},
        )

        for idx, agent_meta in enumerate(targets):
            aid = agent_meta["id"]
            self._router_llm.tts_plugin.current_voice = agent_meta.get("voice", "en-GB-SoniaNeural")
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

            prompt = user_text
            if len(targets) > 1:
                prompt = f"{user_text}\n(Give only {agent_meta['name']}'s concise report.)"

            reply_text = await sync_to_async(_run_specialist_sync)(
                self._router_llm.user,
                self._router_llm.threads,
                aid,
                agent_meta["name"],
                prompt,
            )

            spoken_prefix = f"{agent_meta['name']} here. " if len(targets) > 1 and idx > 0 else ""
            full_spoken = f"{spoken_prefix}{reply_text}".strip()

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


def _extract_last_user_text(chat_ctx: llm.ChatContext) -> str:
    """Return the latest user message text from LiveKit ChatContext."""
    for item in reversed(chat_ctx.items):
        if getattr(item, "role", None) == "user":
            content = getattr(item, "text_content", None) or getattr(item, "content", "")
            if isinstance(content, list):
                content = " ".join(str(c) for c in content)
            return str(content).strip()
    return ""


def _run_specialist_sync(
    user: Any,
    threads: dict[str, Thread],
    agent_id: str,
    agent_name: str,
    prompt: str,
) -> str:
    """Execute one specialist agent turn synchronously inside worker thread."""
    from hello_guy_ai.exceptions import NotAllowed
    from hello_guy_ai.services import chat

    try:
        chat.check_can_run(user, agent_id)
        chat.check_daily_quota(user)
    except NotAllowed as exc:
        return str(exc)

    thread = threads.get(agent_id)
    if thread is None:
        thread = Thread.objects.create(created_by=user, assistant_id=agent_id, name=f"Live Call · {agent_name}")
        threads[agent_id] = thread

    chat.fail_stale_runs(thread)
    active = chat.active_run(thread)
    if active is not None:
        if active.status == Run.Status.PAUSED:
            return "An action is waiting for your approval in the AI console."
        return "I am still finishing the previous request."

    run = Run.objects.create(thread=thread, status=Run.Status.QUEUED)
    Message.objects.create(thread=thread, role="user", content=prompt, run=run)
    AgentRunner(run).execute()
    run.refresh_from_db()
    if run.status == Run.Status.FAILED:
        return run.public_error or "I ran into an error while checking that."
    if run.status == Run.Status.PAUSED:
        return "This action requires your approval."
    last_msg = thread.messages.filter(role="assistant").order_by("-id").first()
    return (last_msg.content if last_msg else "") or "I could not find any information for that."


async def _publish_room_event(room: Any, payload: dict[str, Any]) -> None:
    """Send live transcript / routing metadata over LiveKit data channel."""
    try:
        data = json.dumps(payload).encode("utf-8")
        await room.local_participant.publish_data(data, reliable=True)
    except Exception:
        logger.debug("Failed to publish LiveKit room event", exc_info=True)


def _resolve_meeting_user(room_name: str) -> Any:
    """Resolve the verified active staff user encoded in `meeting-<pk>-<suffix>`."""
    parts = (room_name or "").split("-", 2)
    if len(parts) != 3 or parts[0] != "meeting" or not parts[1].isascii() or not parts[1].isdigit():
        return None
    return User.objects.filter(pk=int(parts[1]), is_staff=True, is_active=True).first()


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    """Join LiveKit room and run real-time VAD + STT + Smart Router + TTS."""
    await ctx.connect()
    user = await sync_to_async(_resolve_meeting_user)(ctx.room.name)
    if user is None:
        logger.error("No active user found for LiveKit meeting room %s", ctx.room.name)
        return

    stt_cfg = await sync_to_async(lambda: AIConfig.get_solo().effective_stt())()
    stt_base_url, stt_api_key, stt_model = stt_cfg["base_url"], stt_cfg["api_key"], stt_cfg["model"]

    tts_plugin = EdgeTTSPlugin()
    tts_plugin.voices = await sync_to_async(voice.language_voices)()
    streaming_tts = tts.StreamAdapter(
        tts=tts_plugin,
        sentence_tokenizer=tokenize.basic.SentenceTokenizer(),
    )
    router_llm = MeetingRouterLLM(user=user, tts_plugin=tts_plugin, room=ctx.room)

    session = AgentSession(
        vad=silero.VAD.load(),
        stt=openai.STT(
            detect_language=True,
            model=stt_model,
            base_url=stt_base_url,
            api_key=stt_api_key,
            prompt="Hindi, Gujarati, English CRM conversation.",
        ),
        llm=router_llm,
        tts=streaming_tts,
    )

    agent = Agent(
        instructions="You are a team of specialist AI assistants in a live voice meeting.",
    )
    await session.start(agent=agent, room=ctx.room)
    await session.generate_reply(
        instructions="Greet the user briefly in 1 short sentence and say the AI team is ready."
    )


if __name__ == "__main__":
    cli.run_app(server)
