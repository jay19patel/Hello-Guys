FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    DJANGO_SETTINGS_MODULE=config.settings

# Node.js 22 + Chrome libraries + fonts: Creative Studio renders videos with HyperFrames and Remotion (headless Chrome).
# fonts-noto-core draws Hindi/Gujarati text in videos; fonts-dejavu-core is the image font.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgomp1 \
    curl \
    fonts-noto-core fonts-dejavu-core \
    libnss3 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libgbm1 libasound2 libxrandr2 libxkbcommon0 \
    libxfixes3 libxcomposite1 libxdamage1 libpango-1.0-0 libcairo2 libcups2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22-bookworm-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

ENV PATH="/app/.venv/bin:$PATH"

# Remotion & HyperFrames live outside backend/ so the dev bind-mount of ./backend does not hide their node_modules.
COPY remotion/package.json remotion/package-lock.json /app/remotion/
RUN cd /app/remotion && npm ci --no-audit --no-fund && npx remotion browser ensure
COPY remotion/src /app/remotion/src
COPY remotion/public /app/remotion/public
COPY remotion/stills.mjs /app/remotion/stills.mjs
ENV STUDIO_REMOTION_DIR=/app/remotion

COPY hyperframes/package.json hyperframes/package-lock.json /app/hyperframes/
# HyperFrames ships no Chrome for Linux ARM64 (Docker on Apple silicon), so it reuses the headless shell Remotion installed.
RUN ln -sf "$(find /app/remotion/node_modules/.remotion -type f \( -name headless_shell -o -name chrome-headless-shell \) | head -1)" \
        /usr/local/bin/headless-shell \
    && test -x /usr/local/bin/headless-shell \
    && cd /app/hyperframes && npm ci --no-audit --no-fund
ENV STUDIO_HYPERFRAMES_DIR=/app/hyperframes \
    HYPERFRAMES_BROWSER_PATH=/usr/local/bin/headless-shell

COPY backend ./backend
WORKDIR /app/backend

EXPOSE 8000
