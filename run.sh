#!/usr/bin/env bash
# Unified launcher for Hello Guys:
#   Default (Docker mode): Starts host MLX Whisper STT (:8090) + `docker compose up --build`
#   Local mode (`./run.sh --local`): Runs Redis, Django, Dramatiq, Scheduler, Sync & MLX STT locally
#   Public HTTPS URL: set NGROK_DOMAIN=your-name.ngrok-free.dev in .env (or the shell) to also start an ngrok tunnel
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

# 1. Ensure local .venv exists (needed for host MLX Whisper STT on Apple Silicon)
if [ ! -x "$PY" ]; then
  echo "▶ Creating .venv (uv sync)…"
  uv sync
fi

MLX_PID=""
NGROK_PID=""
CHATTERBOX_PID=""
cleanup() {
  trap - EXIT INT TERM
  echo
  echo "▶ Stopping…"
  if [ -n "$NGROK_PID" ] && kill -0 "$NGROK_PID" 2>/dev/null; then
    kill -TERM "$NGROK_PID" 2>/dev/null || true
  fi
  if [ -n "$CHATTERBOX_PID" ] && kill -0 "$CHATTERBOX_PID" 2>/dev/null; then
    kill -TERM "$CHATTERBOX_PID" 2>/dev/null || true
  fi
  if [ -n "$MLX_PID" ] && kill -0 "$MLX_PID" 2>/dev/null; then
    kill -TERM "$MLX_PID" 2>/dev/null || true
    wait "$MLX_PID" 2>/dev/null || true
  fi
  if [ "$MODE" = "docker" ]; then
    docker compose down --remove-orphans >/dev/null 2>&1 || true
  else
    for p in $(pgrep -P $$ 2>/dev/null || true); do pkill -TERM -P "$p" 2>/dev/null || true; done
    pkill -TERM -P $$ 2>/dev/null || true
    wait 2>/dev/null || true
  fi
  exit 0
}
trap cleanup EXIT INT TERM

# 2. Start Mac host MLX Whisper STT server on port 8090 (if port is free)
if curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1; then
  echo "✓ MLX Whisper STT already running on :8090"
else
  echo "▶ Starting MLX Whisper STT server on :8090…"
  (cd "$ROOT/backend" && "$ROOT/.venv/bin/uvicorn" hello_guy_ai.mlx_stt_server:app --host 0.0.0.0 --port 8090 --reload 2>&1 | sed -l 's/^/[mlx-stt] /') &
  MLX_PID=$!
  for _ in {1..30}; do
    curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1 && break
    sleep 0.5
  done
  curl -sf http://127.0.0.1:8090/health >/dev/null 2>&1 || { echo "✗ MLX STT server failed to start"; exit 1; }
  echo "✓ MLX Whisper STT running on :8090"
fi

# 2b. Chatterbox voice server on :8765 (Creative Studio voiceovers in your cloned voice). Optional: without it videos
#     use Edge voices. First time: CHATTERBOX_VENV=~/chatterbox-venv tools/chatterbox.sh (installs ~3 GB).
CHATTERBOX_VENV="${CHATTERBOX_VENV:-$HOME/chatterbox-venv}"
if curl -sf http://127.0.0.1:8765 >/dev/null 2>&1; then
  echo "✓ Chatterbox voice server already running on :8765"
elif [ -x "$CHATTERBOX_VENV/bin/python" ]; then
  echo "▶ Starting Chatterbox voice server on :8765 (loads the model in ~20 s)…"
  CHATTERBOX_VENV="$CHATTERBOX_VENV" "$ROOT/tools/chatterbox.sh" > >(sed -l 's/^/[chatterbox] /') 2>&1 &
  CHATTERBOX_PID=$!
else
  echo "ℹ Chatterbox not installed: videos use Edge voices. Install once with: tools/chatterbox.sh"
fi

# 3. Optional public HTTPS tunnel (Meta webhooks, Google OAuth, phone testing)
if [ -n "$NGROK_DOMAIN" ]; then
  command -v ngrok >/dev/null || { echo "✗ NGROK_DOMAIN is set but ngrok is not installed (brew install ngrok)"; exit 1; }
  echo "▶ Starting ngrok: https://$NGROK_DOMAIN → :$PORT"
  ngrok http --url="$NGROK_DOMAIN" "$PORT" --log=stdout --log-level=warn > >(sed -l 's/^/[ngrok] /') 2>&1 &
  NGROK_PID=$!
fi

# 4. Docker Compose mode (default)
if [ "$MODE" = "docker" ]; then
  if ! docker info >/dev/null 2>&1; then
    if [ "$(uname -s)" = "Darwin" ] && [ -d "/Applications/Docker.app" ]; then
      echo "▶ Starting Docker Desktop…"
      open -a Docker
      for _ in {1..45}; do
        docker info >/dev/null 2>&1 && break
        sleep 2
      done
    fi
    docker info >/dev/null 2>&1 || {
      echo "✗ Docker Desktop is not running. Start Docker Desktop or use: ./run.sh --local"
      exit 1
    }
  fi
  echo "✓ Docker running"
  echo "▶ Starting Docker Compose stack (web, worker-fast, worker-heavy, scheduler, redis, livekit, livekit-agent)…"
  echo "✓ Open http://127.0.0.1:$PORT/ai/meeting/  (Ctrl+C to stop everything)"
  docker compose up --build
  exit 0
fi

# 5. Local fallback mode (`./run.sh --local`)
if ! redis-cli ping >/dev/null 2>&1; then
  echo "▶ Starting Redis…"
  if command -v brew >/dev/null; then brew services start redis >/dev/null; else redis-server --daemonize yes; fi
  for _ in {1..20}; do redis-cli ping >/dev/null 2>&1 && break; sleep 0.5; done
  redis-cli ping >/dev/null 2>&1 || { echo "✗ Redis did not start"; exit 1; }
fi
echo "✓ Redis running"

# Creative Studio videos need both Remotion and HyperFrames packages (one-time).
if [ ! -d "$ROOT/remotion/node_modules" ] && command -v npm >/dev/null; then
  echo "▶ Installing Remotion (Creative Studio videos)…"
  (cd "$ROOT/remotion" && npm ci --no-audit --no-fund) || echo "! Remotion install failed: videos will not render"
fi
if [ ! -d "$ROOT/hyperframes/node_modules" ] && command -v npm >/dev/null; then
  echo "▶ Installing HyperFrames (Creative Studio videos)…"
  (cd "$ROOT/hyperframes" && npm ci --no-audit --no-fund) || echo "! HyperFrames install failed: HyperFrames renders will fail"
fi

cd "$ROOT/backend"
"$PY" manage.py migrate --noinput
"$PY" manage.py setup_website_bot

WATCH=()
if "$PY" -c "import watchdog" 2>/dev/null; then WATCH=(--watch .); fi
# Two pools (same as docker-compose.yml): long renders never block chat replies or webhooks.
DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings}" "$ROOT/.venv/bin/dramatiq" hello_guy_ai.tasks.worker creative_studio.tasks -Q hello_guy_ai_chat meta_webhooks hello_guy_ai_triggers hello_guy_ai_ingest --processes 1 --threads 8 ${WATCH[@]+"${WATCH[@]}"} 2>&1 | sed -l 's/^/[worker-fast] /' &
W=$!
DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings}" "$ROOT/.venv/bin/dramatiq" hello_guy_ai.tasks.worker creative_studio.tasks -Q creative_studio --processes 1 --threads 2 ${WATCH[@]+"${WATCH[@]}"} 2>&1 | sed -l 's/^/[worker-heavy] /' &
H=$!
"$PY" manage.py hello_guy_scheduler 2>&1 | sed -l 's/^/[scheduler] /' &
S=$!
"$PY" manage.py runserver "$PORT" 2>&1 | sed -l 's/^/[web] /' &
R=$!
"$PY" manage.py crm_google_sync 2>&1 | sed -l 's/^/[google] /' &
G=$!

echo "✓ Open http://127.0.0.1:$PORT/admin/  (Ctrl+C to stop)"
while kill -0 $W 2>/dev/null && kill -0 $H 2>/dev/null && kill -0 $S 2>/dev/null && kill -0 $R 2>/dev/null && kill -0 $G 2>/dev/null; do sleep 2; done
echo "✗ A process exited, stopping the rest."
