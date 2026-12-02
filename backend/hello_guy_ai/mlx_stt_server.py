"""Host-side MLX Whisper OpenAI-compatible STT server for Docker containers.

Run on Apple Silicon Mac host so Linux Docker containers can call:
    http://host.docker.internal:8090/v1/audio/transcriptions

Usage:
    uv run uvicorn hello_guy_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from hello_guy_ai.exceptions import VoiceProcessingError  # noqa: E402
from hello_guy_ai.services.voice import transcribe_audio  # noqa: E402

logger = logging.getLogger(__name__)
app = FastAPI(title="Hello Guy MLX Whisper STT Server")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe for host MLX STT server."""
    return {"status": "ok", "engine": "mlx-whisper"}


@app.post("/v1/audio/transcriptions")
async def create_transcription(
    file: UploadFile = File(...),
    model: str = Form("whisper-1"),
    language: str = Form(""),
    authorization: str = Header(""),
) -> dict[str, str]:
    """OpenAI-compatible /v1/audio/transcriptions endpoint backed by MLX Whisper."""
    expected_key = (os.environ.get("STT_API_KEY") or "").strip()
    if expected_key:
        token = authorization.removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(token, expected_key):
            raise HTTPException(status_code=401, detail="Invalid or missing STT API key.")
    audio_bytes = await file.read()
    try:
        result = await asyncio.to_thread(
            transcribe_audio,
            audio_bytes,
            filename=file.filename or "audio.webm",
            language=language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VoiceProcessingError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"text": result["text"], "language": result["language"]}
