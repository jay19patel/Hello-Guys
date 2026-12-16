"""Standalone host-side MLX Whisper OpenAI-compatible STT server (Apple Silicon).

Completely decoupled from `app/` so the core backend has zero MLX dependencies.
Usage:
    uvicorn local_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090
"""

from __future__ import annotations

import asyncio
import hmac
import io
import logging
import os
import subprocess
import tempfile
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile

logger = logging.getLogger("local_ai.mlx_stt_server")

DEFAULT_WHISPER_MODEL = "mlx-community/whisper-small-mlx"
MAX_AUDIO_BYTES = 25 * 1024 * 1024
_MULTILINGUAL_PROMPT = (
    "नमस्ते, Hello, Creative Studio, CRM, Hello-Guys — Hindi, Gujarati and English conversation."
)


class LocalSTTError(RuntimeError):
    """Raised when host-side MLX Whisper transcription fails."""


def _active_whisper_model(requested_model: str = "") -> str:
    clean = (requested_model or "").strip()
    if clean and clean != "whisper-1" and ("/" in clean or clean.startswith("mlx")):
        return clean
    return (os.environ.get("HG_WHISPER_MODEL") or DEFAULT_WHISPER_MODEL).strip()


def _is_wav16k_mono(audio_bytes: bytes) -> bool:
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
            return (
                wav_file.getframerate() == 16000
                and wav_file.getnchannels() == 1
                and wav_file.getsampwidth() == 2
                and wav_file.getnframes() > 0
            )
    except Exception:
        return False


def _prepare_wav16k(tmp_dir: Path, audio_bytes: bytes, filename: str) -> Path:
    if not audio_bytes:
        raise ValueError("Audio recording is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds the 25 MB limit.")

    wav_path = tmp_dir / "audio_16k.wav"
    if _is_wav16k_mono(audio_bytes):
        wav_path.write_bytes(audio_bytes)
        return wav_path

    suffix = Path(filename).suffix.lower() or ".wav"
    if len(suffix) > 10 or not suffix.startswith("."):
        suffix = ".wav"
    src_path = tmp_dir / f"input{suffix}"
    src_path.write_bytes(audio_bytes)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        str(wav_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)  # noqa: S603
    except FileNotFoundError as exc:
        raise LocalSTTError("ffmpeg is not installed on the host machine.") from exc
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        raise LocalSTTError("Could not decode the recorded audio.") from exc
    return wav_path


def transcribe_mlx(
    audio_bytes: bytes,
    *,
    filename: str = "recording.webm",
    language: str = "",
    model_name: str = "",
) -> dict[str, str]:
    """Transcribe audio locally using Apple Silicon MLX Whisper."""
    try:
        import mlx_whisper
    except ImportError as exc:
        raise LocalSTTError("mlx-whisper is not installed on this machine.") from exc

    lang_hint = language.strip().lower() or None
    if lang_hint and lang_hint not in {"hi", "gu", "en"}:
        lang_hint = None

    with tempfile.TemporaryDirectory(prefix="hg_mlx_stt_") as tmp_dir:
        wav_path = _prepare_wav16k(Path(tmp_dir), audio_bytes, filename)
        repo = _active_whisper_model(model_name)
        try:
            result = mlx_whisper.transcribe(
                str(wav_path),
                path_or_hf_repo=repo,
                language=lang_hint,
                initial_prompt=_MULTILINGUAL_PROMPT,
            )
        except Exception as exc:
            logger.exception("mlx_whisper_failed model=%s", repo)
            raise LocalSTTError(f"MLX Whisper failed: {exc}") from exc

    return {
        "text": str(result.get("text") or "").strip(),
        "language": str(result.get("language") or lang_hint or "").strip(),
    }


async def _warm_whisper() -> None:
    """Pre-load MLX Whisper weights in background so first live turn has zero cold start."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x00\x00" * 3200)
    try:
        await asyncio.to_thread(transcribe_mlx, buf.getvalue(), filename="warm.wav")
        logger.info("mlx_whisper_warmed")
    except Exception as exc:
        logger.warning("mlx_whisper_warmup_skipped error=%s", exc)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_warm_whisper())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Hello-Guys Standalone MLX Whisper STT Server", lifespan=_lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    """Return host MLX Whisper health and active model repo."""
    return {"status": "ok", "engine": "mlx-whisper", "model": _active_whisper_model()}


@app.get("/v1/models")
def list_models() -> dict[str, object]:
    """Return OpenAI-compatible model listing for STT configuration."""
    return {
        "object": "list",
        "data": [
            {"id": "whisper-1", "object": "model", "owned_by": "mlx-whisper"},
            {"id": _active_whisper_model(), "object": "model", "owned_by": "mlx-whisper"},
        ],
    }


@app.post("/v1/audio/transcriptions")
async def create_transcription(
    file: Annotated[UploadFile, File(...)],
    model: Annotated[str, Form()] = "whisper-1",
    language: Annotated[str, Form()] = "",
    prompt: Annotated[str, Form()] = "",
    response_format: Annotated[str, Form()] = "json",
    authorization: Annotated[str, Header()] = "",
) -> dict[str, str]:
    """OpenAI-compatible /v1/audio/transcriptions endpoint backed by MLX Whisper."""
    _ = (prompt, response_format)
    expected_key = (os.environ.get("STT_API_KEY") or "").strip()
    if expected_key:
        token = authorization.removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(token, expected_key):
            raise HTTPException(status_code=401, detail="Invalid or missing STT API key.")
    audio_bytes = await file.read()
    try:
        return await asyncio.to_thread(
            transcribe_mlx,
            audio_bytes,
            filename=file.filename or "audio.webm",
            language=language,
            model_name=model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LocalSTTError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("mlx_stt_unexpected_error")
        raise HTTPException(status_code=502, detail=f"STT internal error: {exc}") from exc
