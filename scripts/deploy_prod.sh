#!/usr/bin/env bash
# Zero-manual production deploy script executed on `nj-studio` (or any target VPS).
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/Projects/Hello-Guys}"
BRANCH="${DEPLOY_BRANCH:-production}"
APP_PORT="${APP_PORT:-8081}"

mkdir -p "$APP_DIR"
cd "$APP_DIR"

if [ ! -d ".git" ]; then
  echo "✗ $APP_DIR is not a git clone yet." >&2
  exit 1
fi

echo "▶ Pulling origin/$BRANCH…"
git fetch origin "$BRANCH"
git checkout -B "$BRANCH" "origin/$BRANCH"
git reset --hard "origin/$BRANCH"

mkdir -p data media

# First-time production .env bootstrap with valid JWT + Fernet secrets (never overwrites existing .env)
if [ ! -f ".env" ]; then
  echo "▶ Bootstrapping initial production .env…"
  cp .env.example .env
  python3 - <<'PY'
import base64
import secrets
from pathlib import Path

env_path = Path(".env")
text = env_path.read_text(encoding="utf-8")
jwt_secret = secrets.token_urlsafe(48)
fernet_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
replacements = {
    "APP_ENV=local": "APP_ENV=production",
    "DEBUG=true": "DEBUG=false",
    'CORS_ORIGINS=["http://localhost:3000","http://127.0.0.1:3000"]': (
        'CORS_ORIGINS=["https://office.njtechstudio.in","http://office.njtechstudio.in"]'
    ),
    "JWT_SECRET_KEY=change-me-dev-jwt-secret-at-least-32-bytes": f"JWT_SECRET_KEY={jwt_secret}",
    "FIELD_ENCRYPTION_KEY=": f"FIELD_ENCRYPTION_KEY={fernet_key}",
}
for old, new in replacements.items():
    text = text.replace(old, new, 1)
env_path.write_text(text, encoding="utf-8")
PY
  chmod 600 .env
fi

echo "▶ Building & restarting production containers…"
docker compose -f docker-compose.prod.yml up -d --build --remove-orphans

echo "▶ Waiting for /api/v1/health on :$APP_PORT…"
for _ in {1..30}; do
  if curl -fsS "http://127.0.0.1:$APP_PORT/api/v1/health" >/dev/null 2>&1; then
    echo "✓ Deployment healthy!"
    docker image prune -f >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 2
done

echo "✗ Healthcheck failed — recent app logs:" >&2
docker compose -f docker-compose.prod.yml logs --tail=60 app >&2 || true
exit 1
