#!/usr/bin/env bash
# Starts the Chatterbox voice server on this Mac (GPU). Creates its virtualenv the first time (~3 GB with the model).
set -euo pipefail
VENV="${CHATTERBOX_VENV:-$HOME/chatterbox-venv}"
if [ ! -x "$VENV/bin/python" ]; then
  python3.11 -m venv "$VENV"
  "$VENV/bin/pip" install --upgrade pip
  "$VENV/bin/pip" install chatterbox-tts==0.1.7
fi
exec "$VENV/bin/python" "$(dirname "$0")/chatterbox_server.py" "$@"
