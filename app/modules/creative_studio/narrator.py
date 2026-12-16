"""Voiceovers for Creative Studio videos with word timings (Chatterbox + Edge TTS + Whisper)."""

from __future__ import annotations

import base64
import json
import math
import os
import re
import subprocess
import tempfile
import unicodedata
import urllib.request
import wave
from array import array
from difflib import Match, SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

import structlog

from app.core.config import get_settings
from app.modules.creative_studio.kinetic.transcribe import TimedWord, _share, align
from app.modules.creative_studio.media import resolve_media_path
from app.modules.creative_studio.models.studio_models import StudioVoice
from app.modules.hello_guy_ai.models.ai_models import AIConfig
from app.modules.hello_guy_ai.services.voice_service import detect_voice, synthesize_speech_sync

log = structlog.get_logger(__name__)

RATE = 24000
SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|\n+")
PAUSE_SENTENCE, PAUSE_SCENE = 0.28, 0.6
BATCH = 4
TAKES = 2
TIMEOUT_S = 900
QUIET_DB = -45.0
LEAD_S, TAIL_S = 0.06, 0.1
CHATTERBOX_LANGS = {"en", "hi"}
STUDIO_DEFAULT_VOICES = {
    "en": "en-US-AndrewMultilingualNeural",
    "hi": "hi-IN-SwaraNeural",
    "gu": "gu-IN-DhwaniNeural",
}

Heard = list[tuple[str, float, float]]


class VoiceError(RuntimeError):
    """Raised when Creative Studio narration synthesis fails."""


def chatterbox_url(ai_config: AIConfig | None = None) -> str:
    """Return configured Chatterbox server URL without trailing slash."""
    db_url = ""
    if ai_config is not None and ai_config.tts_provider == "chatterbox":
        db_url = ai_config.tts_base_url
    return (
        db_url
        or os.environ.get("STUDIO_CHATTERBOX_URL")
        or get_settings().studio_chatterbox_url
    ).strip().rstrip("/")


def chatterbox_online(timeout: float = 2.0, *, ai_config: AIConfig | None = None) -> bool:
    """Return True if the configured Chatterbox voice-cloning server responds ok."""
    url = chatterbox_url(ai_config)
    if not url.startswith(("http://", "https://")):
        return False
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            return bool(json.loads(r.read()).get("ok"))
    except (OSError, ValueError):
        return False


def language_of(text: str) -> str:
    """Return 'gu', 'hi', or 'en' based on Unicode script in `text`."""
    if re.search(r"[\u0A80-\u0AFF]", text):
        return "gu"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    return "en"


def sentences(voiceovers: list[str]) -> list[tuple[str, float]]:
    """Split scene voiceovers into `(sentence, pause_seconds)` pairs."""
    lines: list[tuple[str, float]] = []
    for text in voiceovers:
        parts = [s.strip() for s in SENTENCE_END.split(text or "") if re.search(r"\w", s)]
        lines += [(s, PAUSE_SENTENCE) for s in parts]
        if lines:
            lines[-1] = (lines[-1][0], PAUSE_SCENE)
    return lines


@lru_cache(maxsize=1)
def _whisper() -> Any:
    from faster_whisper import WhisperModel

    model_name = os.environ.get("STUDIO_WHISPER_MODEL") or get_settings().studio_whisper_model
    return WhisperModel(model_name, compute_type="int8")


def _samples(audio: Path) -> Any:
    import numpy as np

    raw = subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-i", str(audio), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],  # noqa: S607
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def heard_words(audio: Path, language: str | None = None) -> Heard:
    """Extract word-level timestamps from `audio` using faster-whisper."""
    segments, _ = _whisper().transcribe(
        _samples(audio), language=language, word_timestamps=True, vad_filter=True
    )
    return [(w.word.strip(), w.start, w.end) for s in segments for w in (s.words or [])]


DEVANAGARI = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहंँ",
        "kkggnccjjnttddnttddnpfbbmyrlvssshnn",
        strict=True,
    )
)
DIGRAPHS = (
    ("ch", "C"),
    ("sh", "s"),
    ("th", "t"),
    ("dh", "d"),
    ("kh", "k"),
    ("gh", "g"),
    ("bh", "b"),
    ("ph", "f"),
)
LATIN = str.maketrans({"c": "k", "q": "k", "x": "ks", "z": "j", "w": "v", "C": "c"})


def _letters(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    for two, one in DIGRAPHS:
        s = s.replace(two, one)
    s = s.translate(LATIN)
    return "".join(
        DEVANAGARI.get(c, c)
        for c in s
        if c in DEVANAGARI or c in "bcdfghjklmnprstvy0123456789"
    )


def sentence_end(text: str, heard: Heard) -> tuple[int, float, float]:
    """Locate where `text` ends in `heard` words to trim trailing Chatterbox babble."""
    want = _letters(text)
    owner = [i for i, (w, _, _) in enumerate(heard) for _ in _letters(w)]
    if not want or not owner:
        return -1, 0.0, 0.0
    got = "".join(_letters(w) for w, _, _ in heard)
    kept: list[Match] = []
    a0 = b0 = 0
    for b in SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks():
        if b.size < 2:
            continue
        if kept and (b.b - b0) - (b.a - a0) > 4:
            break
        kept.append(b)
        a0, b0 = b.a + b.size, b.b + b.size
    if not kept:
        return -1, 0.0, len(got) / len(want)
    unsaid = min(len(want) - a0, len(want) // 3)
    k = owner[min(len(got), b0 + unsaid) - 1]
    after = sum(len(_letters(w)) for w, _, _ in heard[k + 1 :])
    return k, sum(b.size for b in kept) / len(want), after / len(want)


def _loud(s: array[int], i: int, win: int) -> bool:
    chunk = s[i : i + win]
    rms = math.sqrt(sum(x * x for x in chunk) / max(1, len(chunk)))
    return 20 * math.log10(max(rms, 1) / 32768) > QUIET_DB


def trimmed(frames: bytes, heard: Heard, k: int) -> tuple[bytes, float]:
    """Trim leading silence and trailing overflow past heard word `k`."""
    s, win = array("h", frames), RATE // 50
    start = next((i for i in range(0, len(s), win) if _loud(s, i, win)), 0)
    start = max(0, start - int(LEAD_S * RATE))
    if 0 <= k < len(heard):
        end = int(heard[k][2] * RATE)
        limit = int(heard[k + 1][1] * RATE) if k + 1 < len(heard) else len(s)
        limit = min(limit, end + int(0.4 * RATE))
        while end < limit and _loud(s, end, win):
            end += win
        end = min(end + int(TAIL_S * RATE), limit if k + 1 < len(heard) else len(s))
    else:
        loud = [i for i in range(0, len(s), win) if _loud(s, i, win)]
        end = min(len(s), loud[-1] + win + int(TAIL_S * RATE)) if loud else len(s)
    out = s[start : max(start, end)]
    fade = min(len(out), int(0.03 * RATE))
    for j in range(fade):
        out[len(out) - fade + j] = int(out[len(out) - fade + j] * (fade - j) / fade)
    return out.tobytes(), start / RATE


def _judge(text: str, frames: bytes, language: str, work: Path) -> tuple[float, bytes, Heard]:
    clip = work / "take.wav"
    _write_wav(clip, frames)
    try:
        heard = heard_words(clip, language)
    except Exception:
        log.warning("faster_whisper_unavailable_fallback", exc_info=True)
        heard = []
    k, said, extra = sentence_end(text, heard)
    cut, lead = trimmed(frames, heard, k)
    seconds = len(cut) / 2 / RATE
    words = [(w, max(0.0, a - lead), min(seconds, b - lead)) for w, a, b in heard[: k + 1]]
    wrong = max(0.0, extra - 0.2) + max(0.0, 0.6 - said) if heard else 0.0
    return wrong, cut, words


def _write_wav(path: Path, frames: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)


def _read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as r:
        if r.getframerate() != RATE or r.getnchannels() != 1 or r.getsampwidth() != 2:
            raise VoiceError("The voice came back in an unexpected audio format.")
        return r.readframes(r.getnframes())


def _chatterbox_headers(ai_config: AIConfig | None = None) -> dict[str, str]:
    """Return Bearer header when Chatterbox endpoint is protected with an API key."""
    headers = {"Content-Type": "application/json"}
    raw_key = (os.environ.get("CHATTERBOX_API_KEY") or os.environ.get("TTS_API_KEY") or "").strip()
    if (
        not raw_key
        and ai_config is not None
        and ai_config.tts_api_key_encrypted
        and ai_config.tts_provider == "chatterbox"
    ):
        try:
            from app.core.security import CipherService

            raw_key = CipherService(get_settings().field_encryption_key).decrypt(
                ai_config.tts_api_key_encrypted
            )
        except Exception:
            raw_key = ""
    if raw_key:
        headers["Authorization"] = f"Bearer {raw_key}"
    return headers


def _chatterbox(
    texts: list[str],
    language: str,
    ref: bytes,
    take: int,
    work: Path,
    *,
    base_url: str = "",
    ai_config: AIConfig | None = None,
) -> list[bytes]:
    url, clips = (base_url or chatterbox_url(ai_config)).rstrip("/"), []
    headers = _chatterbox_headers(ai_config)
    for i in range(0, len(texts), BATCH):
        body = {
            "lines": texts[i : i + BATCH],
            "lang": language,
            "take": take,
            "ref": base64.b64encode(ref).decode(),
        }
        req = urllib.request.Request(  # noqa: S310
            f"{url}/speak",
            data=json.dumps(body).encode(),
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310
                wavs = json.loads(r.read())["wavs"]
        except (OSError, ValueError, KeyError) as exc:
            raise VoiceError(
                f"The Chatterbox server at {url} did not answer ({exc}). "
                "Start it: local_ai/bridge.sh"
            ) from exc
        for b64 in wavs:
            path = work / "cb.wav"
            path.write_bytes(base64.b64decode(b64))
            clips.append(_read_wav(path))
    if len(clips) != len(texts):
        raise VoiceError("The Chatterbox server sent a different number of sentences back.")
    return clips


def _edge(texts: list[str], voice: str, work: Path) -> list[bytes]:
    clips: list[bytes] = []
    for text in texts:
        mp3_path = work / "edge.mp3"
        wav_path = work / "edge.wav"
        mp3_path.write_bytes(synthesize_speech_sync(text, voice=voice))
        subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(mp3_path),
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-sample_fmt",
                "s16",
                str(wav_path),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        clips.append(_read_wav(wav_path))
    return clips


def resolve_voice(
    voice: str,
    text: str,
    *,
    voices_by_id: dict[int, StudioVoice] | None = None,
    default_voice: StudioVoice | None = None,
    ai_config: AIConfig | None = None,
) -> tuple[str, StudioVoice | str | None]:
    """Resolve narration engine ('chatterbox' or 'edge') and voice object/ID."""
    lang = language_of(text)
    own: StudioVoice | None = None
    if voice.startswith("clone:") and voices_by_id is not None:
        raw_id = voice.removeprefix("clone:")
        if raw_id.isdigit():
            own = voices_by_id.get(int(raw_id))
    elif not voice:
        own = default_voice

    wants_chatterbox = own is not None or voice == "chatterbox"
    if wants_chatterbox and lang in CHATTERBOX_LANGS and chatterbox_online(ai_config=ai_config):
        return "chatterbox", own
    if wants_chatterbox:
        log.warning("chatterbox_unavailable_fallback_to_edge", lang=lang)
        voice = ""
    if not voice:
        explicit = {
            "en": (ai_config.tts_voice_en if ai_config else "")
            or os.environ.get("HG_TTS_ENGLISH_VOICE", ""),
            "hi": (ai_config.tts_voice_hi if ai_config else "")
            or os.environ.get("HG_TTS_HINDI_VOICE", ""),
            "gu": (ai_config.tts_voice_gu if ai_config else "")
            or os.environ.get("HG_TTS_GUJARATI_VOICE", ""),
        }.get(lang, "")
        return "edge", explicit or STUDIO_DEFAULT_VOICES[lang]
    return "edge", detect_voice(text, requested_voice=voice)


def narrate(
    voiceovers: list[str],
    voice: str,
    out: Path,
    *,
    voices_by_id: dict[int, StudioVoice] | None = None,
    default_voice: StudioVoice | None = None,
    ai_config: AIConfig | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Speak each scene's voiceover into `out` WAV and return sentence/word timings."""
    lines = sentences(voiceovers)
    if not lines:
        raise VoiceError("The script has nothing to say.")
    texts = [t for t, _ in lines]
    lang = language_of(" ".join(texts))
    engine, who = resolve_voice(
        voice,
        " ".join(texts),
        voices_by_id=voices_by_id,
        default_voice=default_voice,
        ai_config=ai_config,
    )
    with tempfile.TemporaryDirectory(prefix="voice-") as d:
        work = Path(d)
        if engine == "chatterbox":
            cb_url = chatterbox_url(ai_config)
            cloned = who if isinstance(who, StudioVoice) else None
            ref = (
                resolve_media_path(cloned.sample_wav_path).read_bytes()
                if cloned and cloned.sample_wav_path
                else b""
            )
            best = [
                _judge(t, c, lang, work)
                for t, c in zip(
                    texts,
                    _chatterbox(
                        texts, lang, ref, 0, work, base_url=cb_url, ai_config=ai_config
                    ),
                    strict=True,
                )
            ]
            for take in range(1, TAKES):
                redo = [i for i, b in enumerate(best) if b[0] > 0]
                if not redo:
                    break
                for i, clip in zip(
                    redo,
                    _chatterbox(
                        [texts[i] for i in redo],
                        lang,
                        ref,
                        take,
                        work,
                        base_url=cb_url,
                        ai_config=ai_config,
                    ),
                    strict=True,
                ):
                    best[i] = min(best[i], _judge(texts[i], clip, lang, work), key=lambda b: b[0])
            label = f"Chatterbox · {cloned.name if cloned else 'default voice'}"
        else:
            edge_voice = str(who or STUDIO_DEFAULT_VOICES[lang])
            best = [
                _judge(t, c, lang, work)
                for t, c in zip(texts, _edge(texts, edge_voice, work), strict=True)
            ]
            label = f"Microsoft Edge · {edge_voice}"

        units: list[dict[str, Any]] = []
        t = 0.0
        with wave.open(str(out), "wb") as dest:
            dest.setnchannels(1)
            dest.setsampwidth(2)
            dest.setframerate(RATE)
            for (text, pause), (_, frames, heard) in zip(lines, best, strict=True):
                seconds = len(frames) / 2 / RATE
                dest.writeframes(frames + b"\x00\x00" * int(pause * RATE))
                units.append(
                    {
                        "text": text,
                        "start": round(t, 3),
                        "end": round(t + seconds, 3),
                        "words": [[w, round(t + a, 3), round(t + b, 3)] for w, a, b in heard],
                    }
                )
                t += seconds + pause
    return units, label


def timed_words(units: list[dict[str, Any]]) -> list[TimedWord]:
    """Map word timestamps onto script words (falling back to even time sharing if unheard)."""
    out: list[TimedWord] = []
    for u in units:
        tokens = [w for raw in u["text"].split() if (w := plain_word(raw))]
        heard = [TimedWord(word=w, start=a, end=max(a, b)) for w, a, b in u.get("words") or []]
        if heard:
            out += align(tokens, heard)
        elif tokens:
            for tok, span in zip(
                tokens, _share(tokens, u["start"], u["end"]), strict=True
            ):
                if span is not None:
                    a, b = span
                    out.append(TimedWord(word=tok, start=round(a, 3), end=round(b, 3)))
    for i in range(1, len(out)):
        if out[i].start < out[i - 1].start:
            out[i] = out[i].model_copy(
                update={"start": out[i - 1].start, "end": max(out[i].end, out[i - 1].start)}
            )
    return out


def plain_word(w: str) -> str:
    """Strip storyboard emphasis markers from a word."""
    return w.replace("!!", "!").translate(str.maketrans("", "", "*[]~{}|"))
