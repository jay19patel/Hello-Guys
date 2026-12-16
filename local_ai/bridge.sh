#!/usr/bin/env bash
# Dedicated Local AI Runtime & Tunnel Bridge for Hello-Guys.
# Keeps `app/` core server 100% lightweight and free of local AI/GPU dependencies.
#
# Modes:
#   ./local_ai/bridge.sh                          # Local only (localhost / Docker Desktop)
#   ./local_ai/bridge.sh nj-studio                # Local AI + SSH Reverse Tunnel to `nj-studio`
#   ./local_ai/bridge.sh --mode ngrok             # Local AI + Public HTTPS Ngrok Tunnels
#
# Switch models / toggle services anytime:
#   ./local_ai/bridge.sh nj-studio --llm-model qwen2.5:14b --stt-model mlx-community/whisper-large-v3-turbo
#   ./local_ai/bridge.sh --mode ngrok --no-tts --stt-key my-secret-key
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"

MODE="auto"
SSH_HOST=""
STT_MODEL="${HG_WHISPER_MODEL:-mlx-community/whisper-small-mlx}"
LLM_MODEL="${OLLAMA_MODEL:-}"
STT_API_KEY="${STT_API_KEY:-}"
CHATTERBOX_API_KEY="${CHATTERBOX_API_KEY:-}"
PORT_OLLAMA="${PORT_OLLAMA:-11434}"
PORT_STT="${PORT_STT:-8090}"
PORT_TTS="${PORT_TTS:-8765}"
ENABLE_LLM=1
ENABLE_STT=1
ENABLE_TTS=1

usage() {
  cat <<EOF
Usage: $0 [ssh-host] [options]

Modes:
  --mode local             Run local AI servers only (default when no ssh-host given)
  --mode ssh               Run local AI + SSH Reverse Tunnel to [ssh-host]
  --mode ngrok             Run local AI + multi-tunnel HTTPS ngrok (with auth keys)

Model & Service Options:
  --stt-model <hf-repo>    MLX Whisper HuggingFace repo (default: $STT_MODEL)
  --llm-model <tag>        Pull/verify Ollama model tag (e.g. llama3.2, qwen2.5:14b)
  --stt-key <secret>       Protect STT /v1/audio/transcriptions with Bearer token
  --tts-key <secret>       Protect Chatterbox /speak with Bearer token
  --port-ollama <port>     Ollama port (default: $PORT_OLLAMA)
  --port-stt <port>        MLX Whisper STT port (default: $PORT_STT)
  --port-tts <port>        Chatterbox TTS port (default: $PORT_TTS)
  --no-llm                 Skip Ollama
  --no-stt                 Skip MLX Whisper STT
  --no-tts                 Skip Chatterbox Voice Cloning
  -h, --help               Show this help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    --stt-model) STT_MODEL="$2"; shift 2 ;;
    --llm-model) LLM_MODEL="$2"; shift 2 ;;
    --stt-key) STT_API_KEY="$2"; shift 2 ;;
    --tts-key) CHATTERBOX_API_KEY="$2"; shift 2 ;;
    --port-ollama) PORT_OLLAMA="$2"; shift 2 ;;
    --port-stt) PORT_STT="$2"; shift 2 ;;
    --port-tts) PORT_TTS="$2"; shift 2 ;;
    --no-llm) ENABLE_LLM=0; shift ;;
    --no-stt) ENABLE_STT=0; shift ;;
    --no-tts) ENABLE_TTS=0; shift ;;
    -h|--help) usage; exit 0 ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      SSH_HOST="$1"
      shift
      ;;
  esac
done

if [ "$MODE" = "auto" ]; then
  if [ -n "$SSH_HOST" ]; then
    MODE="ssh"
  else
    MODE="local"
  fi
fi

cd "$ROOT"

if [ ! -x "$PY" ]; then
  echo "▶ Creating Python .venv (uv sync)…"
  uv sync
fi

MLX_PID=""
CHATTERBOX_PID=""
BRIDGE_PID=""
NGROK_TMP_CFG=""

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  echo
  echo "▶ Stopping Local AI Stack…"
  for pid in "$BRIDGE_PID" "$CHATTERBOX_PID" "$MLX_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      pkill -TERM -P "$pid" 2>/dev/null || true
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  [ -n "$NGROK_TMP_CFG" ] && rm -f "$NGROK_TMP_CFG"
  wait 2>/dev/null || true
  exit "$rc"
}
trap cleanup EXIT INT TERM

TUNNEL_ARGS=()

# 1. Local Ollama LLM
if [ "$ENABLE_LLM" = "1" ]; then
  if curl -sf --max-time 2 "http://127.0.0.1:$PORT_OLLAMA/api/tags" >/dev/null 2>&1; then
    echo "✓ Ollama running on :$PORT_OLLAMA"
  elif command -v ollama >/dev/null 2>&1; then
    echo "▶ Starting Ollama serve on :$PORT_OLLAMA…"
    ollama serve >/dev/null 2>&1 &
    sleep 2
  else
    echo "ℹ Ollama not running/installed on :$PORT_OLLAMA (skipping LLM)"
    ENABLE_LLM=0
  fi
  if [ "$ENABLE_LLM" = "1" ] && [ -n "$LLM_MODEL" ] && command -v ollama >/dev/null 2>&1; then
    echo "▶ Ensuring Ollama model: $LLM_MODEL"
    ollama pull "$LLM_MODEL" || true
  fi
  [ "$ENABLE_LLM" = "1" ] && TUNNEL_ARGS+=(-R "$PORT_OLLAMA:127.0.0.1:$PORT_OLLAMA")
fi

# 2. Local Apple Silicon MLX Whisper STT (:8090)
if [ "$ENABLE_STT" = "1" ]; then
  if curl -sf --max-time 2 "http://127.0.0.1:$PORT_STT/health" >/dev/null 2>&1; then
    echo "✓ MLX Whisper STT already running on :$PORT_STT"
  elif [ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ]; then
    echo "▶ Starting MLX Whisper STT ($STT_MODEL) on :$PORT_STT…"
    STT_API_KEY="$STT_API_KEY" HG_WHISPER_MODEL="$STT_MODEL" \
      "$ROOT/.venv/bin/uvicorn" local_ai.mlx_stt_server:app --host 0.0.0.0 --port "$PORT_STT" \
      2>&1 | sed -l 's/^/[mlx-stt] /' &
    MLX_PID=$!
    for _ in {1..40}; do
      curl -sf "http://127.0.0.1:$PORT_STT/health" >/dev/null 2>&1 && break
      sleep 0.5
    done
  else
    echo "ℹ Skipping MLX STT (Apple Silicon macOS only)"
    ENABLE_STT=0
  fi
  [ "$ENABLE_STT" = "1" ] && TUNNEL_ARGS+=(-R "$PORT_STT:127.0.0.1:$PORT_STT")
fi

# 3. Local Chatterbox Voice Cloning TTS (:8765)
CHATTERBOX_VENV="${CHATTERBOX_VENV:-$HOME/chatterbox-venv}"
if [ "$ENABLE_TTS" = "1" ]; then
  if curl -sf --max-time 2 "http://127.0.0.1:$PORT_TTS/health" >/dev/null 2>&1; then
    echo "✓ Chatterbox TTS already running on :$PORT_TTS"
  elif [ -x "$CHATTERBOX_VENV/bin/python" ]; then
    echo "▶ Starting Chatterbox Voice Cloning on :$PORT_TTS…"
    CHATTERBOX_API_KEY="$CHATTERBOX_API_KEY" CHATTERBOX_VENV="$CHATTERBOX_VENV" \
      "$ROOT/local_ai/chatterbox.sh" --host 0.0.0.0 --port "$PORT_TTS" \
      > >(sed -l 's/^/[chatterbox] /') 2>&1 &
    CHATTERBOX_PID=$!
  else
    echo "ℹ Chatterbox venv not installed at $CHATTERBOX_VENV (run ./local_ai/chatterbox.sh once to install; skipping TTS)"
    ENABLE_TTS=0
  fi
  [ "$ENABLE_TTS" = "1" ] && TUNNEL_ARGS+=(-R "$PORT_TTS:127.0.0.1:$PORT_TTS")
fi

if [ "$MODE" = "ssh" ]; then
  [ -n "$SSH_HOST" ] || { echo "✗ SSH mode requires a host name (e.g. $0 nj-studio)." >&2; exit 2; }
  [ ${#TUNNEL_ARGS[@]} -gt 0 ] || { echo "✗ No local AI services active to tunnel." >&2; exit 1; }
  echo
  echo "─── SSH Bridge -> '$SSH_HOST' ─────────────────────────────"
  [ "$ENABLE_LLM" = "1" ] && echo "  LLM (Ollama)   : http://127.0.0.1:$PORT_OLLAMA"
  [ "$ENABLE_STT" = "1" ] && echo "  STT (Whisper)  : http://127.0.0.1:$PORT_STT/v1  (model: whisper-1)"
  [ "$ENABLE_TTS" = "1" ] && echo "  TTS (Chatterbox): http://127.0.0.1:$PORT_TTS  (provider: chatterbox)"
  echo "  Note: If core backend runs inside Docker on '$SSH_HOST', use --mode ngrok or host network."
  echo "───────────────────────────────────────────────────────────"
  ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 "${TUNNEL_ARGS[@]}" "$SSH_HOST" &
  BRIDGE_PID=$!
  wait "$BRIDGE_PID"
elif [ "$MODE" = "ngrok" ]; then
  command -v ngrok >/dev/null || { echo "✗ ngrok is not installed." >&2; exit 1; }
  [ "$ENABLE_LLM" = "1" ] || [ "$ENABLE_STT" = "1" ] || [ "$ENABLE_TTS" = "1" ] || {
    echo "✗ No local AI services active to expose via ngrok." >&2
    exit 1
  }
  NGROK_TMP_CFG="$(mktemp /tmp/hg_ngrok_XXXXXX.yml)"
  {
    echo 'version: "2"'
    echo 'tunnels:'
    if [ "$ENABLE_LLM" = "1" ]; then
      echo '  ollama:'
      echo '    proto: http'
      echo "    addr: $PORT_OLLAMA"
      echo "    host_header: localhost:$PORT_OLLAMA"
    fi
    if [ "$ENABLE_STT" = "1" ]; then
      echo '  stt:'
      echo '    proto: http'
      echo "    addr: $PORT_STT"
    fi
    if [ "$ENABLE_TTS" = "1" ]; then
      echo '  chatterbox:'
      echo '    proto: http'
      echo "    addr: $PORT_TTS"
    fi
  } >"$NGROK_TMP_CFG"

  NGROK_CONFIG_ARGS=()
  for candidate in \
    "$HOME/Library/Application Support/ngrok/ngrok.yml" \
    "$HOME/.config/ngrok/ngrok.yml"; do
    if [ -f "$candidate" ]; then
      NGROK_CONFIG_ARGS+=(--config "$candidate")
      break
    fi
  done
  NGROK_CONFIG_ARGS+=(--config "$NGROK_TMP_CFG")

  echo "▶ Starting multi-tunnel ngrok bridge…"
  ngrok start --all "${NGROK_CONFIG_ARGS[@]}" --log=stdout --log-level=warn \
    > >(sed -l 's/^/[ngrok] /') 2>&1 &
  BRIDGE_PID=$!

  for _ in {1..20}; do
    curl -sf http://127.0.0.1:4040/api/tunnels >/dev/null 2>&1 && break
    sleep 0.5
  done

  echo
  echo "─── Ngrok Bridge Live URLs (Paste in Settings UI) ─────────"
  "$PY" - <<'PY'
import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=3) as resp:
        data = json.loads(resp.read())
    for t in data.get("tunnels") or []:
        print(f"  {t.get('name', '?'):<12}: {t.get('public_url', '')}")
except Exception as exc:
    print(f"  Could not query ngrok API (:4040): {exc}")
PY
  [ -n "$STT_API_KEY" ] && echo "  STT API Key       : (configured — enter same key in Settings -> STT)"
  [ -n "$CHATTERBOX_API_KEY" ] && echo "  Chatterbox API Key: (configured — enter same key in Settings -> TTS)"
  echo "───────────────────────────────────────────────────────────"
  wait "$BRIDGE_PID"
else
  echo
  echo "─── Localhost / Docker Desktop Settings URLs ──────────────"
  [ "$ENABLE_LLM" = "1" ] && echo "  LLM (Ollama)    : http://host.docker.internal:$PORT_OLLAMA (or http://127.0.0.1:$PORT_OLLAMA)"
  [ "$ENABLE_STT" = "1" ] && echo "  STT (Whisper)   : http://host.docker.internal:$PORT_STT/v1  (or http://127.0.0.1:$PORT_STT/v1)"
  [ "$ENABLE_TTS" = "1" ] && echo "  TTS (Chatterbox): http://host.docker.internal:$PORT_TTS     (or http://127.0.0.1:$PORT_TTS)"
  echo "───────────────────────────────────────────────────────────"
  wait
fi
