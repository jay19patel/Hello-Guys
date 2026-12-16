#!/usr/bin/env bash
# Optional Local Speech & Voice Stack launcher for Hello-Guys:
#   Starts host MLX Whisper STT (:8090 if Apple Silicon) and optional Chatterbox (:8765).
#
# Note: Realtime voice calling runs directly over FastAPI WebSocket (/api/v1/ai/meeting/call),
# so no separate media server or LiveKit worker is required.
# For cloud/online AI & Groq/OpenAI Whisper STT, run `./run.sh` only and set the URLs in Settings.
# Usage: ./run-ai.sh   (Ctrl+C stops cleanly)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/.venv/bin/python"

cd "$ROOT"

if [ ! -x "$PY" ]; then
  echo "▶ Creating .venv (uv sync)…"
  uv sync
fi

MLX_PID=""
CHATTERBOX_PID=""

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  echo
  echo "▶ Stopping Local Speech & Voice stack…"
  for pid in "$CHATTERBOX_PID" "$MLX_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      pkill -TERM -P "$pid" 2>/dev/null || true
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  for p in $(pgrep -P $$ 2>/dev/null || true); do pkill -TERM -P "$p" 2>/dev/null || true; done
  pkill -TERM -P $$ 2>/dev/null || true
  wait 2>/dev/null || true
  exit "$rc"
}
trap cleanup EXIT INT TERM

# 1. Start host MLX Whisper STT server on :8090 (Apple Silicon only; skip gracefully elsewhere)
if curl -sf --max-time 2 http://127.0.0.1:8090/health >/dev/null 2>&1 && curl -sf --max-time 2 http://127.0.0.1:8090/v1/models >/dev/null 2>&1; then
  echo "✓ MLX Whisper STT already running on :8090"
elif [ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ]; then
  for stale_pid in $(lsof -ti tcp:8090 2>/dev/null || true); do
    kill -TERM "$stale_pid" 2>/dev/null || true
  done
  sleep 0.5
  echo "▶ Starting MLX Whisper STT server on :8090…"
  HG_WHISPER_MODEL="${HG_WHISPER_MODEL:-mlx-community/whisper-small-mlx}" "$ROOT/.venv/bin/uvicorn" app.modules.hello_guy_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090 2>&1 | sed -l 's/^/[mlx-stt] /' &
  MLX_PID=$!
  for _ in {1..40}; do
    curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1 && break
    sleep 0.5
  done
  if curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1; then
    echo "✓ MLX Whisper STT running on :8090"
  else
    echo "! MLX Whisper STT failed to start (continuing without local :8090 STT)"
  fi
else
  echo "ℹ Skipping host MLX Whisper STT (Apple Silicon only; configure remote/Groq/OpenAI STT URL in Settings if needed)"
fi

# 2. Optional Chatterbox voice server on :8765 (Creative Studio voice cloning)
CHATTERBOX_VENV="${CHATTERBOX_VENV:-$HOME/chatterbox-venv}"
if curl -sf http://127.0.0.1:8765 >/dev/null 2>&1; then
  echo "✓ Chatterbox voice server already running on :8765"
elif [ -x "$CHATTERBOX_VENV/bin/python" ]; then
  echo "▶ Starting Chatterbox voice server on :8765 (loads model in ~20s)…"
  CHATTERBOX_VENV="$CHATTERBOX_VENV" "$ROOT/tools/chatterbox.sh" > >(sed -l 's/^/[chatterbox] /') 2>&1 &
  CHATTERBOX_PID=$!
else
  echo "ℹ Chatterbox not installed: Creative Studio uses Edge TTS voices when AI is ON."
fi

echo "✓ Local Speech & Voice services running (Ctrl+C to stop)"
wait
