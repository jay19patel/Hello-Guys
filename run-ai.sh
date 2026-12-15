#!/usr/bin/env bash
# Optional Local AI & Voice Stack launcher for Hello-Guys:
#   Default (Docker mode): Starts host MLX Whisper STT (:8090 if Apple Silicon),
#                          optional Chatterbox (:8765), and `docker compose -f docker-compose.ai.yml up`
#                          (livekit + livekit-agent) connected to the Core network.
#   Local mode (`./run-ai.sh --local`): Starts host MLX STT, optional Chatterbox,
#                                       and local livekit_worker (if LiveKit reachable on :7880).
#
# Note: Only run this script when you want LOCAL LiveKit/STT/Voice models.
# For cloud/online AI & LiveKit, run `./run.sh` only and set the URLs in Settings.
# Usage: ./run-ai.sh   (Ctrl+C stops ONLY the AI stack cleanly)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/.venv/bin/python"
MODE="docker"
if [ "${1:-}" = "--local" ]; then
  MODE="local"
fi

cd "$ROOT"

if [ ! -x "$PY" ]; then
  echo "▶ Creating .venv (uv sync)…"
  uv sync
fi

MLX_PID=""
CHATTERBOX_PID=""
LK_PID=""
AI_DOCKER_STARTED=0

_docker_ready() {
  python3 -c "import subprocess, sys
try:
    r = subprocess.run(['docker', 'info'], timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit(r.returncode)
except Exception:
    sys.exit(1)"
}

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  echo
  echo "▶ Stopping Local AI & Voice stack…"
  for pid in "$CHATTERBOX_PID" "$LK_PID" "$MLX_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      pkill -TERM -P "$pid" 2>/dev/null || true
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  if [ "$MODE" = "docker" ] && [ "$AI_DOCKER_STARTED" = "1" ]; then
    _docker_ready && docker compose -f docker-compose.ai.yml down --remove-orphans >/dev/null 2>&1 || true
  else
    for p in $(pgrep -P $$ 2>/dev/null || true); do pkill -TERM -P "$p" 2>/dev/null || true; done
    pkill -TERM -P $$ 2>/dev/null || true
    wait 2>/dev/null || true
  fi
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

if [ "$MODE" = "docker" ]; then
  _docker_ready || { echo "✗ Docker is not running. Start Docker or use ./run-ai.sh --local"; exit 1; }
  if ! docker network inspect hello-guys-net >/dev/null 2>&1; then
    echo "✗ Core network 'hello-guys-net' not found."
    echo "  Start the Core stack first in another terminal: ./run.sh"
    exit 1
  fi
  AI_DOCKER_STARTED=1
  docker compose -f docker-compose.ai.yml rm -f >/dev/null 2>&1 || true
  echo "▶ Starting Local AI Docker stack (livekit, livekit-agent)…"
  echo "ℹ Turn AI ON in the Hub (http://127.0.0.1:8081) to activate LiveKit & Agents."
  docker compose -f docker-compose.ai.yml build || echo "⚠ Build failed (offline / registry timeout?) — using existing images…"
  docker compose -f docker-compose.ai.yml up --remove-orphans
  exit 0
fi

# Local mode (`./run-ai.sh --local`)
export APP_ENV="${APP_ENV:-local}"
export DATABASE_URL="${FASTAPI_DATABASE_URL:-sqlite+aiosqlite:///./data/app.db}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
export MEDIA_ROOT="${FASTAPI_MEDIA_ROOT:-./media}"
RAW_FERNET="$(grep -E '^FIELD_ENCRYPTION_KEY=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)"
if [ "$RAW_FERNET" = "replace-with-fernet-key" ]; then
  export FIELD_ENCRYPTION_KEY=""
fi
export STT_BASE_URL="${STT_BASE_URL:-http://127.0.0.1:8090/v1}"
export STT_API_KEY="${STT_API_KEY:-local-mlx}"
export STT_MODEL="${STT_MODEL:-whisper-1}"

if curl -sf --max-time 2 http://127.0.0.1:7880 >/dev/null 2>&1; then
  echo "▶ Starting local LiveKit AI agent worker…"
  "$PY" -m app.modules.hello_guy_ai.livekit_worker dev 2>&1 | sed -l 's/^/[livekit-agent] /' &
  LK_PID=$!
else
  echo "ℹ LiveKit server not detected on :7880; running host STT/Chatterbox only (use ./run-ai.sh for Docker LiveKit)"
fi

echo "✓ Local AI services running (Ctrl+C to stop)"
wait
