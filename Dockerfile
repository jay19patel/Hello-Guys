FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    DJANGO_SETTINGS_MODULE=config.settings

# nodejs + Chrome libraries + fonts: Creative Studio renders videos with Remotion (headless Chrome).
# fonts-noto-core draws Hindi/Gujarati text in videos; fonts-dejavu-core is the PDF/image font.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgomp1 \
    curl \
    nodejs npm fonts-noto-core fonts-dejavu-core \
    libnss3 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libgbm1 libasound2 libxrandr2 libxkbcommon0 \
    libxfixes3 libxcomposite1 libxdamage1 libpango-1.0-0 libcairo2 libcups2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

ENV PATH="/app/.venv/bin:$PATH"

# Remotion lives outside backend/ so the dev bind-mount of ./backend does not hide its node_modules.
COPY remotion/package.json remotion/package-lock.json /app/remotion/
RUN cd /app/remotion && npm ci --no-audit --no-fund && npx remotion browser ensure
COPY remotion/src /app/remotion/src
COPY remotion/public /app/remotion/public
COPY remotion/stills.mjs /app/remotion/stills.mjs
ENV STUDIO_REMOTION_DIR=/app/remotion

COPY backend ./backend
WORKDIR /app/backend

EXPOSE 8000
