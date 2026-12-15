"""Application configuration loaded via pydantic-settings."""

import base64
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Central strongly-typed configuration for API, workers, and storage."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Hello-Guys API"
    app_env: Literal["local", "test", "staging", "production"] = "local"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    timezone: str = "Asia/Kolkata"

    # SQLite-only async database configuration
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    database_echo: bool = False
    sqlite_busy_timeout_ms: int = Field(default=5000, ge=100, le=60000)

    # Redis for cache, rate limits, Pub/Sub realtime, and arq background queues
    redis_url: str = "redis://localhost:6379/0"

    # Security & token settings
    jwt_secret_key: str = "dev-insecure-jwt-secret-change-in-production-32b"  # noqa: S105
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1)
    refresh_token_expire_days: int = Field(default=14, ge=1)
    field_encryption_key: str = ""

    # HTTP / CORS / Storage
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    media_root: Path = Path("./media")
    max_upload_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)

    # Voice, STT & LiveKit Calling (overridden by AIConfig in DB)
    ai_mode: Literal["auto", "on", "off"] = "auto"
    livekit_url: str = "ws://livekit:7880"
    livekit_public_url: str = "ws://127.0.0.1:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "secret"  # noqa: S105
    stt_base_url: str = "http://host.docker.internal:8090/v1"
    stt_model: str = "whisper-1"
    stt_api_key: str = "local-mlx"
    hg_tts_english_voice: str = "en-GB-SoniaNeural"
    hg_tts_hindi_voice: str = "hi-IN-SwaraNeural"
    hg_tts_gujarati_voice: str = "gu-IN-DhwaniNeural"

    # Creative Studio & Research
    youtube_api_key: str = ""
    studio_chatterbox_url: str = ""
    studio_whisper_model: str = "small"
    studio_remotion_dir: str = ""
    studio_hyperframes_dir: str = ""
    hyperframes_browser_path: str = ""

    # Observability
    log_level: str = "INFO"
    log_json: bool = False

    @field_validator("database_url")
    @classmethod
    def _validate_sqlite_url(cls, value: str) -> str:
        if value.startswith("sqlite:///"):
            return value.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
        if not value.startswith("sqlite+aiosqlite://"):
            raise ValueError("Only async SQLite URLs ('sqlite+aiosqlite://...') are supported.")
        return value

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "AppSettings":
        if self.app_env == "production":
            if "dev-insecure" in self.jwt_secret_key or len(self.jwt_secret_key) < 32:
                raise ValueError("Production requires a strong >=32 char JWT_SECRET_KEY.")
            if not self.field_encryption_key:
                raise ValueError("Production requires FIELD_ENCRYPTION_KEY.")
        elif not self.field_encryption_key:
            # Derive a deterministic 32-byte URL-safe Fernet key outside production
            # so restarts, uvicorn --reload, and worker containers share one key.
            digest = hashlib.sha256(f"fernet:{self.jwt_secret_key}".encode()).digest()
            self.field_encryption_key = base64.urlsafe_b64encode(digest).decode("ascii")
        return self

    def ensure_sqlite_parent_dir(self) -> None:
        """Create the parent directory for file-backed SQLite databases if missing."""
        prefix = "sqlite+aiosqlite:///"
        if not self.database_url.startswith(prefix):
            return
        db_target = self.database_url.removeprefix(prefix).split("?", maxsplit=1)[0]
        if db_target and db_target != ":memory:":
            Path(db_target).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached application settings instance."""
    return AppSettings()
