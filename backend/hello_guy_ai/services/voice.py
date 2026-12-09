"""Voice processing service: MLX Whisper STT (HI/GU/EN) and Edge TTS."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

from hello_guy_ai.exceptions import VoiceProcessingError

logger = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_TTS_CHARS = 3000
DEFAULT_WHISPER_MODEL = os.environ.get("HG_WHISPER_MODEL", "mlx-community/whisper-large-v3-turbo")

# Voices the UI may pick (agent voices, language defaults, Creative Studio voiceovers).
VOICE_CHOICES = [
    ("en-US-AndrewMultilingualNeural", "English · Andrew (warm, natural male)"),
    ("en-US-AvaMultilingualNeural", "English · Ava (expressive, natural female)"),
    ("en-US-BrianMultilingualNeural", "English · Brian (approachable, sincere male)"),
    ("en-US-EmmaMultilingualNeural", "English · Emma (clear, conversational female)"),
    ("en-IN-NeerjaExpressiveNeural", "English (India) · Neerja Expressive (friendly female)"),
    ("en-IN-NeerjaNeural", "English (India) · Neerja, female"),
    ("en-IN-PrabhatNeural", "English (India) · Prabhat, male"),
    ("en-GB-SoniaNeural", "English (UK) · Sonia, female"),
    ("en-GB-RyanNeural", "English (UK) · Ryan, male"),
    ("en-US-JennyNeural", "English (US) · Jenny, female"),
    ("en-US-GuyNeural", "English (US) · Guy, male"),
    ("hi-IN-SwaraNeural", "Hindi · Swara, female"),
    ("hi-IN-MadhurNeural", "Hindi · Madhur, male"),
    ("gu-IN-DhwaniNeural", "Gujarati · Dhwani, female"),
    ("gu-IN-NiranjanNeural", "Gujarati · Niranjan, male"),
]
_ALLOWED_VOICES = {v for v, _ in VOICE_CHOICES}


def language_voices() -> dict[str, str]:
    """Default voice per language from AI → Settings (env fallback). Sync only: async callers load it once."""
    from hello_guy_ai.models import AIConfig

    cfg = AIConfig.get_solo()
    return {lang: cfg.voice_for(lang) for lang in ("en", "hi", "gu")}

_GUJARATI_RE = re.compile(r"[\u0A80-\u0AFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_SYNTAX_RE = re.compile(r"(^|\s)[#>*_~]+|[*_~]+")


def convert_to_wav16k(input_path: Path, output_path: Path) -> None:
    """Convert any browser audio recording to 16 kHz mono WAV using ffmpeg."""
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
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise VoiceProcessingError("ffmpeg is not installed on the server.") from exc
    except subprocess.TimeoutExpired as exc:
        raise VoiceProcessingError("Audio conversion timed out.") from exc
    except subprocess.CalledProcessError as exc:
        logger.warning("ffmpeg conversion failed: %s", exc.stderr.strip())
        raise VoiceProcessingError("Could not decode the recorded audio.") from exc


def transcribe_audio(audio_bytes: bytes, filename: str = "recording.webm", language: str = "") -> dict[str, str]:
    """Transcribe Hindi, Gujarati, or English audio locally with MLX Whisper."""
    if not audio_bytes:
        raise ValueError("Audio recording is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds the 25 MB limit.")

    suffix = Path(filename).suffix.lower() or ".webm"
    if len(suffix) > 10 or not suffix.startswith("."):
        suffix = ".webm"

    lang_hint = language.strip().lower() or None
    if lang_hint and lang_hint not in {"hi", "gu", "en"}:
        lang_hint = None

    try:
        import mlx_whisper
    except ImportError as exc:
        raise VoiceProcessingError("mlx-whisper is not installed on this machine.") from exc

    with tempfile.TemporaryDirectory(prefix="hg_stt_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        src_path = tmp_path / f"input{suffix}"
        wav_path = tmp_path / "audio_16k.wav"
        src_path.write_bytes(audio_bytes)
        convert_to_wav16k(src_path, wav_path)

        try:
            result = mlx_whisper.transcribe(
                str(wav_path),
                path_or_hf_repo=DEFAULT_WHISPER_MODEL,
                language=lang_hint,
                initial_prompt="Hindi, Gujarati, English CRM conversation.",
            )
        except Exception as exc:
            logger.error("mlx_whisper transcription failed", exc_info=True)
            raise VoiceProcessingError("Speech transcription failed.") from exc

    text = str(result.get("text") or "").strip()
    detected_language = str(result.get("language") or lang_hint or "").strip()
    return {"text": text, "language": detected_language}


def clean_text_for_speech(text: str) -> str:
    """Strip markdown formatting so TTS reads the response naturally."""
    cleaned = _CODE_BLOCK_RE.sub(" ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_SYNTAX_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > MAX_TTS_CHARS:
        cleaned = cleaned[:MAX_TTS_CHARS].rsplit(" ", 1)[0] + "."
    return cleaned


def detect_voice(text: str, requested_voice: str = "", voices: dict[str, str] | None = None) -> str:
    """Select an appropriate TTS voice for Gujarati, Hindi, or English text."""
    candidate = requested_voice.strip()
    if candidate in _ALLOWED_VOICES:
        return candidate

    voices = voices or language_voices()
    gu_count = len(_GUJARATI_RE.findall(text))
    hi_count = len(_DEVANAGARI_RE.findall(text))
    if gu_count > hi_count and gu_count >= 2:
        return voices["gu"]
    if hi_count >= 2:
        return voices["hi"]
    return voices["en"]


async def _synthesize_edge_tts(text: str, voice: str) -> bytes:
    """Stream MP3 audio bytes from edge-tts."""
    import edge_tts

    communicate = edge_tts.Communicate(text=text, voice=voice)
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            data = chunk.get("data")
            if isinstance(data, (bytes, bytearray)):
                chunks.append(bytes(data))
    audio = b"".join(chunks)
    if not audio:
        raise VoiceProcessingError("TTS engine returned empty audio.")
    return audio


def synthesize_speech(text: str, voice: str = "") -> bytes:
    """Convert assistant reply text into MP3 audio bytes."""
    cleaned = clean_text_for_speech(text)
    if not cleaned:
        raise ValueError("Nothing speakable in the provided text.")

    chosen_voice = detect_voice(cleaned, requested_voice=voice)
    try:
        return asyncio.run(_synthesize_edge_tts(cleaned, chosen_voice))
    except VoiceProcessingError:
        raise
    except Exception as exc:
        logger.error("TTS synthesis failed for voice=%s", chosen_voice, exc_info=True)
        raise VoiceProcessingError("Text-to-speech synthesis failed.") from exc
