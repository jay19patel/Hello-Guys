#!/usr/bin/env bash
# Unified launcher for Hello-Guys (FastAPI):
#   Default (Docker mode): Starts host MLX Whisper STT (:8090), optional Chatterbox (:8765),
#                          optional ngrok, and `docker compose up --build --remove-orphans`
#   Local mode (`./run.sh --local`): Starts Redis, Alembic migrations, uvicorn, arq worker, MLX STT,
#                                    and LiveKit worker (if LiveKit server is reachable on :7880)
# Usage: ./run.sh   (Ctrl+C stops everything cleanly)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/.venv/bin/python"
PORT="${PORT:-8000}"
MODE="docker"
if [ "${1:-}" = "--local" ]; then
  MODE="local"
fi

cd "$ROOT"
NGROK_DOMAIN="${NGROK_DOMAIN:-$(grep -E '^NGROK_DOMAIN=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)}"

# 1. Ensure local .venv exists (needed for host MLX Whisper STT on Apple Silicon & local mode)
if [ ! -x "$PY" ]; then
  echo "▶ Creating .venv (uv sync)…"
  uv sync
fi

MLX_PID=""
NGROK_PID=""
CHATTERBOX_PID=""
WORKER_PID=""
WEB_PID=""
LK_PID=""
DOCKER_STARTED=0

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
  echo "▶ Stopping…"
  for pid in "$NGROK_PID" "$CHATTERBOX_PID" "$LK_PID" "$WEB_PID" "$WORKER_PID" "$MLX_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      pkill -TERM -P "$pid" 2>/dev/null || true
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  if [ "$MODE" = "docker" ] && [ "$DOCKER_STARTED" = "1" ]; then
    _docker_ready && docker compose down --remove-orphans >/dev/null 2>&1 || true
  else
    for p in $(pgrep -P $$ 2>/dev/null || true); do pkill -TERM -P "$p" 2>/dev/null || true; done
    pkill -TERM -P $$ 2>/dev/null || true
    wait 2>/dev/null || true
  fi
  exit "$rc"
}
trap cleanup EXIT INT TERM

# 2. Start Mac host MLX Whisper STT server on port 8090 (if not already healthy with /v1/models)
if curl -sf --max-time 2 http://127.0.0.1:8090/health >/dev/null 2>&1 && curl -sf --max-time 2 http://127.0.0.1:8090/v1/models >/dev/null 2>&1; then
  echo "✓ MLX Whisper STT already running on :8090"
else
  # Kill any stale/unresponsive old listener on :8090 before starting fresh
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
  curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1 || {
    echo "✗ MLX STT server failed to start"
    exit 1
  }
  echo "✓ MLX Whisper STT running on :8090"
fi

# 2b. Optional Chatterbox voice server on :8765 (Creative Studio voice cloning).
CHATTERBOX_VENV="${CHATTERBOX_VENV:-$HOME/chatterbox-venv}"
if curl -sf http://127.0.0.1:8765 >/dev/null 2>&1; then
  echo "✓ Chatterbox voice server already running on :8765"
elif [ -x "$CHATTERBOX_VENV/bin/python" ]; then
  echo "▶ Starting Chatterbox voice server on :8765 (loads model in ~20s)…"
  CHATTERBOX_VENV="$CHATTERBOX_VENV" "$ROOT/tools/chatterbox.sh" > >(sed -l 's/^/[chatterbox] /') 2>&1 &
  CHATTERBOX_PID=$!
else
  echo "ℹ Chatterbox not installed: Creative Studio uses Edge TTS voices. Install once: tools/chatterbox.sh"
fi

# 3. Optional public HTTPS tunnel (Meta webhooks, Google OAuth, phone testing)
if [ -n "$NGROK_DOMAIN" ]; then
  command -v ngrok >/dev/null || { echo "✗ NGROK_DOMAIN is set but ngrok is not installed (brew install ngrok)"; exit 1; }
  echo "▶ Starting ngrok: https://$NGROK_DOMAIN → :$PORT"
  ngrok http --url="$NGROK_DOMAIN" "$PORT" --log=stdout --log-level=warn > >(sed -l 's/^/[ngrok] /') 2>&1 &
  NGROK_PID=$!
fi

if [ "$MODE" = "docker" ]; then
  if ! _docker_ready; then
    if [ "$(uname -s)" = "Darwin" ] && [ -d "/Applications/Docker.app" ] && ! pgrep -x "Docker Desktop" >/dev/null 2>&1; then
      echo "▶ Starting Docker Desktop…"
      open -a Docker
      for _ in {1..30}; do
        _docker_ready && break
        sleep 2
      done
    fi
    _docker_ready || {
      echo "✗ Docker Desktop is not responding (hung or stopped)."
      echo "  Fix: Quit & reopen Docker Desktop, then run ./run.sh"
      echo "  Or run without Docker right now: ./run.sh --local"
      exit 1
    }
  fi
  echo "✓ Docker running"
  DOCKER_STARTED=1
  # Clear any conflicting stale/orphan containers left over from previous Compose runs or main branch
  docker compose rm -f >/dev/null 2>&1 || true
  echo "▶ Starting Docker Compose stack (redis, livekit, app, worker, livekit-agent)…"
  echo "✓ Open http://127.0.0.1:$PORT  and  http://127.0.0.1:$PORT/ai/meeting  (Ctrl+C to stop)"
  docker compose up --build --remove-orphans
  exit 0
fi

# 5. Local mode (`./run.sh --local`)
export APP_ENV="${APP_ENV:-local}"
export DATABASE_URL="${FASTAPI_DATABASE_URL:-sqlite+aiosqlite:///./data/app.db}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
export MEDIA_ROOT="${FASTAPI_MEDIA_ROOT:-./media}"
export CORS_ORIGINS="${CORS_ORIGINS:-[\"http://localhost:8000\",\"http://127.0.0.1:8000\",\"http://localhost:3000\",\"http://127.0.0.1:3000\"]}"
# Ignore Django placeholder Fernet key if present in .env so AppSettings derives a valid key cleanly.
RAW_FERNET="$(grep -E '^FIELD_ENCRYPTION_KEY=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)"
if [ "$RAW_FERNET" = "replace-with-fernet-key" ]; then
  export FIELD_ENCRYPTION_KEY=""
fi
export STT_BASE_URL="${STT_BASE_URL:-http://127.0.0.1:8090/v1}"
export STT_API_KEY="${STT_API_KEY:-local-mlx}"
export STT_MODEL="${STT_MODEL:-whisper-1}"

if ! redis-cli ping >/dev/null 2>&1; then
  echo "▶ Starting Redis…"
  if command -v brew >/dev/null; then
    brew services start redis >/dev/null
  else
    redis-server --daemonize yes
  fi
  for _ in {1..20}; do
    redis-cli ping >/dev/null 2>&1 && break
    sleep 0.5
  done
  redis-cli ping >/dev/null 2>&1 || { echo "✗ Redis did not start"; exit 1; }
fi
echo "✓ Redis running"

# Creative Studio renderers need Remotion and HyperFrames node_modules (one-time).
if [ ! -d "$ROOT/remotion/node_modules" ] && command -v npm >/dev/null; then
  echo "▶ Installing Remotion (Creative Studio videos)…"
  (cd "$ROOT/remotion" && npm ci --no-audit --no-fund) || echo "! Remotion install failed"
fi
if [ ! -d "$ROOT/hyperframes/node_modules" ] && command -v npm >/dev/null; then
  echo "▶ Installing HyperFrames (Creative Studio videos)…"
  (cd "$ROOT/hyperframes" && npm ci --no-audit --no-fund) || echo "! HyperFrames install failed"
fi

"$ROOT/.venv/bin/alembic" upgrade head

"$ROOT/.venv/bin/arq" --watch "$ROOT/app" app.workers.settings.WorkerSettings 2>&1 | sed -l 's/^/[worker] /' &
WORKER_PID=$!

"$ROOT/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port "$PORT" --reload --reload-dir "$ROOT/app" 2>&1 | sed -l 's/^/[app] /' &
WEB_PID=$!

if curl -sf --max-time 2 http://127.0.0.1:7880 >/dev/null 2>&1; then
  "$PY" -m app.modules.hello_guy_ai.livekit_worker dev 2>&1 | sed -l 's/^/[livekit-agent] /' &
  LK_PID=$!
else
  echo "ℹ LiveKit server not detected on :7880; skipping local livekit-agent (use ./run.sh for full Docker stack)"
fi

echo "✓ Open http://127.0.0.1:$PORT  and  http://127.0.0.1:$PORT/ai/meeting  (Ctrl+C to stop)"
while kill -0 "$WORKER_PID" 2>/dev/null && kill -0 "$WEB_PID" 2>/dev/null; do
  sleep 2
done
echo "✗ A process exited, stopping the rest."
