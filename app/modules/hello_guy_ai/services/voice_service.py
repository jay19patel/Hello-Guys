"""Voice services (STT + Edge TTS) implementing SpeechPort for Voice Calls and Studio."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

import edge_tts
import httpx
import structlog

from app.core.config import AppSettings, get_settings
from app.modules.hello_guy_ai.exceptions import VoiceProcessingError
from app.shared.speech import SpeechPort

if TYPE_CHECKING:
    from app.modules.hello_guy_ai.models.ai_models import AIConfig

logger = structlog.get_logger(__name__)

MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_TTS_CHARS = 1500

VOICE_CHOICES: tuple[tuple[str, str], ...] = (
    ("en-US-AndrewMultilingualNeural", "Andrew · Warm narrator (EN/HI)"),
    ("en-US-AriaNeural", "Aria · Bright US English"),
    ("en-GB-SoniaNeural", "Sonia · Clear UK English"),
    ("en-GB-RyanNeural", "Ryan · Deep UK English"),
    ("en-IN-NeerjaNeural", "Neerja · Indian English (Female)"),
    ("en-IN-PrabhatNeural", "Prabhat · Indian English (Male)"),
    ("hi-IN-SwaraNeural", "Swara · Hindi (Female)"),
    ("hi-IN-MadhurNeural", "Madhur · Hindi (Male)"),
    ("gu-IN-DhwaniNeural", "Dhwani · Gujarati (Female)"),
    ("gu-IN-NiranjanNeural", "Niranjan · Gujarati (Male)"),
)
ALLOWED_VOICES: frozenset[str] = frozenset(code for code, _ in VOICE_CHOICES)

_GUJARATI_RE = re.compile(r"[\u0A80-\u0AFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_WORDS_RE = re.compile(
    r"\b(hai|hain|kya|mein|nahi|nhi|karo|kardo|karna|aap|aapka|hum|humara|"
    r"batao|bataiye|raha|rahi|rahe|hua|hui|chahiye|theek|thik|accha|achha|"
    r"kaise|kaisa|kaun|kab|kitna|kyun|kyu|samjhe|bhejo|dekho|abhi)\b",
    re.I,
)
_MALE_VOICES: frozenset[str] = frozenset(
    {
        "en-GB-RyanNeural",
        "en-IN-PrabhatNeural",
        "hi-IN-MadhurNeural",
        "gu-IN-NiranjanNeural",
        "en-US-AndrewMultilingualNeural",
    }
)
_MULTILINGUAL_PROMPT = (
    "नमस्ते, Hello, Creative Studio, CRM, Hello-Guys — Hindi, Gujarati and English conversation."
)
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_SYNTAX_RE = re.compile(r"[#*_~>|]+")


def language_voices(
    cfg: AIConfig | None = None, settings: AppSettings | None = None
) -> dict[str, str]:
    """Return effective default Edge TTS voices for English, Hindi, and Gujarati."""
    resolved = settings or get_settings()
    return {
        "en": (cfg.tts_voice_en if cfg else "")
        or os.environ.get("HG_TTS_ENGLISH_VOICE")
        or resolved.hg_tts_english_voice,
        "hi": (cfg.tts_voice_hi if cfg else "")
        or os.environ.get("HG_TTS_HINDI_VOICE")
        or resolved.hg_tts_hindi_voice,
        "gu": (cfg.tts_voice_gu if cfg else "")
        or os.environ.get("HG_TTS_GUJARATI_VOICE")
        or resolved.hg_tts_gujarati_voice,
    }


def clean_text_for_speech(text: str) -> str:
    """Strip markdown formatting so TTS reads responses naturally."""
    cleaned = _CODE_BLOCK_RE.sub(" ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_SYNTAX_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > MAX_TTS_CHARS:
        cleaned = cleaned[:MAX_TTS_CHARS].rsplit(" ", 1)[0] + "."
    return cleaned


def detect_voice(
    text: str, requested_voice: str = "", voices: dict[str, str] | None = None
) -> str:
    """Select native Gujarati, Hindi, or English Edge TTS voice matching text language."""
    candidate = requested_voice.strip()
    resolved = voices or language_voices()
    gu_count = len(_GUJARATI_RE.findall(text))
    hi_count = len(_DEVANAGARI_RE.findall(text))
    hinglish_count = len(_HINGLISH_WORDS_RE.findall(text))
    prefer_male = candidate in _MALE_VOICES

    if gu_count > hi_count and gu_count >= 2:
        if candidate.startswith("gu-IN-") and candidate in ALLOWED_VOICES:
            return candidate
        if prefer_male and resolved["gu"] == "gu-IN-DhwaniNeural":
            return "gu-IN-NiranjanNeural"
        return resolved["gu"]

    if hi_count >= 2 or hinglish_count >= 2:
        if candidate.startswith("hi-IN-") and candidate in ALLOWED_VOICES:
            return candidate
        if prefer_male and resolved["hi"] == "hi-IN-SwaraNeural":
            return "hi-IN-MadhurNeural"
        return resolved["hi"]

    if candidate in ALLOWED_VOICES:
        return candidate
    return resolved["en"]


def convert_to_wav16k(input_path: Path, output_path: Path) -> None:
    """Convert uploaded browser audio into 16 kHz mono WAV via ffmpeg."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        str(output_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)  # noqa: S603
    except FileNotFoundError as exc:
        raise VoiceProcessingError("ffmpeg is not installed on the server.") from exc
    except subprocess.TimeoutExpired as exc:
        raise VoiceProcessingError("Audio conversion timed out.") from exc
    except subprocess.CalledProcessError as exc:
        logger.warning("ffmpeg_conversion_failed", stderr=exc.stderr.strip())
        raise VoiceProcessingError("Could not decode the recorded audio.") from exc


def _is_wav16k_mono(audio_bytes: bytes) -> bool:
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as w:
            return (
                w.getframerate() == 16000
                and w.getnchannels() == 1
                and w.getsampwidth() == 2
                and w.getnframes() > 0
            )
    except Exception:
        return False


def _validate_and_prepare_wav16k(
    tmp_path: Path, audio_bytes: bytes, filename: str, language: str
) -> tuple[Path, str | None]:
    """Validate audio buffer size, normalize language hint, and ensure 16kHz mono WAV."""
    if not audio_bytes:
        raise ValueError("Audio recording is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds the 25 MB limit.")

    suffix = Path(filename).suffix.lower() or ".wav"
    if len(suffix) > 10 or not suffix.startswith("."):
        suffix = ".wav"

    lang_hint = language.strip().lower() or None
    if lang_hint and lang_hint not in {"hi", "gu", "en"}:
        lang_hint = None

    wav_path = tmp_path / "audio_16k.wav"
    if _is_wav16k_mono(audio_bytes):
        wav_path.write_bytes(audio_bytes)
    else:
        src_path = tmp_path / f"input{suffix}"
        src_path.write_bytes(audio_bytes)
        convert_to_wav16k(src_path, wav_path)
    return wav_path, lang_hint


_FASTER_WHISPER_LOCK = threading.Lock()
_FASTER_WHISPER_MODEL: Any = None


def _get_faster_whisper_model(model_name: str) -> Any:
    """Load and cache in-process Faster-Whisper CPU int8 model cleanly once."""
    global _FASTER_WHISPER_MODEL
    with _FASTER_WHISPER_LOCK:
        if _FASTER_WHISPER_MODEL is None:
            from faster_whisper import WhisperModel

            _FASTER_WHISPER_MODEL = WhisperModel(model_name, device="cpu", compute_type="int8")
        return _FASTER_WHISPER_MODEL


def transcribe_audio_faster_whisper(
    audio_bytes: bytes, filename: str = "recording.wav", language: str = ""
) -> dict[str, str]:
    """Transcribe Hindi, Gujarati, or English audio in-process using faster-whisper."""
    with tempfile.TemporaryDirectory(prefix="hg_fw_") as tmp_dir:
        wav_path, lang_hint = _validate_and_prepare_wav16k(
            Path(tmp_dir), audio_bytes, filename, language
        )
        model_name = (
            os.environ.get("HG_FASTER_WHISPER_MODEL")
            or get_settings().studio_whisper_model
            or "small"
        ).strip()
        try:
            model = _get_faster_whisper_model(model_name)
            segments, info = model.transcribe(
                str(wav_path),
                language=lang_hint,
                vad_filter=True,
                initial_prompt=_MULTILINGUAL_PROMPT,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
            detected_lang = str(getattr(info, "language", "") or lang_hint or "").strip()
            return {"text": text, "language": detected_lang}
        except Exception as exc:
            logger.warning("faster_whisper_stt_failed", model=model_name, error=str(exc))
            raise VoiceProcessingError(f"Built-in Whisper STT failed: {exc}") from exc


async def transcribe_audio_remote(
    audio_bytes: bytes,
    *,
    filename: str = "recording.webm",
    language: str = "",
    base_url: str,
    api_key: str,
    model: str,
) -> dict[str, str]:
    """Transcribe audio via an OpenAI-compatible /v1/audio/transcriptions endpoint."""
    endpoint = f"{base_url.rstrip('/')}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data: dict[str, str] = {"model": model or "whisper-1"}
    if language.strip():
        data["language"] = language.strip()
    files = {"file": (filename or "recording.webm", audio_bytes, "application/octet-stream")}
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(endpoint, headers=headers, data=data, files=files)
    except httpx.HTTPError as exc:
        raise VoiceProcessingError(f"STT endpoint unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise VoiceProcessingError(f"STT endpoint returned HTTP {resp.status_code}.")
    payload = resp.json()
    return {
        "text": str(payload.get("text") or "").strip(),
        "language": str(payload.get("language") or language or "").strip(),
    }


async def synthesize_edge_tts(text: str, voice: str, *, retries: int = 3) -> bytes:
    """Stream MP3 audio bytes asynchronously from edge-tts with transient retry."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            communicate = edge_tts.Communicate(text=text, voice=voice)
            chunks: list[bytes] = []
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    data = chunk.get("data")
                    if isinstance(data, (bytes, bytearray)):
                        chunks.append(bytes(data))
            audio = b"".join(chunks)
            if audio:
                return audio
            last_exc = VoiceProcessingError("TTS engine returned empty audio.")
        except VoiceProcessingError as exc:
            last_exc = exc
        except Exception as exc:
            last_exc = exc
        if attempt + 1 < retries:
            await asyncio.sleep(0.6 * (attempt + 1))
    if isinstance(last_exc, VoiceProcessingError):
        raise last_exc
    raise last_exc or VoiceProcessingError("TTS engine returned empty audio.")


def _wav_to_mp3_bytes(wav_bytes: bytes) -> bytes:
    """Transcode 24kHz Chatterbox WAV output into MP3 bytes using ffmpeg."""
    with tempfile.TemporaryDirectory(prefix="hg_tts_") as tmp_dir:
        in_path = Path(tmp_dir) / "speech.wav"
        out_path = Path(tmp_dir) / "speech.mp3"
        in_path.write_bytes(wav_bytes)
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(in_path),
            "-ac",
            "1",
            "-b:a",
            "128k",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)  # noqa: S603
        return out_path.read_bytes()


async def synthesize_openai_tts(
    text: str,
    *,
    base_url: str,
    api_key: str,
    model: str,
    voice: str,
) -> bytes:
    """Call an OpenAI-compatible `/v1/audio/speech` endpoint and return MP3 bytes."""
    clean_base = base_url.strip().rstrip("/")
    if not clean_base.startswith(("http://", "https://")):
        raise VoiceProcessingError("TTS base URL must start with http:// or https://.")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "model": model or "tts-1",
        "input": text,
        "voice": voice or "alloy",
        "response_format": "mp3",
    }
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(f"{clean_base}/audio/speech", headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise VoiceProcessingError(f"TTS endpoint unreachable: {exc}") from exc
    if resp.status_code >= 400 or not resp.content:
        raise VoiceProcessingError(f"TTS endpoint returned HTTP {resp.status_code}.")
    return resp.content


def _read_clone_ref_b64(clone_reference_path: str | None) -> str:
    """Read optional reference WAV file safely outside the event loop."""
    if not clone_reference_path:
        return ""
    ref_file = Path(clone_reference_path)
    if not ref_file.is_file():
        return ""
    return base64.b64encode(ref_file.read_bytes()).decode("ascii")


async def synthesize_chatterbox_tts(
    text: str,
    *,
    base_url: str,
    voice: str,
    api_key: str = "",
    clone_reference_path: str | None = None,
) -> bytes:
    """Call a remote/tunneled Chatterbox `/speak` server and return MP3 bytes."""
    clean_base = base_url.strip().rstrip("/")
    if not clean_base.startswith(("http://", "https://")):
        raise VoiceProcessingError("Chatterbox URL must start with http:// or https://.")
    ref_b64 = await asyncio.to_thread(_read_clone_ref_b64, clone_reference_path)
    lang = "hi" if voice.startswith("hi-") else "en"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{clean_base}/speak",
                headers=headers,
                json={"lines": [text], "lang": lang, "take": 0, "ref": ref_b64},
            )
    except httpx.HTTPError as exc:
        raise VoiceProcessingError(f"Chatterbox server unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise VoiceProcessingError(f"Chatterbox server returned HTTP {resp.status_code}.")
    wavs = resp.json().get("wavs") or []
    if not wavs:
        raise VoiceProcessingError("Chatterbox returned empty audio.")
    wav_bytes = base64.b64decode(str(wavs[0]))
    return await asyncio.to_thread(_wav_to_mp3_bytes, wav_bytes)


async def synthesize_speech_async(
    text: str,
    voice: str = "",
    *,
    voices: dict[str, str] | None = None,
    tts_provider: str = "edge",
    tts_base_url: str = "",
    tts_model: str = "",
    tts_api_key: str = "",
    clone_reference_path: str | None = None,
) -> bytes:
    """Convert reply text into MP3 audio bytes using configured TTS provider with Edge fallback."""
    cleaned = clean_text_for_speech(text)
    if not cleaned:
        raise ValueError("Nothing speakable in the provided text.")
    chosen_voice = detect_voice(cleaned, requested_voice=voice, voices=voices)
    provider = (tts_provider or "edge").strip().lower()

    if provider == "openai" and tts_base_url:
        try:
            return await synthesize_openai_tts(
                cleaned,
                base_url=tts_base_url,
                api_key=tts_api_key,
                model=tts_model or "tts-1",
                voice=tts_model if tts_model and voice == "" else (voice or "alloy"),
            )
        except Exception as exc:
            logger.warning("openai_tts_fallback_to_edge", error=str(exc))

    if provider == "chatterbox" and tts_base_url:
        try:
            return await synthesize_chatterbox_tts(
                cleaned,
                base_url=tts_base_url,
                voice=chosen_voice,
                api_key=tts_api_key,
                clone_reference_path=clone_reference_path,
            )
        except Exception as exc:
            logger.warning("chatterbox_tts_fallback_to_edge", error=str(exc))

    fallback_voice = (
        "hi-IN-SwaraNeural" if chosen_voice.startswith("hi-") else "en-IN-NeerjaNeural"
    )
    candidates = (
        [chosen_voice] if chosen_voice == fallback_voice else [chosen_voice, fallback_voice]
    )
    last_exc: Exception | None = None
    for candidate in candidates:
        try:
            return await synthesize_edge_tts(cleaned, candidate)
        except Exception as exc:
            last_exc = exc
            logger.warning("tts_attempt_failed", voice=candidate, error=str(exc))
    if isinstance(last_exc, VoiceProcessingError):
        raise last_exc
    raise VoiceProcessingError("Text-to-speech synthesis failed.") from last_exc


def synthesize_speech_sync(
    text: str,
    voice: str = "",
    *,
    voices: dict[str, str] | None = None,
    tts_provider: str = "edge",
    tts_base_url: str = "",
    tts_model: str = "",
    tts_api_key: str = "",
) -> bytes:
    """Synchronous wrapper for Creative Studio narrator threads."""
    return asyncio.run(
        synthesize_speech_async(
            text,
            voice=voice,
            voices=voices,
            tts_provider=tts_provider,
            tts_base_url=tts_base_url,
            tts_model=tts_model,
            tts_api_key=tts_api_key,
        )
    )


class EdgeWhisperSpeechAdapter(SpeechPort):
    """Configurable SpeechPort decoupling STT/TTS endpoints from local runtimes."""

    def __init__(
        self,
        *,
        stt_base_url: str = "",
        stt_api_key: str = "",
        stt_model: str = "whisper-large-v3-turbo",
        voices: dict[str, str] | None = None,
        tts_provider: str = "edge",
        tts_base_url: str = "",
        tts_model: str = "",
        tts_api_key: str = "",
    ) -> None:
        self._stt_base_url = stt_base_url
        self._stt_api_key = stt_api_key
        self._stt_model = stt_model
        self._voices = voices
        self._tts_provider = tts_provider
        self._tts_base_url = tts_base_url
        self._tts_model = tts_model
        self._tts_api_key = tts_api_key

    async def transcribe(self, audio_bytes: bytes, *, filename: str = "audio.wav") -> str:
        """Convert speech audio bytes to transcript text."""
        res = await self.transcribe_with_language(audio_bytes, filename=filename)
        return res["text"]

    async def transcribe_with_language(
        self, audio_bytes: bytes, *, filename: str = "audio.webm", language: str = ""
    ) -> dict[str, str]:
        """Transcribe via configured remote/tunnel STT URL or optional faster-whisper fallback."""
        if not audio_bytes:
            raise ValueError("Audio recording is empty.")
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise ValueError("Audio file exceeds the 25 MB limit.")
        if self._stt_base_url:
            try:
                return await transcribe_audio_remote(
                    audio_bytes,
                    filename=filename,
                    language=language,
                    base_url=self._stt_base_url,
                    api_key=self._stt_api_key,
                    model=self._stt_model,
                )
            except VoiceProcessingError as remote_exc:
                logger.warning(
                    "remote_stt_unavailable_trying_faster_whisper",
                    base_url=self._stt_base_url,
                    error=str(remote_exc),
                )
        return await asyncio.to_thread(
            transcribe_audio_faster_whisper, audio_bytes, filename, language
        )

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        clone_reference_path: str | None = None,
    ) -> bytes:
        """Synthesize spoken audio bytes using the configured TTS provider."""
        return await synthesize_speech_async(
            text,
            voice=voice,
            voices=self._voices,
            tts_provider=self._tts_provider,
            tts_base_url=self._tts_base_url,
            tts_model=self._tts_model,
            tts_api_key=self._tts_api_key,
            clone_reference_path=clone_reference_path,
        )
