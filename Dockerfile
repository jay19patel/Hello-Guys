FROM python:3.11-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NATIVE_TLS=true \
    UV_CONCURRENT_DOWNLOADS=8 \
    UV_HTTP_TIMEOUT=120

WORKDIR /app

# ffmpeg + Node 22 + Chromium libraries + Noto/DejaVu fonts for Creative Studio & Audio/Voice
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    sqlite3 \
    ffmpeg \
    libgomp1 \
    fonts-noto-core fonts-dejavu-core \
    libnss3 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libgbm1 libasound2 libxrandr2 libxkbcommon0 \
    libxfixes3 libxcomposite1 libxdamage1 libpango-1.0-0 libcairo2 libcups2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22-bookworm-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Remotion & HyperFrames renderers for Creative Studio
COPY remotion/package.json remotion/package-lock.json /app/remotion/
RUN cd /app/remotion && npm ci --no-audit --no-fund && npx remotion browser ensure
COPY remotion/src /app/remotion/src
COPY remotion/public /app/remotion/public
COPY remotion/stills.mjs /app/remotion/stills.mjs
COPY remotion/tsconfig.json /app/remotion/tsconfig.json
ENV STUDIO_REMOTION_DIR=/app/remotion

COPY hyperframes/package.json hyperframes/package-lock.json /app/hyperframes/
RUN ln -sf "$(find /app/remotion/node_modules/.remotion -type f \( -name headless_shell -o -name chrome-headless-shell \) | head -1)" \
        /usr/local/bin/headless-shell \
    && test -x /usr/local/bin/headless-shell \
    && cd /app/hyperframes && npm ci --no-audit --no-fund \
    && /app/hyperframes/node_modules/.bin/hyperframes --version \
    && npm cache clean --force
ENV STUDIO_HYPERFRAMES_DIR=/app/hyperframes \
    HYPERFRAMES_BROWSER_PATH=/usr/local/bin/headless-shell

COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic
COPY scripts ./scripts

RUN mkdir -p /app/data /app/media

EXPOSE 8000

CMD ["sh", "-c", "uv run --no-dev alembic upgrade head && exec uv run --no-dev uvicorn app.main:app --host 0.0.0.0 --port 8000"]
