#!/usr/bin/env bash
# Wrapper delegating to standalone Local AI & Bridge runtime (`local_ai/bridge.sh`).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec "$ROOT/local_ai/bridge.sh" "$@"
