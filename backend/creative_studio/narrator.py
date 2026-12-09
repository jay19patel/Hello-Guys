"""Voiceovers for Creative Studio videos, with the time of every word so kinetic text lands on the voice.

Two engines:
- Chatterbox (open source, runs on your Mac's GPU through tools/chatterbox_server.py): natural, and it can speak in a
  cloned voice ("My voices", a 10-30 s recording). It reports no word times and sometimes runs on after a sentence
  (a murmur, made-up words), so every sentence is listened to with faster-whisper: cut where its last word ends, said
  again when it went wrong, and the heard word times kept.
- Microsoft Edge neural voices: the fallback when Chatterbox is not running, and for languages it does not speak.

Adapted from YTStudio's ytstudio/adapters/narrator.py.
"""

import base64
import json
import logging
import math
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

from django.conf import settings

log = logging.getLogger(__name__)

RATE = 24000  # Chatterbox speaks 24 kHz mono 16-bit; Edge clips are converted to the same
SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|\n+")
PAUSE_SENTENCE, PAUSE_SCENE = 0.28, 0.6  # a human reader breathes between thoughts
BATCH = 4  # sentences per request to the Chatterbox server, so no single request runs for minutes
TAKES = 2  # a sentence said wrong (extra words after it, or most of it missing) is said once more
TIMEOUT_S = 900
QUIET_DB = -45.0  # below this a 20 ms window is silence or a murmur
LEAD_S, TAIL_S = 0.06, 0.1  # kept before the first sound and after the last word of each sentence
# Chatterbox Multilingual's languages that Creative Studio writes in; Gujarati is not one of them (Edge speaks it).
CHATTERBOX_LANGS = {"en", "hi"}
# Best built-in Edge neural voices for video storytelling when no custom cloned voice or AI setting overrides them.
STUDIO_DEFAULT_VOICES = {
    "en": "en-US-AndrewMultilingualNeural",
    "hi": "hi-IN-SwaraNeural",
    "gu": "gu-IN-DhwaniNeural",
}

Heard = list[tuple[str, float, float]]  # (word, start, end) as the recogniser heard them


class VoiceError(RuntimeError):
    pass


def chatterbox_url() -> str:
    return getattr(settings, "STUDIO_CHATTERBOX_URL", "").rstrip("/")


def chatterbox_online(timeout: float = 2) -> bool:
    url = chatterbox_url()
    if not url.startswith(("http://", "https://")):
        return False
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - scheme checked above
            return bool(json.loads(r.read()).get("ok"))
    except (OSError, ValueError):
        return False


def language_of(text: str) -> str:
    """en, hi or gu from the script the words are written in (Hinglish in Roman letters counts as English)."""
    if re.search(r"[઀-૿]", text):
        return "gu"
    if re.search(r"[ऀ-ॿ]", text):
        return "hi"
    return "en"


def sentences(voiceovers: list[str]) -> list[tuple[str, float]]:
    """(sentence, pause after it) for each scene's voiceover: sentences breathe a little, scenes a little more."""
    lines: list[tuple[str, float]] = []
    for text in voiceovers:
        parts = [s.strip() for s in SENTENCE_END.split(text or "") if re.search(r"\w", s)]
        lines += [(s, PAUSE_SENTENCE) for s in parts]
        if lines:
            lines[-1] = (lines[-1][0], PAUSE_SCENE)
    return lines


# ---- listening -------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _whisper():
    from faster_whisper import WhisperModel

    return WhisperModel(getattr(settings, "STUDIO_WHISPER_MODEL", "small"), compute_type="int8")


def _samples(audio: Path):
    """16 kHz mono float samples, decoded by ffmpeg (faster-whisper's own PyAV decoder breaks across av versions)."""
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         check=True, capture_output=True, timeout=120).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def heard_words(audio: Path, language: str | None = None) -> Heard:
    """Every word heard in `audio` with its start and end (faster-whisper word timestamps)."""
    segments, _ = _whisper().transcribe(_samples(audio), language=language, word_timestamps=True, vad_filter=True)
    return [(w.word.strip(), w.start, w.end) for s in segments for w in (s.words or [])]


# Consonants as sounds, so a line and what the recogniser heard compare in either script ("ट्रेडिंग" is heard as
# "trading"; both are "trdng"). Vowels are left out, being spelled least alike.
DEVANAGARI = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहंँ", "kkggnccjjnttddnttddnpfbbmyrlvssshnn", strict=True))
DIGRAPHS = (("ch", "C"), ("sh", "s"), ("th", "t"), ("dh", "d"), ("kh", "k"), ("gh", "g"), ("bh", "b"), ("ph", "f"))
LATIN = str.maketrans({"c": "k", "q": "k", "x": "ks", "z": "j", "w": "v", "C": "c"})


def _letters(s: str) -> str:
    """The consonant sounds of `s`, Devanagari or Roman, as lower-case Roman letters (and digits)."""
    s = unicodedata.normalize("NFD", s.lower())
    for two, one in DIGRAPHS:
        s = s.replace(two, one)
    s = s.translate(LATIN)
    return "".join(DEVANAGARI.get(c, c) for c in s if c in DEVANAGARI or c in "bcdfghjklmnprstvy0123456789")


def sentence_end(text: str, heard: Heard) -> tuple[int, float, float]:
    """Where `text` ends among the heard words: (index of its last heard word, share of its letters heard, letters
    heard after it as a share of its letters). A long run of heard letters matching nothing is where the voice went
    off on its own."""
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
        if kept and (b.b - b0) - (b.a - a0) > 4:  # far more said than written before this match: babble
            break
        kept.append(b)
        a0, b0 = b.a + b.size, b.b + b.size
    if not kept:
        return -1, 0.0, len(got) / len(want)
    unsaid = min(len(want) - a0, len(want) // 3)  # letters after the last match: taken as said, misheard
    k = owner[min(len(got), b0 + unsaid) - 1]
    after = sum(len(_letters(w)) for w, _, _ in heard[k + 1:])
    return k, sum(b.size for b in kept) / len(want), after / len(want)


def _loud(s: array, i: int, win: int) -> bool:
    chunk = s[i:i + win]
    rms = math.sqrt(sum(x * x for x in chunk) / max(1, len(chunk)))
    return 20 * math.log10(max(rms, 1) / 32768) > QUIET_DB


def trimmed(frames: bytes, heard: Heard, k: int) -> tuple[bytes, float]:
    """16-bit mono `frames` from just before the first sound to just after heard word `k` (the sentence's last), with a
    short fade: silence, murmur and extra words after it are dropped. Returns the frames and the seconds cut from the
    start."""
    s, win = array("h", frames), RATE // 50
    start = next((i for i in range(0, len(s), win) if _loud(s, i, win)), 0)
    start = max(0, start - int(LEAD_S * RATE))
    if 0 <= k < len(heard):
        end, limit = int(heard[k][2] * RATE), int(heard[k + 1][1] * RATE) if k + 1 < len(heard) else len(s)
        limit = min(limit, end + int(0.4 * RATE))  # the last syllable's tail, never into the next word
        while end < limit and _loud(s, end, win):
            end += win
        end = min(end + int(TAIL_S * RATE), limit if k + 1 < len(heard) else len(s))
    else:
        loud = [i for i in range(0, len(s), win) if _loud(s, i, win)]
        end = min(len(s), loud[-1] + win + int(TAIL_S * RATE)) if loud else len(s)
    out = s[start:max(start, end)]
    fade = min(len(out), int(0.03 * RATE))
    for j in range(fade):  # no click where the cut falls
        out[len(out) - fade + j] = int(out[len(out) - fade + j] * (fade - j) / fade)
    return out.tobytes(), start / RATE


def _judge(text: str, frames: bytes, language: str, work: Path) -> tuple[float, bytes, Heard]:
    """(how wrong the take is, 0 = fine; its frames cut to the sentence; heard words with times within them)."""
    clip = work / "take.wav"
    _write_wav(clip, frames)
    heard = heard_words(clip, language)
    k, said, extra = sentence_end(text, heard)
    cut, lead = trimmed(frames, heard, k)
    seconds = len(cut) / 2 / RATE
    words = [(w, max(0.0, a - lead), min(seconds, b - lead)) for w, a, b in heard[:k + 1]]
    wrong = max(0.0, extra - 0.2) + max(0.0, 0.6 - said) if heard else 0.0
    if wrong:
        log.info("take of %r: %.0f%% heard, %.0f%% more said after it", text[:40], said * 100, extra * 100)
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


# ---- engines ---------------------------------------------------------------------------------

def _chatterbox(texts: list[str], language: str, ref: bytes, take: int, work: Path) -> list[bytes]:
    """One 24 kHz mono clip per text from the Chatterbox server; a new `take` samples a new seed."""
    url, clips = chatterbox_url(), []
    for i in range(0, len(texts), BATCH):
        body = {"lines": texts[i:i + BATCH], "lang": language, "take": take, "ref": base64.b64encode(ref).decode()}
        req = urllib.request.Request(f"{url}/speak", data=json.dumps(body).encode(),  # noqa: S310 - checked in narrate()
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310
                wavs = json.loads(r.read())["wavs"]
        except (OSError, ValueError, KeyError) as e:
            raise VoiceError(f"The Chatterbox server at {url} did not answer ({e}). Start it on the Mac: tools/chatterbox.sh") from e
        for b64 in wavs:
            path = work / "cb.wav"
            path.write_bytes(base64.b64decode(b64))
            clips.append(_read_wav(path))
    if len(clips) != len(texts):
        raise VoiceError("The Chatterbox server sent a different number of sentences back.")
    return clips


def _edge(texts: list[str], voice: str, work: Path) -> list[bytes]:
    from hello_guy_ai.services.voice import synthesize_speech

    clips = []
    for text in texts:
        (work / "edge.mp3").write_bytes(synthesize_speech(text, voice=voice))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(work / "edge.mp3"), "-ac", "1", "-ar", str(RATE),
                        "-sample_fmt", "s16", str(work / "edge.wav")], check=True, capture_output=True, timeout=60)
        clips.append(_read_wav(work / "edge.wav"))
    return clips


def resolve_voice(voice: str, text: str) -> tuple[str, object]:
    """("chatterbox", StudioVoice | None) or ("edge", voice id) for an asset's voice setting and its words. Blank means
    the default "My voice" when there is one, else an explicit AI-Settings voice, else the best built-in Studio voice
    (Andrew Multilingual for English, Swara for Hindi, Dhwani for Gujarati). A Chatterbox voice falls back to Edge when
    the server is not running or the language is one Chatterbox does not speak."""
    import os

    from creative_studio.models import StudioVoice
    from hello_guy_ai.models import AIConfig
    from hello_guy_ai.services.voice import detect_voice

    lang = language_of(text)
    own = None
    if voice.startswith("clone:"):
        own = StudioVoice.objects.filter(pk=voice.removeprefix("clone:")).first()
    elif not voice:
        own = StudioVoice.objects.filter(is_default=True).first()
    wants_chatterbox = own is not None or voice == "chatterbox"
    if wants_chatterbox and lang in CHATTERBOX_LANGS and chatterbox_online():
        return "chatterbox", own
    if wants_chatterbox:
        log.warning("Chatterbox is not running or does not speak %s: using the Edge voice", lang)
        voice = ""
    if not voice:
        cfg = AIConfig.get_solo()
        explicit = {
            "en": cfg.tts_voice_en or os.environ.get("HG_TTS_ENGLISH_VOICE", ""),
            "hi": cfg.tts_voice_hi or os.environ.get("HG_TTS_HINDI_VOICE", ""),
            "gu": cfg.tts_voice_gu or os.environ.get("HG_TTS_GUJARATI_VOICE", ""),
        }.get(lang, "")
        return "edge", explicit or STUDIO_DEFAULT_VOICES[lang]
    return "edge", detect_voice(text, voice)


def narrate(voiceovers: list[str], voice: str, out: Path) -> tuple[list[dict], str]:
    """Speak each scene's voiceover into one WAV at `out`. Returns the units, one per sentence, as
    {"text", "start", "end", "words": [[word, start, end], ...]} (seconds in the whole file), and a label of the voice
    used, e.g. "Chatterbox · Jay" or "Microsoft Edge · en-IN-NeerjaNeural"."""
    lines = sentences(voiceovers)
    if not lines:
        raise VoiceError("The script has nothing to say.")
    texts = [t for t, _ in lines]
    lang = language_of(" ".join(texts))
    engine, who = resolve_voice(voice, " ".join(texts))
    with tempfile.TemporaryDirectory(prefix="voice-") as d:
        work = Path(d)
        if engine == "chatterbox":
            ref = Path(who.sample.path).read_bytes() if who else b""
            best = [_judge(t, c, lang, work) for t, c in zip(texts, _chatterbox(texts, lang, ref, 0, work), strict=True)]
            for take in range(1, TAKES):
                redo = [i for i, b in enumerate(best) if b[0] > 0]
                if not redo:
                    break
                log.info("Chatterbox said %d of %d sentences wrong: saying them again", len(redo), len(texts))
                for i, clip in zip(redo, _chatterbox([texts[i] for i in redo], lang, ref, take, work), strict=True):
                    best[i] = min(best[i], _judge(texts[i], clip, lang, work), key=lambda b: b[0])
            label = f"Chatterbox · {who.name if who else 'default voice'}"
        else:
            best = [_judge(t, c, lang, work) for t, c in zip(texts, _edge(texts, who, work), strict=True)]
            label = f"Microsoft Edge · {who}"
        units, t = [], 0.0
        with wave.open(str(out), "wb") as dest:
            dest.setnchannels(1)
            dest.setsampwidth(2)
            dest.setframerate(RATE)
            for (text, pause), (_, frames, heard) in zip(lines, best, strict=True):
                seconds = len(frames) / 2 / RATE
                dest.writeframes(frames + b"\x00\x00" * int(pause * RATE))
                units.append({"text": text, "start": round(t, 3), "end": round(t + seconds, 3),
                              "words": [[w, round(t + a, 3), round(t + b, 3)] for w, a, b in heard]})
                t += seconds + pause
    return units, label


def timed_words(units: list[dict]):
    """The script's own words, each with when it is said: the heard words' times laid onto the script's spelling
    (the recogniser spells numbers and names its own way). A sentence nothing was heard in shares its time by length."""
    from creative_studio.kinetic.transcribe import TimedWord, _share, align

    out: list[TimedWord] = []
    for u in units:
        tokens = [w for raw in u["text"].split() if (w := plain_word(raw))]
        heard = [TimedWord(word=w, start=a, end=max(a, b)) for w, a, b in u.get("words") or []]
        if heard:
            out += align(tokens, heard)
        elif tokens:
            out += [TimedWord(word=tok, start=round(a, 3), end=round(b, 3))
                    for tok, (a, b) in zip(tokens, _share(tokens, u["start"], u["end"]), strict=True)]
    for i in range(1, len(out)):  # never earlier than the word before, across sentences too
        if out[i].start < out[i - 1].start:
            out[i] = out[i].model_copy(update={"start": out[i - 1].start, "end": max(out[i].end, out[i - 1].start)})
    return out


def plain_word(w: str) -> str:
    """A script word without characters the storyboard markup would read as emphasis markers."""
    return w.replace("!!", "!").translate(str.maketrans("", "", "*[]~{}|"))
