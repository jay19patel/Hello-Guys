#!/usr/bin/env bash
# Core SaaS launcher for Hello-Guys (NO local AI / NO LiveKit / NO MLX STT):
#   Default (Docker mode): Starts optional ngrok + `docker compose up --build --remove-orphans`
#                          (redis, app, worker only)
#   Local mode (`./run.sh --local`): Starts Redis, Alembic migrations, uvicorn, and arq worker
#
# To also start the optional Local AI & Voice stack (LiveKit, LiveKit Agent, MLX STT, Chatterbox),
# run `./run-ai.sh` in a separate terminal. For cloud/online AI, just enable AI in the Hub and
# enter your provider URL & API key in Settings.
# Usage: ./run.sh   (Ctrl+C stops cleanly)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/.venv/bin/python"
PORT="${PORT:-8081}"
MODE="docker"
if [ "${1:-}" = "--local" ]; then
  MODE="local"
fi

cd "$ROOT"
NGROK_DOMAIN="${NGROK_DOMAIN:-$(grep -E '^NGROK_DOMAIN=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)}"

NGROK_PID=""
WORKER_PID=""
WEB_PID=""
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
  echo "▶ Stopping Core SaaS…"
  for pid in "$NGROK_PID" "$WEB_PID" "$WORKER_PID"; do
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

# Optional public HTTPS tunnel (Meta webhooks, Google OAuth, phone testing)
if [ -n "$NGROK_DOMAIN" ]; then
  command -v ngrok >/dev/null || { echo "✗ NGROK_DOMAIN is set but ngrok is not installed"; exit 1; }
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
      echo "✗ Docker Desktop is not responding (stopped or unavailable)."
      echo "  Fix: Start Docker, then run ./run.sh"
      echo "  Or run without Docker right now: ./run.sh --local"
      exit 1
    }
  fi
  echo "✓ Docker running"
  DOCKER_STARTED=1
  docker compose rm -f >/dev/null 2>&1 || true
  echo "▶ Starting Core Docker Compose stack (redis, app, worker — no LiveKit/local AI)…"
  echo "ℹ AI is OFF by default. For local Voice/LiveKit/STT, run ./run-ai.sh separately."
  echo "✓ Open http://127.0.0.1:$PORT  (Ctrl+C to stop)"
  docker compose build || echo "⚠ Build failed (offline / registry timeout?) — using existing images…"
  docker compose up --remove-orphans
  exit 0
fi

# Local mode (`./run.sh --local`)
if [ ! -x "$PY" ]; then
  echo "▶ Creating .venv (uv sync)…"
  uv sync
fi

export APP_ENV="${APP_ENV:-local}"
export DATABASE_URL="${FASTAPI_DATABASE_URL:-sqlite+aiosqlite:///./data/app.db}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
export MEDIA_ROOT="${FASTAPI_MEDIA_ROOT:-./media}"
export CORS_ORIGINS="${CORS_ORIGINS:-[\"http://localhost:8081\",\"http://127.0.0.1:8081\",\"http://localhost:3000\",\"http://127.0.0.1:3000\"]}"
RAW_FERNET="$(grep -E '^FIELD_ENCRYPTION_KEY=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)"
if [ "$RAW_FERNET" = "replace-with-fernet-key" ]; then
  export FIELD_ENCRYPTION_KEY=""
fi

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
  echo "▶ Installing Remotion (Creative Studio media)…"
  (cd "$ROOT/remotion" && npm ci --no-audit --no-fund) || echo "! Remotion install failed"
fi
if [ ! -d "$ROOT/hyperframes/node_modules" ] && command -v npm >/dev/null; then
  echo "▶ Installing HyperFrames (Creative Studio media)…"
  (cd "$ROOT/hyperframes" && npm ci --no-audit --no-fund) || echo "! HyperFrames install failed"
fi

"$ROOT/.venv/bin/alembic" upgrade head

"$ROOT/.venv/bin/arq" --watch "$ROOT/app" app.workers.settings.WorkerSettings 2>&1 | sed -l 's/^/[worker] /' &
WORKER_PID=$!

"$ROOT/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port "$PORT" --reload --reload-dir "$ROOT/app" 2>&1 | sed -l 's/^/[app] /' &
WEB_PID=$!

echo "✓ Open http://127.0.0.1:$PORT  (Core Manual Mode · Ctrl+C to stop)"
echo "ℹ To run local Voice/STT/LiveKit alongside this, run ./run-ai.sh --local"
while kill -0 "$WORKER_PID" 2>/dev/null && kill -0 "$WEB_PID" 2>/dev/null; do
  sleep 2
done
echo "✗ A core process exited, stopping the rest."
