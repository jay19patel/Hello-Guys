#!/usr/bin/env bash
# Start the Apple Silicon MLX Whisper STT server on the Mac host (port 8090).
# Docker containers connect to it via http://host.docker.internal:8090/v1
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
export HG_WHISPER_MODEL="${HG_WHISPER_MODEL:-mlx-community/whisper-small-mlx}"
exec "$ROOT/.venv/bin/uvicorn" app.modules.hello_guy_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090
