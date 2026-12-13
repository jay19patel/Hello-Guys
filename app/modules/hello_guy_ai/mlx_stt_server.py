"""Host-side MLX Whisper OpenAI-compatible STT server for Docker containers.

Run on Apple Silicon Mac host so Linux Docker containers can call:
    http://host.docker.internal:8090/v1/audio/transcriptions

Usage:
    uv run uvicorn app.modules.hello_guy_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090
"""

from __future__ import annotations

import asyncio
import hmac
import io
import os
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import structlog
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile

from app.modules.hello_guy_ai.exceptions import VoiceProcessingError
from app.modules.hello_guy_ai.services.voice_service import (
    DEFAULT_WHISPER_MODEL,
    transcribe_audio_local,
)

logger = structlog.get_logger(__name__)


def _active_whisper_model() -> str:
    return (os.environ.get("HG_WHISPER_MODEL") or DEFAULT_WHISPER_MODEL).strip()


async def _warm_whisper() -> None:
    """Pre-load MLX Whisper weights in background so first live turn has zero cold start."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 3200)
    try:
        await asyncio.to_thread(transcribe_audio_local, buf.getvalue(), filename="warm.wav")
        logger.info("mlx_whisper_warmed")
    except Exception as exc:
        logger.warning("mlx_whisper_warmup_skipped", error=str(exc))


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_warm_whisper())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Hello Guy MLX Whisper STT Server", lifespan=_lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe for host MLX STT server."""
    return {"status": "ok", "engine": "mlx-whisper", "model": _active_whisper_model()}


@app.get("/v1/models")
def list_models() -> dict[str, object]:
    """OpenAI-compatible model listing for local STT auto-discovery."""
    return {
        "object": "list",
        "data": [{"id": "whisper-1", "object": "model", "owned_by": "mlx-whisper"}],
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
    _ = (model, prompt, response_format)
    expected_key = (os.environ.get("STT_API_KEY") or "").strip()
    if expected_key:
        token = authorization.removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(token, expected_key):
            raise HTTPException(status_code=401, detail="Invalid or missing STT API key.")
    audio_bytes = await file.read()
    try:
        result = await asyncio.to_thread(
            transcribe_audio_local,
            audio_bytes,
            filename=file.filename or "audio.webm",
            language=language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VoiceProcessingError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("mlx_stt_unexpected_error")
        raise HTTPException(status_code=502, detail=f"STT internal error: {exc}") from exc

    return {"text": result["text"], "language": result["language"]}
